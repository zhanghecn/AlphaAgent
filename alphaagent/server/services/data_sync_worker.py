"""Dedicated owner and lightweight healthcheck for scheduled data jobs."""

from __future__ import annotations

import argparse
import ast
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import signal
from threading import Event, Thread, Timer

from alphaagent.server.services.rebuild_runtime import report_rebuild_due


LOGGER = logging.getLogger(__name__)
CHINA_TZ = timezone(timedelta(hours=8))
DEFAULT_HEALTH_PORT = 8010

EXPECTED_RUNTIME_CONSTANTS = {
    "SCHEDULER_TICK_SECONDS": 2,
}
# 回测物化自检:每 10 分钟看一次「日线数据是否已晚于最近一次成功重算」。
# 23:05/23:20 cron 只在冷启动 90 分钟回溯窗内补跑,机器当晚没开就整天不刷新;
# 周期自检让数据就绪后(~15:05 完整日线判定)自动补算,不再依赖深夜开机。
REPORT_RECONCILE_INTERVAL_SECONDS = 600
# EOD 涨停池归档漏跑检测:启动即查一次,之后每 30 分钟自检;补洞窗口=东财历史窗口。
EOD_GAP_REPAIR_INTERVAL_SECONDS = 30 * 60
EOD_GAP_REPAIR_INITIAL_DELAY_SECONDS = 180
SCHEDULE_HEARTBEAT_MAX_AGE_SECONDS = {
    # 2026-10-02 短线页双主线重构:低吸线全线下线(调度停),
    # low_suction_live_scan 心跳要求随之移除(此前健康检查误报 503 ~3天)
}
SCHEDULE_ACTIONS = {
}


def ensure_sync_schema(*, recover_interrupted: bool = True) -> None:
    """Load the scheduler service only in the long-running worker process."""

    from alphaagent.server.services.data_sync import ensure_sync_schema as ensure

    ensure(recover_interrupted=recover_interrupted)


def start_data_sync_scheduler() -> None:
    from alphaagent.server.services.data_sync import start_data_sync_scheduler as start

    start()


def stop_data_sync_scheduler() -> None:
    from alphaagent.server.services.data_sync import stop_data_sync_scheduler as stop

    stop()


def run_forever(*, stop_event: Event | None = None) -> None:
    """Own scheduler recovery and keep its daemon loop alive."""

    stop = stop_event or Event()
    _configure_market_cache()
    ensure_sync_schema(recover_interrupted=True)
    start_data_sync_scheduler()
    _start_hpr_report_reconcile(stop_event=stop)
    _start_fbb_report_reconcile(stop_event=stop)
    _start_eod_gap_repair(stop_event=stop)
    health_server: ThreadingHTTPServer | None = None
    try:
        health_server = start_worker_health_server()
        LOGGER.info("data sync scheduler worker started")
        stop.wait()
    finally:
        if health_server is not None:
            health_server.shutdown()
            health_server.server_close()
        stop_data_sync_scheduler()
        LOGGER.info("data sync scheduler worker stopped")


def _configure_market_cache() -> None:
    """Share AkShare read-through cache entries with API workers via Redis."""

    from alphaagent.market.cache import configure_market_cache
    from alphaagent.server.core.config import get_settings

    configure_market_cache(get_settings().redis_url)


def _latest_complete_daily_date() -> date | None:
    """复用调度链同一把「最新完整日线」尺(15:05 前不算今天,行数不足不算完整)。"""
    from alphaagent.server.services.data_sync import (
        _latest_complete_daily_date_for_research,
    )

    return _latest_complete_daily_date_for_research()


def _report_reconcile_loop(
    check: Callable[[], None],
    *,
    interval_seconds: float,
    stop_event: Event,
    initial_delay_seconds: float = 0,
) -> None:
    """启动即查一次,之后按间隔自检;单次失败只记日志,不中断后续自检。

    initial_delay_seconds 用于两条线错峰(全量回放峰值内存大,不叠加)。"""
    if initial_delay_seconds and stop_event.wait(initial_delay_seconds):
        return
    while not stop_event.is_set():
        try:
            check()
        except Exception:  # noqa: BLE001
            LOGGER.exception("backtest report reconcile pass failed")
        stop_event.wait(interval_seconds)


