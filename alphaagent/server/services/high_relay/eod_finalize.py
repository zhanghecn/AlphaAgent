"""高位接力打板盘后定版:信号状态推进 + 次日池计算。

退出推进用"从数据重算"而非增量状态,天然幂等(重复跑/补跑结果一致)。
口径(E3 卖出纪律 = exit_rules.e3_exit,与 backtest.py 共用同一实现):
- 买入日次起居每天只看尾盘:封住涨停→继续拿;尾盘封死跌停(收盘=跌停价)=卖不出去,
  顺延次日尾盘(limit_down_defer),顺延日同样按这三条走(涨停继续拿/跌停继续顺延/其余卖);
  其余情形尾盘按收盘价卖(首日:炸板次日卖 break_day_close/次日未涨停卖 next_close_fail;
  之后:断板日卖 break_close)
- 两个提前跑的口子(只看连板高度):8 板以上偏弱开(开盘<+3%)→竞价直接卖
  (weak_open_auction,开盘价);6 板以上非深开(开盘>-5%)盘中跌破昨收 -8% →立马卖
  (intraday_break,昨收×0.92,按日线最低价复算)
- 一路涨停到第 15 个交易日 → 当日收盘卖(max_hold_close);末日仍跌停 → limit_down_locked
- 数据还没到退出日(含顺延路径未走完)→ holding(在持),streak_h = 买入日起连续涨停天数

残留状态定版(扫描漏检/服务中断兜底,与盘中/回测共用日篮和入场函数):
- 当日完整池先按9:25今开选前二;未触发名额留现金,低竞价候选不得递补;
- 严格突破+9%→ entered(首个可报价,开盘已高于触发价按开盘价);未突破 → no_trigger;
- 竞价≥9.5%顶格/超出今天开窗 → 对应回避;首触时刻不再参与成交判定。
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sqlalchemy import select

from alphaagent.server.db import schema
from alphaagent.server.db.session import get_engine, session_scope
from alphaagent.server.services.high_relay import (
    contracts, live_scan, pool as pool_mod, repository,
)
from alphaagent.server.services.high_relay.exit_rules import ExitDay, e3_exit
from alphaagent.server.services.first_relay.execution import open9_entry

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")

_TOUCH_EDGES = (9 * 60 + 45, 10 * 60, 10 * 60 + 15, 10 * 60 + 30, 10 * 60 + 45,
                11 * 60, 11 * 60 + 15, 11 * 60 + 30, 13 * 60 + 15, 13 * 60 + 30,
                13 * 60 + 45, 14 * 60, 14 * 60 + 15, 14 * 60 + 30, 14 * 60 + 45, 15 * 60)


def run_eod_finalize() -> dict[str, object]:
    """盘后主入口:回填首触时间 + 定版今日信号 + 推进在持退出 + 计算次日池。"""
    data_date = pool_mod.latest_daily_date()
    if data_date is None:
        return {"status": "skipped", "message": "数据库无日线"}
    touched = _backfill_touch_times(data_date)
    recovered = _backfill_missing_pool_signals(data_date)
    settled = _settle_residual_signals(data_date)
    finalized = _finalize_exits(data_date)
    pool_result = pool_mod.compute_pool(data_date)
    entries = pool_result.get("entries") or []
    exec_date = date.fromisoformat(str(pool_result["exec_date"]))
    saved = repository.save_pool(exec_date, entries, contracts.HPR_RULES_VERSION)
    message = (f"数据日 {data_date}:首触回填 {touched};漏扫补建 {recovered};"
               f"残留定版 {settled};退出推进 {finalized['closed']} 笔/{finalized['holding']} 在持;"
               f"次日池 {exec_date} = {saved} 只"
               f"(出手 {pool_result['filter_stats'].get('actionable')}: "
               + "/".join(f"{pk}{pool_result['filter_stats'].get(f'act_{pk}', 0)}"
                          for pk in contracts.POINT_KEYS)
               + f",昨日涨停 {pool_result.get('mkt_lim_tm1')})")
    logger.info("hpr eod finalize: %s", message)
    return {"status": "ok",
            "rows_read": finalized["processed"] + len(entries),
            "rows_written": saved + finalized["closed"] + settled + recovered + touched,
            "message": message}


def _bucket_touch(hhmmss: str | None) -> str | None:
    """首封时刻 HH:MM:SS → 15mK周期末刻 HH:MM(集合竞价封板归09:45; 越界归最近段)."""
    if not hhmmss:
        return None
    try:
        h, m = int(hhmmss[:2]), int(hhmmss[3:5])
    except (ValueError, IndexError):
        return None
    mins = h * 60 + m
    if mins <= _TOUCH_EDGES[0]:
        return "09:45"
    for e in _TOUCH_EDGES:
        if mins <= e:
            return f"{e // 60:02d}:{e % 60:02d}"
    return "15:00"


def _backfill_touch_times(data_date: date) -> int:
    """当日涨停池快照(zt封板+zbgc炸板)首次封板时间 fbt → w2s_touch_times 增量.

    与 w2s eod 同口径同表(全市场通用心跳表,幂等 upsert),本服务自足不依赖 w2s 任务。
    """
    engine = get_engine()
    snaps = pd.read_sql(
        select(schema.limit_up_pool_snapshots.c.vt_symbol,
               schema.limit_up_pool_snapshots.c.first_limit_time)
        .where(schema.limit_up_pool_snapshots.c.trade_date == data_date,
               schema.limit_up_pool_snapshots.c.pool_type.in_(["zt", "zbgc"])),
        engine)
    if snaps.empty:
        return 0
    rows = [{"vt_symbol": str(r.vt_symbol), "trade_date": data_date,
             "touch": touch, "source": "zt_pool"}
            for r in snaps.itertuples()
            if (touch := _bucket_touch(r.first_limit_time))]
    return repository.upsert_touch_times(rows)


def _load_bars(vts: list[str], start: date, end: date) -> pd.DataFrame:
    """读日线并补 prev_close/is_lim(与 pool.derive_daily 同口径的轻量版)。"""
    engine = get_engine()
    bars = pd.read_sql(
        select(schema.stock_daily_bars.c.vt_symbol,
               schema.stock_daily_bars.c.trade_date,
               schema.stock_daily_bars.c.open_price,
               schema.stock_daily_bars.c.high_price,
               schema.stock_daily_bars.c.low_price,
               schema.stock_daily_bars.c.close_price)
        .where(schema.stock_daily_bars.c.vt_symbol.in_(vts),
               schema.stock_daily_bars.c.trade_date >= start,
               schema.stock_daily_bars.c.trade_date <= end),
        engine, parse_dates=["trade_date"])
    if bars.empty:
        return bars
    bars.sort_values(["vt_symbol", "trade_date"], inplace=True, ignore_index=True)
    g = bars.groupby("vt_symbol", sort=False)
    bars["prev_close"] = g["close_price"].shift(1)
    bars["limit_price"] = np.round(bars["prev_close"] * 1.10 + 1e-9, 2)
    elig = bars["prev_close"].notna() & (bars["prev_close"] > 0)
    bars["is_lim"] = elig & ((bars["close_price"] - bars["limit_price"]).abs() <= 1e-6)
    # 跌停价/尾盘封死跌停/竞价封死跌停(v7.35 卖出纪律;与 pool.derive_daily 同口径)
    bars["down_limit_price"] = np.round(bars["prev_close"] * 0.90 + 1e-9, 2)
    bars["is_dnlim"] = elig & ((bars["close_price"] - bars["down_limit_price"]).abs() <= 1e-6)
    bars["open_dnlim"] = elig & ((bars["open_price"] - bars["down_limit_price"]).abs() <= 1e-6)
    return bars


def _dyn_group_for_date(data_date: date) -> str:
    """漏扫补建使用当月的口诀组,避免跨月后用当前组误判历史。"""
    from alphaagent.server.services.high_relay import service

    states, asof = service._load_dyn_states()
    month = data_date.isoformat()[:7]
    if month in states:
        return str(states[month])
    # 新月份尚未物化时与盘中 current_dyn_group 一致:沿用最近物化月,不擅自双开。
    if asof and asof < month and asof in states:
        return str(states[asof])
    return "both"


def _backfill_missing_pool_signals(data_date: date) -> int:
    """漏扫补建与盘中共用9:25前二和+9%触发,不按首触时刻另算一套。"""
    pool = repository.load_pool(data_date)
    signals = repository.load_signal_map(data_date)
    missing = {str(entry["vt_symbol"]) for entry in pool} - set(signals)
    if not missing:
        return 0
    vts = sorted({str(entry["vt_symbol"]) for entry in pool})
    bars = _load_bars(vts, data_date - timedelta(days=20), data_date)
    bmap = {(str(r.vt_symbol), r.trade_date.date()): r for r in bars.itertuples()} \
        if not bars.empty else {}
    items = {vt: {"open_price": bmap[(vt, data_date)].open_price,
                  "high_price": bmap[(vt, data_date)].high_price,
                  "last_price": bmap[(vt, data_date)].close_price}
             for vt in vts if (vt, data_date) in bmap}
    capital_blocked = any(sig["trade_date"] < data_date
                          for sig in repository.load_open_entry_signals())
    candidates = live_scan._basket_candidates(
        pool, items, _dyn_group_for_date(data_date), capital_blocked=capital_blocked)
    writes = 0
    for row in candidates:
        vt = str(row["vt_symbol"])
        if vt not in missing:
            continue
        patch = dict(row["patch"])
        if row.get("selected") and row.get("entry_price") is not None:
            patch.update(status="entered", entry_price=row["entry_price"])
        elif patch.get("status") is None:
            patch["status"] = "no_trigger"
        repository.upsert_signal(data_date, vt, **patch)
        writes += 1
    return writes


def _settle_residual_signals(data_date: date) -> int:
    """定版残留watching:按当日完整池复原9:25前二和+9%触发结果。"""
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        rows = session.execute(
            select(schema.hpr_signals)
            .where(schema.hpr_signals.c.trade_date <= data_date)
            .where(schema.hpr_signals.c.status.in_(["watching", "sealed_watch"]))
        ).mappings().all()
        entries = [dict(r) for r in session.execute(
            select(schema.hpr_signals)
            .where(schema.hpr_signals.c.trade_date <= data_date)
            .where(schema.hpr_signals.c.entry_price.is_not(None))
        ).mappings().all()]
    pend = [dict(r) for r in rows]
    if not pend:
        return 0
    vts = sorted({str(r["vt_symbol"]) for r in pend})
    start = min(r["trade_date"] for r in pend)
    bars = _load_bars(vts, start, data_date)
    bmap = {(str(r.vt_symbol), r.trade_date.date()): r for r in bars.itertuples()} \
        if not bars.empty else {}
    settled = 0
    for day in sorted({r["trade_date"] for r in pend}):
        daily = [r for r in pend if r["trade_date"] == day]
        pool = repository.load_pool(day)
        pool_vts = sorted({str(entry["vt_symbol"]) for entry in pool} | set(vts))
        day_bars = _load_bars(pool_vts, day - timedelta(days=20), day)
        day_map = {(str(r.vt_symbol), r.trade_date.date()): r
                   for r in day_bars.itertuples()} if not day_bars.empty else bmap
        items = {vt: {"open_price": day_map[(vt, day)].open_price,
                      "high_price": day_map[(vt, day)].high_price,
                      "last_price": day_map[(vt, day)].close_price}
                 for vt in pool_vts if (vt, day) in day_map}
        capital_blocked = any(entry["trade_date"] < day
                              and (entry.get("exit_date") is None or day <= entry["exit_date"])
                              for entry in entries)
        candidates = live_scan._basket_candidates(
            pool, items, _dyn_group_for_date(day), capital_blocked=capital_blocked)
        by_code = {str(row["vt_symbol"]): row for row in candidates}
        for sig in daily:
            vt = str(sig["vt_symbol"])
            sig_base = {k: sig.get(k) for k in
                        ("name", "group4", "point", "prev_close", "limit_price")}
            row = by_code.get(vt)
            if row is not None:
                patch = {**sig_base, **dict(row["patch"])}
                entry_price = row.get("entry_price") if row.get("selected") else None
            else:
                # 极旧信号缺盘前池时只按本票+9%补全,不猜其他候选的先后。
                patch = sig_base
                bar = day_map.get((vt, day))
                entry_price = (open9_entry(float(bar.open_price), float(bar.high_price),
                                           float(sig["prev_close"]))
                               if bar is not None and sig.get("weight") is not None else None)
            if entry_price is not None:
                patch.update(status="entered", entry_price=entry_price)
                entries.append({"trade_date": day, "exit_date": None, "vt_symbol": vt})
            elif patch.get("status") is None:
                patch["status"] = "no_trigger"
            repository.upsert_signal(day, vt, **patch)
            settled += 1
    return settled


def _finalize_exits(data_date: date) -> dict[str, int]:
    """推进所有未了结信号到 data_date 口径(E3 卖出,与 backtest.py 逐行一致)。"""
    open_signals = repository.load_open_entry_signals()
    if not open_signals:
        return {"closed": 0, "holding": 0, "processed": 0}
    vts = sorted({str(s["vt_symbol"]) for s in open_signals})
    min_date = min(s["trade_date"] for s in open_signals)
    bars = _load_bars(vts, min_date - timedelta(days=20), data_date)

    closed = holding = 0
    max_hold = contracts.MAX_HOLD_DAYS
    for sig in open_signals:
        vt = str(sig["vt_symbol"])
        entry_date = sig["trade_date"]
        entry_price = float(sig["entry_price"])
        limit_price = float(sig["limit_price"])
        # 已有行基础字段随行带回(裸 upsert 缺 prev_close 列撞非空;与 settle 同修,2026-10-01)
        sig_base = {k: sig.get(k) for k in
                    ("name", "group4", "point", "prev_close", "limit_price")}
        sub = bars[(bars["vt_symbol"] == vt)
                   & (bars["trade_date"] >= pd.Timestamp(entry_date))
                   & (bars["trade_date"] <= pd.Timestamp(data_date))] if not bars.empty else pd.DataFrame()
        if sub.empty:
            repository.upsert_signal(entry_date, vt, status="pending_exit", **sig_base)
            holding += 1
            continue
        # 统一 date 类型(pandas3 下 Timestamp 与 date 不可比较/作键);写库 exit_date 即 date
        sub = sub.copy()
        sub["trade_date"] = sub["trade_date"].dt.date
        rows = list(sub.itertuples())
        first = rows[0]
        # 封板判定=收盘涨停(与 pool.derive_daily 的 is_lim 等价)
        sealed = (abs(float(first.close_price) - limit_price) <= 1e-6
                  and bool(first.is_lim))
        # E3 卖出纪律 = exit_rules.e3_exit(与回测共用同一实现,不再各写一份):
        # 买入日次日起每天只看尾盘——涨停继续拿/封死跌停卖不出顺延次日尾盘/其余收盘卖;
        # 8 板以上偏弱开竞价卖、6 板以上非深开盘中破昨收 -8% 立马卖(按日线最低价复算)
        n_board = contracts.group4_n_board(sig.get("group4"))
        days = [ExitDay(open=float(r.open_price), low=float(r.low_price),
                        close=float(r.close_price), prev_close=float(r.prev_close),
                        limit_up=bool(r.is_lim), limit_down=bool(r.is_dnlim),
                        open_at_limit_down=bool(r.open_dnlim))
                for r in rows[1:max_hold + 1]]
        e3 = e3_exit(sealed, n_board, days, max_hold=max_hold)
        # streak_h = 买入日起连续涨停天数(炸板票回封后照数;连板高度=接力板数 N + streak_h,
        # 与 exit_rules 的 boards 同口径,盘中扫描 holding_boards 据此判两条提前跑)
        streak_h = 1 if sealed else 0
        for r in rows[1:]:
            if not bool(r.is_lim):
                break
            streak_h += 1
        if e3.unfinished:
            # 数据未到退出日(含跌停顺延/反包继续拿路径未走完):明天再推进
            repository.upsert_signal(entry_date, vt, status="holding",
                                     sealed=sealed, streak_h=streak_h, **sig_base)
            holding += 1
            continue
        exit_day = rows[int(e3.offset)].trade_date
        exit_price = float(e3.price)
        repository.upsert_signal(
            entry_date, vt, status="closed", sealed=sealed, streak_h=streak_h,
            exit_date=exit_day, exit_price=exit_price, exit_reason=e3.reason,
            ret_pct=round((exit_price / entry_price - 1) * 100, 3), **sig_base)
        closed += 1
    return {"closed": closed, "holding": holding, "processed": len(open_signals)}
