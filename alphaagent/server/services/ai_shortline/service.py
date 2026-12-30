"""AI 短线推荐：用 pi agent（k3.2-flash + 8 个只读取数工具）生成交易日复盘报告并落库。

执行形态：
- 定时批次 job `ai_daban_fupan`（18:35，run_job 同步调用）与手动 POST（后台守护线程）共用同一入口；
- Postgres `ai_shortline_reports` 原子 `ON CONFLICT ... WHERE` 占位防多进程/多 worker 并发重复跑；
- 子进程 `stdin=DEVNULL`（防 pi 非交互模式等 stdin EOF 卡死）、独立进程组（超时整组 SIGKILL）；
- 模型走 `compat.forceAdaptiveThinking=true`（不传 budget_tokens，也不传 disabled），`maxTokens=32768`。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import threading
from typing import Any

from sqlalchemy import and_, desc, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from alphaagent.server.db import schema
from alphaagent.server.db.session import get_engine, session_scope
from alphaagent.server.services.ai_shortline import ledger, parser, trace

LOGGER = logging.getLogger(__name__)
CHINA_TZ = timezone(timedelta(hours=8))
JOB_ID = "ai_daban_fupan"

PROVIDER_ID = "sub2api"
PROVIDER_API = "anthropic-messages"
TOOLS_ALLOWLIST = (
    "lianban_review,limit_pools,stock_bars,stock_quotes,stock_announcements,stock_lhb,"
    "stock_candidates,sector_fund_flow,pre_reversal_pool,news_search"
)
SYSTEM_PROMPT = (
    "你是只做 A 股短线龙头接力的职业交易复盘助手。严格按用户消息中的复盘提示词执行分析；"
    "只使用提供的只读取数工具获取数据，独立的工具调用在同一轮并发发起；"
    "本环境没有 shell/iFinD/网页搜索工具，不要尝试调用。最终直接输出完整复盘报告正文（1~7 节与固定风险提示尾句）。"
)

CONCISE_APPEND_PROMPT = """
【本次产品输出精炼规范（在不改变下方用户提示词选股纪律、阈值的前提下严格执行）】
- 面向看盘界面快速阅读：正文目标 2200～3500 字（建议不超过 4200 字）。多用紧凑表格和短句，严禁重复复述同一数据。
- 第 1 节标题「## 1. 数据时点与一句话结论」：正文最多 2 条短要点；必须有一条写「**一句话结论**：……」（写清开关档位、总仓位、主选标的名称代码）。
- 第 2 节标题「## 2. 市场情绪体检表」：一张 8 行以内核心指标表（封板率、最高 lbc 与梯队、昨日连板晋级率、昨日首板晋级率、昨日涨停均/中位涨、昨日断板跌停/大面、两市成交额及较前 5 日均值、最终情绪档位）。
- 第 3 节标题「## 3. 主线判定」：**第一行固定写 `- **主线：具体板块A/板块B**`（无达标主线写 `- **主线：轮动无主线**`）**，随后不超过 3 个短要点写家数、梯队、周期位置（一致高潮还是分歧转强）与资金证据。
- 第 4 节标题以「## 4.」开头：第一张表必须用五列表格且表头依次包含「类型与股票」「龙头角色」「当前结构」「明日涨停价 B」「买入触发」关键词（供系统解析），列内格式如「**主选 1：名称（代码）**」「角色 + 得分（xx 分，小分 x/x/x/x/x）」「严格 2 板，首封…换手…」「**14.89 元**」「触板即买 B（触及涨停价直接买，不等回封）」。最后一列严禁写 xx～xx 元的价格区间。
  表后每只股票写 3 条单行短要点（每条 ≤90 字，前缀固定为「买入触发」「不买红线」「强弱预期」），写完整逻辑。若空仓则不列表格、不列任何股票代码与买入价，直接写空仓说明。