def _start_report_reconcile(
    name: str,
    check: Callable[[], None],
    stop_event: Event | None,
    *,
    initial_delay_seconds: float = 0,
    interval_seconds: float = REPORT_RECONCILE_INTERVAL_SECONDS,
) -> None:
    Thread(
        target=_report_reconcile_loop,
        args=(check,),
        kwargs={"interval_seconds": interval_seconds,
                "stop_event": stop_event or Event(),
                "initial_delay_seconds": initial_delay_seconds},
        name=name,
        daemon=True,
    ).start()


def _reconcile_hpr_report() -> None:
    from alphaagent.server.services.high_relay import (
        contracts, quiz as quiz_mod, repository, service,
    )

    need = repository.load_backtest_report(contracts.HPR_RULES_VERSION) is None
    if need:
        LOGGER.info("hpr backtest report missing for %s, scheduling rebuild",
                    contracts.HPR_RULES_VERSION)
    if not need:
        bank = repository.quiz_bank_status()
        if bank.get("rules_versions") != [quiz_mod.quiz_rules_version()] \
                or not bank.get("count"):
            need = True
            LOGGER.info("hpr quiz bank drift (%s), scheduling rebuild", bank)
    if not need:
        latest_data = _latest_complete_daily_date()
        need = report_rebuild_due(
            latest_data=latest_data,
            latest_run=repository.latest_rebuild_run(),
            latest_done=repository.latest_successful_rebuild_run(),
            now=datetime.now(CHINA_TZ),
        )
        if need:
            LOGGER.info("hpr backtest report stale (daily bars through %s), scheduling rebuild",
                        latest_data)
    if need:
        service.start_backtest_rebuild(source="reconcile")


def _reconcile_fbb_report() -> None:
    from alphaagent.server.services.fanbao import contracts, repository, service

    need = repository.load_backtest_report(contracts.FANBAO_RULES_VERSION) is None
    if need:
        LOGGER.info("fbb backtest report missing for %s, scheduling rebuild",
                    contracts.FANBAO_RULES_VERSION)
    if not need:
        latest_data = _latest_complete_daily_date()
        need = report_rebuild_due(
            latest_data=latest_data,
            latest_run=repository.latest_rebuild_run(),
            latest_done=repository.latest_successful_rebuild_run(),
            now=datetime.now(CHINA_TZ),
        )
        if need:
            LOGGER.info("fbb backtest report stale (daily bars through %s), scheduling rebuild",
                        latest_data)
    if need:
        service.start_backtest_rebuild(source="reconcile")


def _start_hpr_report_reconcile(stop_event: Event | None = None) -> None:
    """高位接力回测物化自检:版本/题库漂移 + 数据新鲜度(错过夜间 cron 自动补算)。"""
    _start_report_reconcile("hpr-report-reconcile", _reconcile_hpr_report, stop_event)


def _start_fbb_report_reconcile(stop_event: Event | None = None) -> None:
    """断板反包回测物化自检:与高位接力同一套新鲜度判据(10-28 晚曾整晚漏跑)。

    首轮错开 120 秒:两条线全量回放峰值内存都大,不叠加(实测 hpr 单线 7.4GiB)。"""
    _start_report_reconcile("fbb-report-reconcile", _reconcile_fbb_report, stop_event,
                            initial_delay_seconds=120)


def _in_live_session(now: datetime) -> bool:
    """交易时段不跑补洞,避免和盘中扫描/实时推荐抢东财请求与数据库连接。"""
    return now.weekday() < 5 and time(9, 15) <= now.time() <= time(15, 5)


def _repair_eod_gaps() -> None:
    """自动补齐最近交易日缺失的涨停池;补到新数据后触发两条回测重算。

    停机、进程重建、EOD 批被中断都会留下整日空洞;这里按数据本身自检,
    不依赖 schedule 的 last_status(中断窗口里它可能是 None)。
    """
    if _in_live_session(datetime.now(CHINA_TZ)):
        return
    from alphaagent.server.services.data_sync import repair_recent_limit_up_pool_gaps

    result = repair_recent_limit_up_pool_gaps()
    missing = [str(item) for item in (result.get("missing") or [])]
    if not missing:
        return
    archived = [str(item) for item in (result.get("archived") or [])]
    LOGGER.warning(
        "EOD gap repair: missing=%s archived=%s skipped=%s",
        ",".join(missing), ",".join(archived) or "-", result.get("skipped") or "-",
    )
    if archived:
        _trigger_backtest_rebuilds()


