"""高位接力打板盘中每分钟扫描:竞价门(今天开窗) + 触板即买。

口径(连板链组合方案 A1~D2,2026-09-25 定稿):
- 扫描窗口 09:30~15:00 全日;链条件已命中的候选票(actionable)才触发,雷达票只展示
- 竞价定型(9:30 首跳开盘价):
    开盘涨幅 ≥9.5%(顶格)→ skipped_gap(排队买不到,正常开盘口径外,终态)
    三接四阴开盘 <0% → skipped_auction(板深低开=没人接,终态)
    不在方案「今天开」窗(如 A1 要 6~9.5,B1 要 3~5)→ skipped_auction(终态)
- 打板触发:现价首次 ≥ 涨停价 → entered,买入价=涨停价
- 卖出由 EOD 定版(E3=exit_rules.e3_exit,与 backtest.py 共用:买入日次日起每天只看尾盘——
  涨停继续拿、封死跌停卖不出去顺延次日尾盘、其余尾盘卖;15 日兜底)
- 持仓盘中提示(v7.36,_scan_holdings):8 板以上偏弱开→竞价直接卖;6 板以上非深开盘中跌破
  昨收 -8%→立马卖。只写 sell_alert 提示不改状态,盘后按日线最低价复算同一口径
- 现货快照 freshness 以 trade_time 日期兜底(节假日不交易不产生假信号)
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import text

from alphaagent.server.db.session import get_engine
from alphaagent.server.services.high_relay import (
    contracts, execution, ladder_rule, pair_rule, pool as pool_mod, repository,
)

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")
_ADVISORY_LOCK_KEY = 726103
MIN_SPOT_FRESH_SYMBOLS = 3000    # 现货新鲜度门槛(全市场应有量级)

_TERMINAL_STATUSES = {
    "skipped_auction", "skipped_gap", "late_touch", "no_trigger", "closed",
    "skipped_priority",  # 仅兼容历史数据,现行规则不再有原口诀优先
    execution.SKIPPED_HOLDING, execution.SKIPPED_LATER, execution.SKIPPED_TIMING,
}


class LiveScanAlreadyRunningError(RuntimeError):
    """高位接力盘中扫描已有任务在执行。"""


def in_scan_window(now: datetime) -> bool:
    """是否处于扫描窗口(工作日 09:30~15:00)。"""
    if now.weekday() >= 5:
        return False
    current = now.timetz().replace(tzinfo=None)
    return time(*contracts.SCAN_START) <= current <= time(*contracts.SCAN_END)


def run_live_scan_tick(now: datetime | None = None) -> dict[str, object]:
    """执行一次分钟扫描(调度每分钟触发;窗口外直接跳过)。"""
    started = datetime.now(SHANGHAI)
    if not in_scan_window(started):
        return {"status": "skipped", "message": "不在扫描窗口(09:30~15:00 工作日)"}
    today = started.date()
    pool = repository.load_pool(today)
    if not pool:
        return {"status": "skipped", "message": f"{today} 无盘前池(等待盘后计算)"}
    try:
        with _scan_lock():
            result = _scan_once(today, pool, started)
    except LiveScanAlreadyRunningError:
        return {"status": "skipped", "message": "上一次扫描仍在执行,跳过"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("hpr live scan failed: %s", exc, exc_info=True)
        _save_run(today, started, status="failed", error=f"{exc.__class__.__name__}: {exc}",
                  pool_count=len(pool))
        return {"status": "failed", "message": f"{exc.__class__.__name__}"}
    return result


def _strong_access(entry: dict[str, object], group: str) -> tuple[bool, dict[str, object]]:
    """强市组出手资格与允许竞价窗;存量池也按当前 contracts 重算窗口。"""
    candidates = pool_mod.entry_candidates(entry)
    if group in ("strong", "both"):
        if not candidates:
            # 极旧池缺重算字段时保留存量门;字段完整的 B2 池必定重算为 todayx。
            return bool(entry.get("actionable")), entry
        gate = ",".join(pool_mod._gate_token(c) for c in candidates)
        return bool(entry.get("actionable")), {**entry, "auction_gate": gate}
    candidates = contracts.common_scheme_candidates(candidates)
    gate = ",".join(pool_mod._gate_token(c) for c in candidates)
    return bool(entry.get("actionable") and candidates), {**entry, "auction_gate": gate}


def _first_jump_status(entry: dict[str, object], auction_pct: float,
                       strong_ok: bool = True, weak_ok: bool = False) -> str | None:
    """竞价定型后的终态判定;None=继续观察等触板(今天开窗命中)。
    v7.1 动态口诀组:竞价门=启用组的候选窗并集(强市 auction_gate + 弱市 weak_gate),
    未启用组的窗不参与判定(强市候选在弱市组启用时不再拦弱市出手)。"""
    if auction_pct >= contracts.TODAY_CAP:
        return "skipped_gap"        # 顶格≥9.5%,排队买不到,正常开盘口径外
    if str(entry.get("group4")) == "三接四阴" and auction_pct < 0:
        return "skipped_auction"    # 板深低开=没人接(盘中回避;K系窗全≥0,不冲突)
    parts: list[str] = []
    if strong_ok and entry.get("auction_gate"):
        parts.append(str(entry["auction_gate"]))
    if weak_ok and entry.get("weak_gate"):
        parts.append(str(entry["weak_gate"]))
    if parts:
        in_any = False
        for part in ",".join(parts).split(","):   # 多窗: today[todayx]_{lo}_{hi}
            seg = part.split("_")
            if len(seg) == 3 and seg[0] in ("today", "todayx"):
                try:
                    lo, hi = float(seg[1]), float(seg[2])
                    # todayx=严格下界;B2 今开恰为 -3.5 也属于深开回避(v7.41)。
                    lower_ok = auction_pct > lo if seg[0] == "todayx" else auction_pct >= lo
                    if lower_ok and auction_pct < hi:
                        in_any = True
                        break
                except ValueError:
                    continue
        if not in_any:
            return "skipped_auction"            # 不在任何启用组候选「今天开」窗
    return None


def _point_after_auction(
    entry: dict[str, object],
    auction_pct: float,
    *,
    weak_ok: bool,
    point: str,
) -> tuple[str, str]:
    """竞价定型后的点位/级别重归属;盘中扫描与盘后漏扫补建共用。"""
    real_weak = None
    if weak_ok:
        real_weak = pool_mod.tag_weak(
            str(entry.get("group4")), entry.get("b1_open"),
            entry.get("b2_open"), entry.get("b3_open"),
            auction_pct=auction_pct, b1_turn=entry.get("b1_turn"),
            b2_turn=entry.get("b2_turn"), b3_turn=entry.get("b3_turn"),
            foundation_chg=entry.get("foundation_chg"),
            prev_wave60=entry.get("prev_wave60"),
            dist_h60=entry.get("dist_h60"),
            b1_type=entry.get("b1_type"), b2_type=entry.get("b2_type"),
            b3_type=entry.get("b3_type"), dist_ma10=entry.get("dist_ma10"),
            buy_price=entry.get("limit_price"),
            b1_f_turn_ratio=entry.get("b1_f_turn_ratio"))
    real_point = str(real_weak["no"]) if real_weak else None
    if real_point is None:
        # 弱市窗不含今开(如 both 双开落在强市窗)→ 强市复核兜底
        real_point = pool_mod.tag_point(
            str(entry.get("group4")), entry.get("b1_open"),
            entry.get("b2_open"), entry.get("b3_open"),
            auction_pct=auction_pct,
            b2_turn=entry.get("b2_turn"), b3_turn=entry.get("b3_turn"),
            foundation_chg=entry.get("foundation_chg"),
            pre10_pct=entry.get("pre10_pct"),
            foundation_pose=entry.get("foundation_pose"),
            anchor_pos=entry.get("anchor_pos"),
            anchor_dist=entry.get("anchor_dist"),
            dist_ma10=entry.get("dist_ma10"),
            b1_f_turn_ratio=entry.get("b1_f_turn_ratio"))
    level = ("A" if str(real_point).startswith("K")
             else contracts.POINT_LEVELS.get(real_point, "—"))
    return real_point, level


def _prepare_pool_access(pool: list[dict[str, object]], items: dict[str, dict],
                         group: str) -> dict[str, dict[str, object]]:
    """整池统一过09:25门；S1/S3都只产生候选，不预设跨票优先级。

    S3 的二板均开由同一 T-1 池内全部二板票计算；同票原口诀优先，双奇兵同开
    时保留 S1 归属。不同股票谁先真实触板仍由 execution 决定。
    """
    two_open_mean = ladder_rule.pool_two_open_mean(pool, items)
    access: dict[str, dict[str, object]] = {}
    for entry in pool:
        vt = str(entry["vt_symbol"])
        strong_ok, scan_entry = _strong_access(entry, group)
        weak_hit = str(entry.get("weak_point") or "—") != "—"
        weak_ok = weak_hit and (group in ("weak", "both")
                                or str(entry.get("weak_point")) in contracts.COMMON_POINT_KEYS)
        original_candidate = ((strong_ok or weak_ok)
                              and str(entry.get("point")) not in contracts.QIBING_POINT_KEYS)
        item = items.get(vt) or {}
        prev_close = entry.get("prev_close")
        open_price = _num(item.get("open_price"))
        auction_pct = (round((open_price / float(prev_close) - 1) * 100, 2)
                       if open_price and prev_close else None)
        original_ok = False
        if original_candidate and auction_pct is not None:
            original_ok = _first_jump_status(
                scan_entry, auction_pct, strong_ok=strong_ok, weak_ok=weak_ok) is None
        avoided = bool(entry.get("avoid_static"))
        s1_candidate = bool(entry.get("pair_candidate")) and not avoided
        s1_ok = (s1_candidate and auction_pct is not None
                 and pair_rule.pair_open_ok(auction_pct))
        triple_candidate = bool(entry.get("triple_candidate")) and not avoided
        triple_ok = (triple_candidate and auction_pct is not None
                     and ladder_rule.triple_open_ok(auction_pct, two_open_mean))
        special_candidate = s1_candidate or triple_candidate
        special_ok = bool(s1_ok or triple_ok)
        special_point = (pair_rule.PAIR_POINT if s1_ok else ladder_rule.TRIPLE_POINT if triple_ok
                         else pair_rule.PAIR_POINT if s1_candidate else ladder_rule.TRIPLE_POINT)
        access[vt] = {
            "original_ok": original_ok, "original_candidate": original_candidate,
            "special_ok": special_ok, "special_candidate": special_candidate,
            "special_point": special_point, "s1_ok": bool(s1_ok), "triple_ok": bool(triple_ok),
            "two_open_mean": two_open_mean,
            "scan_entry": scan_entry, "strong_ok": strong_ok, "weak_ok": weak_ok,
            "auction_pct": auction_pct,
        }
    return access


def _scan_once(today: date, pool: list[dict[str, object]], now: datetime) -> dict[str, object]:
    from alphaagent.data_sources.akshare_adapter import (AkShareAdapter,
    count_fresh_spot_items)

    spot = AkShareAdapter().all_stock_ohlcv_spot(force_refresh=True)
    items = {
        str(it.get("vt_symbol") or "").upper(): it
        for it in (spot.get("items") or []) if isinstance(it, dict)
    }
    fresh = count_fresh_spot_items(items, today, now)
    if fresh < MIN_SPOT_FRESH_SYMBOLS:
        _save_run(today, now, status="stale_spot", pool_count=len(pool),
                  spot_active_symbols=fresh,
                  message=f"现货快照非今日数据(新鲜 {fresh}),跳过(节假日或数据源异常)")
        return {"status": "skipped", "message": "现货快照非今日数据"}

    signals = repository.load_signal_map(today)
    # v7.1 动态口诀组:当前组启用哪组,哪组的候选才触发(另一组候选只展示;
    # both=双开;无物化兜底 both)。判定读 service 进程缓存(1h),不每跳打库。
    from alphaagent.server.services.high_relay import service as hpr_service
    grp = str(hpr_service.current_dyn_group().get("group") or "both")
    access = _prepare_pool_access(pool, items, grp)
    touched = entered = auction_skipped = 0
    writes: list[tuple[str, dict[str, object]]] = []
    touches: list[tuple[str, dict[str, object], object, float]] = []
    # 同日只买首触一只;跨日仅同票持仓阻止重复买,其他股票不互斥。
    open_by_code = {str(sig["vt_symbol"]): sig
                    for sig in repository.load_open_entry_signals()}
    day_has_entry = any(sig.get("entry_price") is not None for sig in signals.values())

    for entry in pool:
        vt = str(entry["vt_symbol"])
        acc = access[vt]
        original_ok = bool(acc["original_ok"])
        original_candidate = bool(acc["original_candidate"])
        pair_candidate = bool(acc["special_candidate"])
        if not original_candidate and not pair_candidate:
            continue  # 雷达票、静态回避和未启用组候选不写交易信号
        special = pair_candidate and not original_ok
        if special:
            strong_ok, weak_ok = True, False
            scan_entry = acc["scan_entry"]
        else:
            strong_ok = bool(acc["strong_ok"])
            weak_ok = bool(acc["weak_ok"])
            scan_entry = acc["scan_entry"]
        if special:
            point, level = str(acc["special_point"]), "A"
        elif weak_ok:
            point, level = str(entry["weak_point"]), "A"
        else:
            point = str(entry.get("point") or "—")
            level = str(entry.get("level") or "—")
        patch: dict[str, object] = {
            "name": entry.get("name"), "group4": entry.get("group4"),
            "point": point, "level": level,
            "prev_close": entry.get("prev_close"),
            "limit_price": entry.get("limit_price"),
            "rules_version": contracts.HPR_RULES_VERSION,
        }
        item = items.get(vt)
        if item is None:
            continue
        sig = signals.get(vt)
        status = str(sig.get("status")) if sig else "watching"
        if status in _TERMINAL_STATUSES:
            continue
        last_price = _num(item.get("last_price"))
        open_price = _num(item.get("open_price"))
        volume = _num(item.get("volume")) or 0.0
        if volume <= 0 or last_price is None or last_price <= 0:
            continue
        prev_close = float(entry["prev_close"])
        limit_price = float(entry["limit_price"])
        patch["last_price"] = last_price
        patch["change_pct"] = round((last_price / prev_close - 1) * 100, 3)

        if status == "watching" and (sig is None or sig.get("auction_pct") is None):
            if open_price and open_price > 0:
                auction_pct = round((open_price / prev_close - 1) * 100, 2)
                patch["auction_pct"] = auction_pct
                if special:
                    if not bool(acc["special_ok"]):
                        patch["status"] = "skipped_auction"
                        auction_skipped += 1
                        writes.append((vt, patch))
                        continue
                    patch["point"] = str(acc["special_point"])
                    patch["level"] = "A"
                else:
                    term = _first_jump_status(scan_entry, auction_pct,
                                              strong_ok=strong_ok, weak_ok=weak_ok)
                    if term is not None:
                        patch["status"] = term
                        auction_skipped += 1
                        writes.append((vt, patch))
                        continue
                    point, level = _point_after_auction(
                        entry, auction_pct, weak_ok=weak_ok, point=point,
                    )
                    patch["point"] = point
                    patch["level"] = level
        if status == "watching" and last_price >= limit_price - 1e-6:
            # 先记录真实发现触板的时刻,不在池遍历中直接成交。
            touch_time = (sig or {}).get("touched_at") or now
            patch["touched_at"] = touch_time
            touches.append((vt, patch, touch_time, limit_price))
            touched += 1
        else:
            writes.append((vt, patch))

    if touches:
        free_touches = []
        for vt, patch, touch_time, limit_price in touches:
            prior = open_by_code.get(vt)
            if prior is not None and prior["trade_date"] < today:
                patch["status"] = execution.SKIPPED_HOLDING
                writes.append((vt, patch))
            else:
                free_touches.append((vt, patch, touch_time, limit_price))
        touches = free_touches
    if touches and day_has_entry:
        for vt, patch, _, _ in touches:
            patch["status"] = execution.SKIPPED_LATER
            writes.append((vt, patch))
    elif touches:
        winner, _ = execution.choose_first_touch(
            [(vt, touch_time) for vt, _, touch_time, _ in touches])
        for vt, patch, _, limit_price in touches:
            if winner is None:
                patch["status"] = execution.SKIPPED_TIMING
            elif vt == winner:
                patch.update(status="entered", entry_price=limit_price, entry_time=now)
                entered += 1
            else:
                patch["status"] = execution.SKIPPED_LATER
            writes.append((vt, patch))

    for vt, patch in writes:
        repository.upsert_signal(today, vt, **patch)
    alerts = _scan_holdings(today, items, now)
    _save_run(today, now, status="ok", pool_count=len(pool),
              touched_count=touched, entered_count=entered, spot_active_symbols=fresh,
              message=f"口诀组={grp} 池 {len(pool)} / 新触发 {touched} / 新买入 {entered} / "
                      f"竞价回避 {auction_skipped} / 写 {len(writes)} / 持仓提示 {alerts}")
    return {"status": "ok", "group": grp, "pool": len(pool), "touched": touched,
            "entered": entered, "writes": len(writes), "sell_alerts": alerts}


def holding_boards(sig: dict[str, object]) -> int:
    """持仓高度=接力板数+买入日起连板数；支持 S3 的数字高位组。"""
    n_board = contracts.group4_n_board(sig.get("group4"))
    return n_board + int(sig.get("streak_h") or 0)


def _scan_holdings(today: date, items: dict[str, dict], now: datetime) -> int:
    """持仓盘中提示(v7.36 两条提前跑,与 exit_rules 同口径;不改状态,只写 sell_alert):
    8 板以上今天开得弱(开盘<+3%)→竞价直接卖;6 板以上不是深开(>-5%)且现价跌破昨收 -8%→立马卖。
    昨天封死跌停的(顺延路)没有「连板途中」语义,弱开不提示;今天刚买的 T+1 卖不了不提示。
    用户是否成交不做假设,盘后 eod_finalize 按日线最低价复算同一口径的退出。"""
    from alphaagent.server.services.high_relay.exit_rules import (
        BREAK_MIN_BOARDS, DEEP_OPEN_PCT, WEAK_OPEN_MAX_PCT, WEAK_OPEN_MIN_BOARDS, break_line,
    )
    open_pos = repository.load_open_entry_signals()
    if not open_pos:
        return 0
    engine = get_engine()
    alerts = 0
    for sig in open_pos:
        entry_day = sig["trade_date"]
        if entry_day >= today:
            continue
        vt = str(sig["vt_symbol"])
        item = items.get(vt)
        if item is None:
            continue
        last = _num(item.get("last_price"))
        open_price = _num(item.get("open_price"))
        prev_close = _num(item.get("previous_close"))
        if not last or not open_price or not prev_close or prev_close <= 0:
            continue
        boards = holding_boards(sig)
        open_pct = (open_price / prev_close - 1) * 100
        alert: str | None = None
        if boards >= WEAK_OPEN_MIN_BOARDS and open_pct < WEAK_OPEN_MAX_PCT:
            yesterday = pd.read_sql(
                text("SELECT close_price FROM stock_daily_bars WHERE vt_symbol = :v "
                     "AND trade_date < :t ORDER BY trade_date DESC LIMIT 1"),
                engine, params={"v": vt, "t": today})
            deferred = False
            if not yesterday.empty and abs(float(yesterday.close_price.iloc[0]) - round(prev_close * 0.9 + 1e-9, 2)) <= 1e-6:
                deferred = True   # 昨天封死跌停:顺延路,弱开不提示
            if abs(open_price - round(prev_close * 0.9 + 1e-9, 2)) > 1e-6 and not deferred:
                alert = "weak_open_auction"
        if alert is None and boards >= BREAK_MIN_BOARDS and open_pct > DEEP_OPEN_PCT \
                and last <= break_line(prev_close):
            alert = "intraday_break"
        patch: dict[str, object] = {
            "name": sig.get("name"), "group4": sig.get("group4"), "point": sig.get("point"),
            "prev_close": sig.get("prev_close"), "limit_price": sig.get("limit_price"),
            "last_price": last, "change_pct": round((last / prev_close - 1) * 100, 3),
        }
        if alert:
            patch.update(sell_alert=alert, sell_alert_at=now)
            alerts += 1
        repository.upsert_signal(entry_day, vt, **patch)
    return alerts


def _save_run(trade_date: date, started: datetime, *, status: str,
              pool_count: int | None = None, touched_count: int | None = None,
              entered_count: int | None = None, spot_active_symbols: int | None = None,
              message: str | None = None, error: str | None = None) -> None:
    finished = datetime.now(SHANGHAI)
    repository.save_scan_run(
        trade_date=trade_date, started_at=started, finished_at=finished,
        duration_ms=int((finished - started).total_seconds() * 1000),
        status=status, pool_count=pool_count, touched_count=touched_count,
        entered_count=entered_count, spot_active_symbols=spot_active_symbols,
        rules_version=contracts.HPR_RULES_VERSION, message=message, error=error,
    )


@contextmanager
def _scan_lock() -> Iterator[None]:
    engine = get_engine()
    if engine.dialect.name != "postgresql":
        yield
        return
    with engine.connect() as connection:
        acquired = bool(connection.execute(
            text("SELECT pg_try_advisory_lock(:k)"), {"k": _ADVISORY_LOCK_KEY}
        ).scalar_one())
        connection.commit()
        if not acquired:
            raise LiveScanAlreadyRunningError
        try:
            yield
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _ADVISORY_LOCK_KEY})
            connection.commit()


def _num(value: object) -> float | None:
    try:
        number = float(value) if value not in (None, "", "-") else None  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if number is not None and math.isfinite(number) else None