- 第 5 节按精炼规范写 3 个短要点（【策略默认纪律】/【历史统计】/【经验参考，未经回测】）；第 6 节列风向标与 1～3 只高人气未入选原因（注明预期差低/换手不足/封板质量/利空/未达 80 分）；第 7 节标题以「## 7.」开头，写 3～4 条「如果……就不买」硬规则（不写竞价区间过滤）。
- 文末必须原样保留固定尾句：以上是基于复盘数据的短线交易计划，非收益承诺，打板存在炸板与次日低开风险，严格执行仓位与止损纪律。
""".strip()

RUN_TIMEOUT_SECONDS = int(os.environ.get("AI_FUPAN_TIMEOUT_SECONDS", "1500"))
RUNNING_STALE_MINUTES = 30
MAX_AUTO_ATTEMPTS = 3

_PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROMPTS_DIR = Path(os.environ.get("AI_FUPAN_PROMPTS_DIR", str(_PROJECT_ROOT / ".pi" / "prompts")))
EXTENSION_PATH = Path(
    os.environ.get("AI_FUPAN_EXTENSION_PATH", str(_PROJECT_ROOT / ".pi" / "extensions" / "ashare-market-data.ts"))
)
DATA_DIR = Path(os.environ.get("AI_FUPAN_DATA_DIR", str(_PROJECT_ROOT / "data" / "ai-fupan")))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def model_name() -> str:
    return os.environ.get("SUB2API_MODEL", "k3.2-flash").strip() or "k3.2-flash"


def base_url() -> str:
    return os.environ.get("SUB2API_BASE_URL", "http://sub2api.yantiandao.com").strip().rstrip("/")


def resolve_api_key() -> str:
    """优先读环境变量；宿主机直跑时兼容读取本地 ~/.pi/agent/models.json（不回显密钥）。"""
    for env_key in ("SUB2API_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    host_cfg = Path.home() / ".pi" / "agent" / "models.json"
    if host_cfg.is_file():
        try:
            data = json.loads(host_cfg.read_text(encoding="utf-8"))
            prov = (data.get("providers") or {}).get(PROVIDER_ID) or {}
            key = str(prov.get("apiKey") or "").strip()
            if key and not key.startswith("!"):
                return key
        except Exception:  # noqa: BLE001
            return ""
    return ""


def pi_binary() -> str | None:
    custom = os.environ.get("PI_BIN", "").strip()
    if custom and Path(custom).is_file():
        return custom
    return shutil.which("pi")


def preflight_error() -> str | None:
    if not resolve_api_key():
        return "未配置 SUB2API_API_KEY（请在 .env 中设置后重启服务）"
    if not pi_binary():
        return "运行环境未找到 pi CLI（请检查镜像中的 pi 安装或 PI_BIN 配置）"
    if not EXTENSION_PATH.is_file() or not PROMPTS_DIR.is_dir():
        return f"未找到 pi 扩展或提示词目录（{EXTENSION_PATH} / {PROMPTS_DIR}）"
    return None


def _prepare_agent_dir(api_key: str) -> Path:
    """生成 pi 独立 agent 目录（0600），与容器内其他 pi 配置隔离。"""
    agent_dir = DATA_DIR / "agent"
    agent_dir.mkdir(parents=True, exist_ok=True)
    model_id = model_name()
    models_cfg = {
        "providers": {
            PROVIDER_ID: {
                "name": "Sub2API",
                "baseUrl": base_url(),
                "api": PROVIDER_API,
                "apiKey": api_key,
                "authHeader": True,
                "models": [
                    {
                        "id": model_id,
                        "name": model_id,
                        "reasoning": True,
                        "input": ["text"],
                        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
                        "contextWindow": 200000,
                        "maxTokens": 32768,
                        "thinkingLevelMap": {"off": None},
                        # 自适应思考：不发送 budget_tokens，思考预算不设上限
                        "compat": {"forceAdaptiveThinking": True},
                    }
                ],
            }
        }
    }
    settings_cfg = {
        "defaultProvider": PROVIDER_ID,
        "defaultModel": model_id,
        "modelThinkingLevels": {f"{PROVIDER_ID}/{model_id}": "high"},
    }
    for filename, payload in (("models.json", models_cfg), ("settings.json", settings_cfg)):
        path = agent_dir / filename
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(path, 0o600)
    return agent_dir


# ── 数据库读写与原子占位 ──


def _ensure_db() -> None:
    schema.ensure_schema_once(get_engine())


def _serialize_row(row: Any, *, with_report: bool) -> dict[str, Any] | None:
    if row is None:
        return None
    mapping = row._mapping if hasattr(row, "_mapping") else dict(row)
    started = mapping.get("started_at")
    finished = mapping.get("finished_at")
    elapsed = mapping.get("duration_seconds")
    if elapsed is None and started and mapping.get("status") == "running":
        s = started if started.tzinfo else started.replace(tzinfo=timezone.utc)
        elapsed = round((_utc_now() - s).total_seconds(), 1)
    payload = {
        "trade_date": mapping["trade_date"].isoformat() if mapping.get("trade_date") else None,
        "status": mapping.get("status"),
        "run_id": mapping.get("run_id"),
        "source": mapping.get("source"),
        "model": mapping.get("model"),
        "attempts": mapping.get("attempts", 1),
        "as_of": mapping.get("as_of"),
        "main_line": mapping.get("main_line") or (parser.parse_main_line(mapping["report_md"]) if mapping.get("report_md") else None),
        "summary": mapping.get("summary"),
        "picks": mapping.get("picks") or [],
        "duration_seconds": round(float(elapsed), 1) if elapsed is not None else None,
        "usage": mapping.get("usage"),
        "error": mapping.get("error"),
        "started_at": started.isoformat() if started else None,
        "finished_at": finished.isoformat() if finished else None,
    }
    if with_report:
        payload["report_md"] = mapping.get("report_md") or ""
    return payload


def list_reports(limit: int = 60) -> list[dict[str, Any]]:
    """最近 N 个交易日报告元数据（不含正文 Markdown，列表轻量）。"""
    _ensure_db()
    table = schema.ai_shortline_reports
    with session_scope() as session:
        rows = session.execute(
            select(table).where(table.c.status == "succeeded")
            .order_by(desc(table.c.trade_date)).limit(max(1, min(int(limit), 250)))
        ).all()
    return [item for item in (_serialize_row(r, with_report=False) for r in rows) if item is not None]


def get_running_info() -> dict[str, Any] | None:
    _ensure_db()
    table = schema.ai_shortline_reports
    cutoff = _utc_now() - timedelta(minutes=RUNNING_STALE_MINUTES)
    with session_scope() as session:
        row = session.execute(
            select(table).where(
                table.c.status == "running",
                table.c.started_at >= cutoff,
            ).order_by(desc(table.c.started_at)).limit(1)
        ).first()
    return _serialize_row(row, with_report=False) if row else None


def get_latest_succeeded() -> dict[str, Any] | None:
    items = list_reports(limit=1)
    if not items:
        return None
    return get_report(date.fromisoformat(items[0]["trade_date"]))


def get_report(trade_date: date) -> dict[str, Any] | None:
    _ensure_db()
    table = schema.ai_shortline_reports
    with session_scope() as session:
        row = session.execute(select(table).where(table.c.trade_date == trade_date)).first()
    return _serialize_row(row, with_report=True) if row else None


def _claim_run(target: date, source: str, force: bool) -> bool:
    """原子抢占某交易日的 running 占位；返回 False 表示已有在跑任务或已有成功报告。"""
    _ensure_db()
    table = schema.ai_shortline_reports
    now = _utc_now()
    cutoff = now - timedelta(minutes=RUNNING_STALE_MINUTES)
    where_clause = or_(table.c.status.is_distinct_from("running"), table.c.started_at < cutoff)
    if not force:
        where_clause = and_(where_clause, table.c.status.is_distinct_from("succeeded"))
    stmt = (
        pg_insert(table)
        .values(
            trade_date=target,
            status="running",
            source=source,
            model=model_name(),
            attempts=1,
            started_at=now,
            updated_at=now,
            created_at=now,
            error=None,
        )
        .on_conflict_do_update(
            index_elements=[table.c.trade_date],
            set_={
                "status": "running",
                "source": source,
                "model": model_name(),
                "started_at": now,
                "updated_at": now,
                "finished_at": None,
                "error": None,
                "attempts": table.c.attempts + 1,
            },
            where=where_clause,
        )
        .returning(table.c.trade_date)
    )
    with session_scope() as session:
        row = session.execute(stmt).first()
    return row is not None


def _finish_success(target: date, report_md: str, parsed: dict[str, Any], elapsed: float, usage: dict[str, Any], run_id: int | None = None) -> None:
    table = schema.ai_shortline_reports
    now = _utc_now()
    with session_scope() as session:
        session.execute(
            table.update()
            .where(table.c.trade_date == target)
            .values(
                status="succeeded",
                as_of=parsed.get("as_of"),
                main_line=parser.parse_main_line(report_md),
                summary=parsed.get("summary"),
                picks=parsed.get("picks") or [],
                report_md=report_md.strip(),
                duration_seconds=round(elapsed, 1),
                usage=usage,
                run_id=run_id,
                error=None,
                finished_at=now,
                updated_at=now,
            )
        )


def _finish_failure(target: date, error_msg: str, elapsed: float, run_id: int | None = None) -> None:
    table = schema.ai_shortline_reports
    now = _utc_now()
    with session_scope() as session:
        session.execute(
            table.update()
            .where(table.c.trade_date == target)
            .values(
                status="failed",
                error=error_msg[:2000],
                run_id=run_id,
                duration_seconds=round(elapsed, 1),
                finished_at=now,
                updated_at=now,
            )
        )


# ── pi 子进程执行 ──


def _extract_jsonl_report(raw_jsonl: str) -> tuple[str, dict[str, Any], int]:
    """从 pi --mode json 流里取最后一轮完整助手正文，并汇总 token 用量与工具调用次数。"""
    texts: list[str] = []
    usage_sum = {"input": 0, "output": 0, "reasoning": 0, "cacheRead": 0}
    tool_calls = 0
    last_stop: str | None = None
    error_msg: str | None = None

    for line in raw_jsonl.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = event.get("type")
        if etype == "tool_execution_start":
            tool_calls += 1
        if etype == "message_end":
            msg = event.get("message") or {}
            if msg.get("role") != "assistant":
                continue
            last_stop = msg.get("stopReason") or last_stop
            if msg.get("errorMessage"):
                error_msg = str(msg.get("errorMessage"))
            u = msg.get("usage") or {}
            for k in usage_sum:
                val = u.get(k)
                if isinstance(val, (int, float)):
                    usage_sum[k] += int(val)
            txt = "".join(
                c.get("text", "") for c in (msg.get("content") or [])
                if isinstance(c, dict) and c.get("type") == "text"
            )
            if txt.strip():
                texts.append(txt.strip())

    # 优先选结构完整的最后一份正文；都没有时返回最长文本供报错诊断
    complete = [t for t in texts if parser.validate_report_md(t) is None]
    report_md = complete[-1] if complete else (max(texts, key=len) if texts else "")
    usage_sum["tool_calls"] = tool_calls
    usage_sum["stop_reason"] = last_stop  # type: ignore[assignment]
    if error_msg:
        usage_sum["error_message"] = error_msg  # type: ignore[assignment]
    return report_md, usage_sum, len(complete)


def execute_pi_report(target: date, source: str = "manual") -> tuple[str, dict[str, Any], float, int]:
    """调用 pi 生成 target 日复盘并实时记录执行轨迹；失败也会落运行记录后抛 RuntimeError。

    返回 (report_md, usage, elapsed_seconds, run_id)。
    """
    started = _utc_now()
    t0 = started.timestamp()
    api_key = resolve_api_key()
    if not api_key:
        raise RuntimeError("未配置 SUB2API_API_KEY")
    agent_dir = _prepare_agent_dir(api_key)
    run_id = trace.create_run(target, source, model_name())
    run_dir = DATA_DIR / "runs" / f"{target.isoformat()}-{int(t0)}-r{run_id}"
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "pi.jsonl"
    err_path = run_dir / "pi.err"
    trace.set_run_work_dir(run_id, str(run_dir))
    trace.append_event(
        run_id, "status", f"启动 pi 复盘 · D={target.isoformat()}",
        summary=f"模型 {model_name()}，自适应思考（无 budget_tokens），白名单 10 个只读工具",
        detail=f"agent_dir={agent_dir}\nwork_dir={run_dir}\nextension={EXTENSION_PATH}",
    )

    pi_bin = pi_binary() or "pi"
    cmd = [
        pi_bin,
        "-a",
        "-p",
        "--mode", "json",
        "--session-dir", str(run_dir / "sessions"),
        "--no-context-files",
        "--no-skills",
        "--agent-dir", str(agent_dir),
        "--model", f"{PROVIDER_ID}/{model_name()}",
        "--thinking", "high",
        "--extension", str(EXTENSION_PATH),
        "--prompt-template", str(PROMPTS_DIR),
        "--tools", TOOLS_ALLOWLIST,
        "--system-prompt", SYSTEM_PROMPT,
        "--append-system-prompt", CONCISE_APPEND_PROMPT,
        f"/daban-fupan {target.isoformat()}",
    ]
    env = os.environ.copy()
    env.pop("ANTHROPIC_API_KEY", None)
    env.setdefault("ALPHAAGENT_API_BASE", "http://alphaagent-api:8000" if Path("/app/alphaagent").exists() else "http://localhost:8080")
    env["TZ"] = "Asia/Shanghai"

    recorder = trace.TraceRecorder(run_id)
    stop_tail = threading.Event()

    def _tail_loop() -> None:
        while not stop_tail.is_set():
            try:
                recorder.flush_file(log_path, final=False)
            except Exception:  # noqa: BLE001
                LOGGER.exception("ai_shortline trace tail flush failed run_id=%s", run_id)
            stop_tail.wait(2.0)

    tail_thread = threading.Thread(target=_tail_loop, name=f"ai-fupan-trace-{run_id}", daemon=True)
    tail_thread.start()
    LOGGER.info("ai_shortline pi run started run_id=%s trade_date=%s model=%s dir=%s", run_id, target, model_name(), run_dir)

    proc: subprocess.Popen | None = None
    return_code: int | None = None
    try:
        with log_path.open("w", encoding="utf-8") as out_f, err_path.open("w", encoding="utf-8") as err_f:
            proc = subprocess.Popen(
                cmd,
                cwd=str(run_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out_f,
                stderr=err_f,
                start_new_session=True,
            )
            try:
                return_code = proc.wait(timeout=RUN_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=10)
                raise RuntimeError(f"pi 复盘超过 {RUN_TIMEOUT_SECONDS} 秒硬超时，已终止进程组") from None
    finally:
        stop_tail.set()
        tail_thread.join(timeout=10)
        try:
            recorder.flush_file(log_path, final=True)
        except Exception:  # noqa: BLE001
            LOGGER.exception("ai_shortline final trace flush failed run_id=%s", run_id)

    elapsed = datetime.now(timezone.utc).timestamp() - t0
    raw_jsonl = log_path.read_text(encoding="utf-8", errors="ignore") if log_path.is_file() else ""
    report_md, usage, _complete_count = _extract_jsonl_report(raw_jsonl)
    err_tail = err_path.read_text(encoding="utf-8", errors="ignore")[-1200:] if err_path.is_file() else ""

    if return_code != 0 or not report_md:
        err_msg = f"pi 进程退出码 {return_code}" + (f"：{usage.get('error_message')}" if usage.get("error_message") else "")
        trace.finish_run(run_id, status="failed", return_code=return_code, duration_seconds=elapsed, usage=usage, error=err_msg)
        trace.append_event(run_id, "error", "pi 进程异常退出", summary=err_msg, detail=err_tail or err_msg, is_error=True)
        raise RuntimeError(f"{err_msg}（stderr 尾部：{err_tail[-300:] or '空'}）")

    validation_error = parser.validate_report_md(report_md)
    if validation_error:
        err_msg = (
            f"复盘正文未通过完整性校验：{validation_error}（stopReason={usage.get('stop_reason')}, "
            f"output_tokens={usage.get('output')}, 工具调用 {usage.get('tool_calls')} 次）"
        )
        trace.finish_run(run_id, status="failed", return_code=return_code, duration_seconds=elapsed, usage=usage, error=err_msg)
        trace.append_event(run_id, "error", "复盘正文校验失败", summary=err_msg, detail=report_md[-1500:], is_error=True)
        raise RuntimeError(err_msg)

    parsed_preview = parser.parse_report_summary(report_md)
    hard_errors = parser.validate_picks_hard_rules(
        report_md, parsed_preview, _fetch_d_close_map(target, parsed_preview.get("picks") or [])
    )
    if hard_errors:
        err_msg = "代码硬规则复核未通过：" + "；".join(hard_errors[:5])
        trace.finish_run(run_id, status="failed", return_code=return_code, duration_seconds=elapsed, usage=usage, error=err_msg)
        trace.append_event(
            run_id, "error", "代码硬规则复核未通过（名单未写入交割单）",
            summary=_preview_str(hard_errors[0]),
            detail="\n".join(hard_errors) + "\n\n模型解析出的 picks：\n" + json.dumps(parsed_preview.get("picks"), ensure_ascii=False, indent=2),
            is_error=True,
        )
        raise RuntimeError(err_msg)

    trace.finish_run(run_id, status="succeeded", return_code=return_code, duration_seconds=elapsed, usage=usage, error=None)
    trace.append_event(
        run_id, "status", f"复盘完成并通过格式校验（{len(report_md)} 字）",
        summary=f"耗时 {elapsed:.0f}s，工具调用 {usage.get('tool_calls')} 次，输出 token {usage.get('output')}",
    )
    LOGGER.info("ai_shortline pi run succeeded run_id=%s trade_date=%s elapsed=%.1fs chars=%d",
                run_id, target, elapsed, len(report_md))
    return report_md, usage, elapsed, run_id


def _preview_str(text: str, limit: int = 150) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def _fetch_d_close_map(target: date, picks: list[dict[str, Any]]) -> dict[str, float]:
    """从本地日线库取目标 D 的收盘价用于打板价复核；查询失败时返回空表（跳过价格核对，其余硬规则照查）。"""
    vts = [str(p.get("vt_symbol")) for p in picks if p.get("vt_symbol")]
    if not vts:
        return {}
    try:
        bt = schema.stock_daily_bars
        with session_scope() as session:
            rows = session.execute(
                select(bt.c.vt_symbol, bt.c.close_price).where(bt.c.trade_date == target, bt.c.vt_symbol.in_(vts))
            ).all()
        return {str(r[0]): float(r[1]) for r in rows}
    except Exception:  # noqa: BLE001
        LOGGER.warning("fetch d_close_map failed for %s, skip price hard check", target)
        return {}


# ── 对外运行入口（同步批处理 + 异步 API + 定时漏跑自检） ──


def _latest_complete_trading_date() -> date | None:
    from alphaagent.server.services.data_sync import _latest_complete_daily_date_for_research

    return _latest_complete_daily_date_for_research()


def resolve_target_date(trade_date: date | str | None) -> date | None:
    if isinstance(trade_date, date):
        return trade_date
    if isinstance(trade_date, str) and trade_date.strip():
        return date.fromisoformat(trade_date.strip()[:10])
    return _latest_complete_trading_date()


def run_blocking(target: date, source: str = "manual", force: bool = True) -> dict[str, Any]:
    """同步执行指定日期复盘并落库+同步交割单；被占位则返回 skipped。供批处理与历史补跑共用。"""
    if not _claim_run(target, source=source, force=force):
        return {"trade_date": target.isoformat(), "status": "skipped", "message": f"{target.isoformat()} 已存在或在生成，跳过"}
    t0 = datetime.now(timezone.utc).timestamp()
    try:
        report_md, usage, elapsed, run_id = execute_pi_report(target, source=source)
        parsed = parser.parse_report_summary(report_md)
        _finish_success(target, report_md, parsed, elapsed, usage, run_id=run_id)
        try:
            ledger.sync_ledger_from_reports()
        except Exception:  # noqa: BLE001
            LOGGER.exception("ai_shortline ledger sync failed")
        return {
            "trade_date": target.isoformat(), "status": "succeeded", "run_id": run_id,
            "chars": len(report_md), "duration_seconds": round(elapsed, 1),
            "main_line": parser.parse_main_line(report_md), "picks_count": len(parsed.get("picks") or []),
            "rows_read": int(usage.get("tool_calls") or 0), "rows_written": 1,
            "message": f"{target.isoformat()} AI 复盘已生成（{len(report_md)} 字，耗时 {elapsed:.0f}s）",
        }
    except Exception as exc:
        elapsed = datetime.now(timezone.utc).timestamp() - t0
        _finish_failure(target, str(exc), elapsed)
        return {"trade_date": target.isoformat(), "status": "failed", "error": str(exc)}


def run_sync_job(params: dict[str, Any], progress: Any = None) -> dict[str, Any]:
    """供 data_sync.run_job（定时批次/数据管理手动同步）调用：同步执行并返回结果。"""
    force = bool(params.get("force", False))
    target = resolve_target_date(params.get("trade_date"))
    if target is None:
        return {"status": "skipped", "rows_read": 0, "rows_written": 0, "message": "数据库暂无完整交易日日线"}
    if progress:
        progress({"stage": "pi 复盘生成中", "current_label": f"D={target.isoformat()}"})
    result = run_blocking(target, source="job", force=force)
    if result.get("status") == "skipped":
        return {"status": "skipped", "rows_read": 0, "rows_written": 0, "message": result.get("message") or "跳过"}
    if result.get("status") != "succeeded":
        raise RuntimeError(str(result.get("error") or "复盘失败"))
    return {"status": "ok", **{k: result[k] for k in ("rows_read", "rows_written", "message") if k in result}}


def _async_worker(target: date) -> None:
    t0 = datetime.now(timezone.utc).timestamp()
    try:
        report_md, usage, elapsed, run_id = execute_pi_report(target, source="manual")
        parsed = parser.parse_report_summary(report_md)
        _finish_success(target, report_md, parsed, elapsed, usage, run_id=run_id)
        try:
            ledger.sync_ledger_from_reports()
        except Exception:  # noqa: BLE001
            LOGGER.exception("ai_shortline ledger sync after async report failed")
    except Exception as exc:  # noqa: BLE001
        elapsed = datetime.now(timezone.utc).timestamp() - t0
        LOGGER.exception("ai_shortline async report failed trade_date=%s", target)
        try:
            _finish_failure(target, str(exc), elapsed)
        except Exception:  # noqa: BLE001
            LOGGER.exception("ai_shortline failed to record failure status trade_date=%s", target)


def start_report_async(
    trade_date: date | str | None = None,
    *,
    source: str = "manual",
    force: bool = False,
) -> dict[str, Any]:
    """供 API / reconcile 调用：抢占占位后立刻返回，后台线程跑 pi。"""
    target = resolve_target_date(trade_date)
    if target is None:
        raise RuntimeError("数据库暂无完整交易日日线，无法确定复盘日期")
    err = preflight_error()
    if err:
        raise RuntimeError(err)
    claimed = _claim_run(target, source=source, force=force)
    if not claimed:
        existing = get_report(target)
        already_running = (existing or {}).get("status") == "running"
        return {
            "trade_date": target.isoformat(),
            "status": (existing or {}).get("status") or "running",
            "already_running": already_running,
            "triggered": False,
        }
    thread = threading.Thread(target=_async_worker, args=(target,), name=f"ai-fupan-{target.isoformat()}", daemon=True)
    thread.start()
    return {
        "trade_date": target.isoformat(),
        "status": "running",
        "already_running": False,
        "triggered": True,
    }


def reconcile_daily_report(now: datetime | None = None) -> dict[str, Any]:
    """交易日盘后兜底：最新完整交易日还没有成功报告且重试次数未超上限时自动补跑。"""
    now_cn = now.astimezone(CHINA_TZ) if now is not None else datetime.now(CHINA_TZ)
    # 17:30 前东财池/本地日线可能未齐，不跑 EOD 报告
    if now_cn.weekday() >= 5 or now_cn.time() < time(17, 30):
        return {"triggered": False, "reason": "非盘后时段"}
    if get_running_info() is not None:
        return {"triggered": False, "reason": "已有复盘任务在运行"}
    target = _latest_complete_trading_date()
    if target is None:
        return {"triggered": False, "reason": "无完整交易日"}
    existing = get_report(target)
    if existing and existing.get("status") == "succeeded":
        return {"triggered": False, "reason": "最新交易日报告已存在", "trade_date": target.isoformat()}
    if existing and int(existing.get("attempts") or 0) >= MAX_AUTO_ATTEMPTS:
        return {"triggered": False, "reason": "已达自动重试上限，请手动重试", "trade_date": target.isoformat()}
    result = start_report_async(target, source="schedule_reconcile", force=False)
    return {**result, "reason": "reconcile 补跑"}