def _trigger_backtest_rebuilds() -> None:
    """补洞改变了首封/首触数据,主动重算,不等下一次日线新鲜度自检。

    两条线全量回放峰值内存都大(实测 hpr 单线 7.4GiB);fanbao 延后 4 分钟再起,
    避免两个 DataFrame 全量回放叠加。
    """
    from alphaagent.server.services.high_relay import service as hpr_service

    hpr_service.start_backtest_rebuild(source="reconcile")
    timer = Timer(240.0, _rebuild_fanbao_after_gap)
    timer.daemon = True
    timer.start()


def _rebuild_fanbao_after_gap() -> None:
    from alphaagent.server.services.fanbao import service as fanbao_service

    fanbao_service.start_backtest_rebuild(source="reconcile")


def _start_eod_gap_repair(stop_event: Event | None = None) -> None:
    """涨停池缺口自检:启动 3 分钟后首查,之后每 30 分钟一次。"""
    _start_report_reconcile(
        "eod-gap-repair", _repair_eod_gaps, stop_event,
        initial_delay_seconds=EOD_GAP_REPAIR_INITIAL_DELAY_SECONDS,
        interval_seconds=EOD_GAP_REPAIR_INTERVAL_SECONDS,
    )


@lru_cache(maxsize=1)
def load_worker_runtime_constants() -> dict[str, int]:
    """Read scheduler cadence constants without importing the scheduler graph."""

    services = Path(__file__).resolve().parent
    sources = {
        "SCHEDULER_TICK_SECONDS": services / "data_sync.py",
    }
    return {
        name: _literal_integer_assignment(path, name)
        for name, path in sources.items()
    }


def audit_worker_health(
    *,
    now: datetime,
    constants: Mapping[str, int],
    schedules: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Evaluate scheduler liveness for the low-suction intraday scan."""

    current = _aware_china_datetime(now)
    reasons: list[str] = []
    for name, expected in EXPECTED_RUNTIME_CONSTANTS.items():
        if constants.get(name) == expected:
            continue
        reasons.append(_runtime_constant_reason(name, expected))

    heartbeat_required = _scan_heartbeat_required(current)
    schedules_by_id = {
        str(row.get("id") or ""): row
        for row in schedules
        if str(row.get("id") or "")
    }
    heartbeat_ages: dict[str, float | None] = {}
    for schedule_id, action in SCHEDULE_ACTIONS.items():
        row = schedules_by_id.get(schedule_id)
        if row is None:
            reasons.append(f"{schedule_id}_schedule_missing")
            heartbeat_ages[schedule_id] = None
            continue
        if row.get("enabled") is not True:
            reasons.append(f"{schedule_id}_schedule_disabled")
        if str(row.get("action") or "") != action:
            reasons.append(f"{schedule_id}_schedule_action_mismatch")
        age = _heartbeat_age_seconds(current, row.get("last_started_at"))
        heartbeat_ages[schedule_id] = age
        if heartbeat_required and (
            age is None
            or age < -5
            or age > SCHEDULE_HEARTBEAT_MAX_AGE_SECONDS[schedule_id]
        ):
            reasons.append(f"{schedule_id}_heartbeat_stale")

    return {
        "ok": not reasons,
        "status": "healthy" if not reasons else "unhealthy",
        "checked_at": current.isoformat(),
        "reason_codes": reasons,
        "runtime_constants": dict(constants),
        "scan_heartbeat_required": heartbeat_required,
        "schedule_heartbeat_age_seconds": heartbeat_ages,
    }


def check_worker_health(*, now: datetime | None = None) -> dict[str, object]:
    """Load a small database projection and evaluate the worker health contract."""

    current = _aware_china_datetime(now or datetime.now(CHINA_TZ))
    state = _load_worker_health_state(current)
    return audit_worker_health(
        now=current,
        constants=load_worker_runtime_constants(),
        schedules=state["schedules"],
    )


def start_worker_health_server(
    *,
    host: str = "127.0.0.1",
    port: int | None = None,
    health_loader: Callable[[], Mapping[str, object]] | None = None,
) -> ThreadingHTTPServer:
    """Serve the health audit inside the warm scheduler process."""

    loader = health_loader or check_worker_health

    class HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path != "/healthz":
                self.send_error(404)
                return
            try:
                report = dict(loader())
            except Exception as exc:  # noqa: BLE001
                report = {
                    "ok": False,
                    "status": "unhealthy",
                    "reason_codes": ["healthcheck_exception"],
                    "error_type": exc.__class__.__name__,
                }
            body = json.dumps(
                report,
                ensure_ascii=True,
                sort_keys=True,
                default=str,
            ).encode()
            self.send_response(200 if report.get("ok") is True else 503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    selected_port = _health_port_from_environment() if port is None else int(port)
    server = ThreadingHTTPServer((host, selected_port), HealthHandler)
    thread = Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.1},
        name="data-sync-worker-health",
        daemon=True,
    )
    thread.start()
    return server


def _load_worker_health_state(now: datetime) -> dict[str, object]:
    import psycopg
    from psycopg.rows import dict_row

    database_url = _psycopg_database_url()
    with psycopg.connect(
        database_url,
        autocommit=True,
        connect_timeout=5,
        options="-c statement_timeout=5000",
        row_factory=dict_row,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, action, enabled, last_status, last_started_at
                FROM sync_batch_schedules
                WHERE id = ANY(%s)
                """,
                (list(SCHEDULE_ACTIONS),),
            )
            schedules = [dict(row) for row in cursor.fetchall()]
    return {
        "schedules": schedules,
    }


def _psycopg_database_url() -> str:
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured")
    return database_url.replace("postgresql+psycopg://", "postgresql://", 1)


def _health_port_from_environment() -> int:
    raw = os.environ.get("ALPHAAGENT_DATA_SYNC_HEALTH_PORT", "").strip()
    try:
        return int(raw) if raw else DEFAULT_HEALTH_PORT
    except ValueError:
        return DEFAULT_HEALTH_PORT


def _literal_integer_assignment(path: Path, name: str) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        value_node: ast.expr | None = None
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        ):
            value_node = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
        ):
            value_node = node.value
        if value_node is None:
            continue
        value = ast.literal_eval(value_node)
        if isinstance(value, bool) or not isinstance(value, int):
            break
        return value
    raise RuntimeError(f"{name} is not a literal integer in {path.name}")


def _runtime_constant_reason(name: str, expected: int) -> str:
    labels = {
        "LIVE_SCAN_INTERVAL_SECONDS": "low_suction_live_scan_interval",
        "SCHEDULER_TICK_SECONDS": "scheduler_tick",
    }
    return f"{labels[name]}_not_{expected}s"


def _scan_heartbeat_required(now: datetime) -> bool:
    if now.weekday() >= 5:
        return False
    current_time = now.timetz().replace(tzinfo=None)
    return (
        time(9, 25) <= current_time <= time(11, 30)
        or time(13, 0) <= current_time <= time(15, 1)
    )


def _heartbeat_age_seconds(now: datetime, value: object) -> float | None:
    if not isinstance(value, datetime):
        return None
    started_at = value
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    return round((now - started_at.astimezone(CHINA_TZ)).total_seconds(), 3)


def _aware_china_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("healthcheck datetime must be timezone-aware")
    return value.astimezone(CHINA_TZ)


def _run_healthcheck() -> int:
    try:
        report = check_worker_health()
    except Exception as exc:  # noqa: BLE001
        report = {
            "ok": False,
            "status": "unhealthy",
            "reason_codes": ["healthcheck_exception"],
            "error_type": exc.__class__.__name__,
        }
    print(json.dumps(report, ensure_ascii=True, sort_keys=True, default=str))
    return 0 if report["ok"] is True else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--healthcheck", action="store_true")
    args = parser.parse_args(argv)
    if args.healthcheck:
        return _run_healthcheck()

    logging.basicConfig(level=logging.INFO)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_args: stop.set())
    signal.signal(signal.SIGINT, lambda *_args: stop.set())
    run_forever(stop_event=stop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
