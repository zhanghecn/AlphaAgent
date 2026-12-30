"""AI 短线推荐历史交割单：记录每日推荐快照，按日线实时复算模拟成交与收益。

模拟口径（透明、固定、无未来函数）：
- 买入日 = D 日之后第一个市场交易日 T；竞价开盘价须落在建议竞价区间内（若有区间），
  且非涨停一字开、盘中最高价触及打板价 B，才按涨停价 B 模拟成交；否则记为未成交并写明原因。
- 卖出 = T+1 开盘价卖出；若 T+1 开盘一字跌停无法卖出，顺延至后续首个非一字跌停开盘价（最多看 3 个交易日）。
- 收益未含手续费与滑点，逐票独立模拟（不做组合互斥过滤）；另提供「仅主选」汇总视图。
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Any

from sqlalchemy import delete, desc, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert

from alphaagent.server.db import schema
from alphaagent.server.services.ai_shortline import parser
from alphaagent.server.db.session import get_engine, session_scope
from alphaagent.server.services.high_relay.exit_rules import ExitDay, e3_exit

BUY_NOTE_STRICT = (
    "买入（统一零未来函数口径，不看竞价）：仅用 T 日盘中价格轨迹判定成交——盘中最高触及打板价 B 且最低跌破过 B"
    "（最低 < B，非全天一字 0 开板排不进）即视为在 B 排板成交。"
    "绝不使用收盘是否封死、全天炸板次数、全天末封时间或收盘换手率来决定是否成交（这些在盘中买入时点是未知的未来数据）；"
    "买入后若当天炸板未封死收盘，亏损如实计入交割单。日线无法区分瞬间摸板与封板持续时长，为近似口径。"
)
TOUCH_RULE_NOTE = BUY_NOTE_STRICT

SELL_NOTE_E3 = (
    "卖出（直接复用高位接力 E3 源码 e3_exit）：买入日次日起每天只看尾盘——收盘封住涨停继续拿、收盘封死跌停顺延次日再看、其余尾盘按收盘价卖；"
    "持仓高度（D 日 lbc + 买入日起连板数）≥8 板且偏弱开（<+3%）竞价直接卖，≥6 板且非深开（>-5%）盘中破昨收 -8% 立马市价卖；最多持有 15 个交易日。不含手续费滑点。"
)
SELL_NOTE_OPEN = (
    "卖出（旧口径对照）：T+1 开盘价卖出（一字跌停顺延最多看 3 日）。不含手续费与滑点，逐票独立模拟。"
)


def classify_board_type(lbc: int, prev_lu: bool, had_lu_10: bool) -> tuple[str, str]:
    """机器严格结构分类（不依赖模型自贴标签）：
    - lbc>=2：严格连板（连续涨停）；
    - lbc==1 且昨日未涨停且近10个交易日内有其它涨停：反包（断板后再板）；
    - lbc==1 且近10日无其它涨停：纯首板；其余：其它。
    """
    if lbc >= 2:
        return "lianban", f"{lbc}连板"
    if lbc == 1 and had_lu_10 and not prev_lu:
        return "fanbao", "反包"
    if lbc == 1:
        return "first", "首板"
    return "other", "其它"


def _r2(value: float | Decimal) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def limit_up_10pct(prev_close: float) -> float:
    return _r2(Decimal(str(prev_close)) * Decimal("1.10"))


def limit_down_10pct(prev_close: float) -> float:
    return _r2(Decimal(str(prev_close)) * Decimal("0.90"))


def parse_auction_bounds(auction_range: str | None) -> tuple[float | None, float | None]:
    if not auction_range:
        return None, None
    m = re.search(r"(\d+\.\d+)\s*[～~—–-]\s*(\d+\.\d+)", auction_range)
    if m:
        return float(m.group(1)), float(m.group(2))
    return None, None


def evaluate_trades(
    trades: list[dict[str, Any]],
    bars_by_symbol: dict[str, dict[date, dict[str, float]]],
    calendar_dates: list[date],
    pool_info: dict[tuple[str, date], dict[str, Any]] | None = None,
    rule: str = "strict",
    sell: str = "e3",
) -> list[dict[str, Any]]:
    """纯函数：根据推荐快照 + 行情字典 + 市场交易日历计算每条交割单结果。"""
    out: list[dict[str, Any]] = []
    for t in trades:
        d_date = t["d_date"]
        vt = t["vt_symbol"]
        limit_price = float(t["limit_price"])
        sym_bars = bars_by_symbol.get(vt, {})
        d_close = t.get("d_close")
        if d_close is None and d_date in sym_bars:
            d_close = sym_bars[d_date]["c"]

        later_days = [d for d in calendar_dates if d > d_date]
        t_date = later_days[0] if len(later_days) >= 1 else None
        if t_date is not None:
            buy_date_iso = t_date.isoformat()
        else:
            # 行情日历尚未推进到 T 日时，用跳过周末的下一工作日预估展示（入库后自动替换为真实交易日）
            nd = (d_date if isinstance(d_date, date) else date.fromisoformat(str(d_date))) + timedelta(days=1)
            while nd.weekday() >= 5:
                nd += timedelta(days=1)
            buy_date_iso = nd.isoformat()
        item = {
            "d_date": d_date.isoformat() if isinstance(d_date, date) else str(d_date),
            "buy_date": buy_date_iso,
            "vt_symbol": vt,
            "code": t["code"],
            "name": t["name"],
            "kind": t["kind"],
            "score": t.get("score"),
            "main_line": t.get("main_line"),
            "role": t.get("role"),
            "limit_price": limit_price,
            "d_close": d_close,
            "auction_range": t.get("auction_text"),
            "auction_low": t.get("auction_low"),
            "auction_high": t.get("auction_high"),
            "entry_mode": t.get("entry_mode") or "auction",
            "t_date": t_date.isoformat() if t_date else None,
            "t_open": None,
            "t_open_pct": None,
            "t_high": None,
            "t_high_pct": None,
            "t_low": None,
            "t_low_pct": None,
            "t_close": None,
            "t_close_pct": None,
            "t_touched": None,
            "t_sealed": None,
            "entry_date": None,
            "entry_price": None,
            "exit_date": None,
            "exit_price": None,
            "ret_pct": None,
            "t1_max_pct": None,
            "t1_close_pct": None,
            "status": "pending",
            "status_label": "待买入",
            "reason": "",
        }

        t_bar = sym_bars.get(t_date) if t_date else None
        if t_bar is None or d_close is None:
            item["reason"] = "等待 T 日行情入库" if t_date else "等待下一交易日 T 的行情入库（T 日未到）"
            out.append(item)
            continue

        t_open, t_high, t_low, t_close = t_bar["o"], t_bar["h"], t_bar["l"], t_bar["c"]
        item["t_open"] = t_open
        item["t_open_pct"] = _r2((t_open / d_close - 1) * 100)
        item["t_high"] = t_high
        item["t_high_pct"] = _r2((t_high / d_close - 1) * 100)
        item["t_low"] = t_low
        item["t_low_pct"] = _r2((t_low / d_close - 1) * 100)
        item["t_close"] = t_close
        item["t_close_pct"] = _r2((t_close / d_close - 1) * 100)
        item["t_touched"] = t_high >= limit_price - 1e-6
        item["t_sealed"] = t_close >= limit_price - 1e-6
        reason: str | None = None
        # 统一无未来函数成交判定：只看盘中价格是否到过 B 且跌破过 B（盘中事件，非收盘后汇总）
        if t_high < limit_price - 1e-6:
            reason = f"盘中最高 {t_high:.2f} 元，未触及打板价 {limit_price:.2f} 元（未发生打板触发）"
        elif t_low >= limit_price - 1e-6:
            reason = f"全天一字封死未开板（最低 {t_low:.2f} 元=B），排板无成交机会"

        if reason is not None:
            item.update({"status": "not_filled", "status_label": "未成交", "reason": reason})
            out.append(item)
            continue

        t1_ref_day = later_days[1] if len(later_days) >= 2 else None
        t1_ref_bar = sym_bars.get(t1_ref_day) if t1_ref_day else None
        if t1_ref_bar is not None:
            item["t1_max_pct"] = _r2((t1_ref_bar["h"] / limit_price - 1) * 100)
            item["t1_close_pct"] = _r2((t1_ref_bar["c"] / limit_price - 1) * 100)

        item["entry_date"] = t_date.isoformat()
        item["entry_price"] = limit_price

        if sell == "e3":
            # 直接复用高位接力 E3 唯一卖出实现（与 hpr 回测/实时记账同一函数）
            exit_days: list[ExitDay] = []
            seq_days: list[date] = []
            prev_c = t_close
            for d in later_days[1:]:
                bar = sym_bars.get(d)
                if bar is None:
                    break
                lu_p = limit_up_10pct(prev_c)
                dn_p = limit_down_10pct(prev_c)
                exit_days.append(ExitDay(
                    open=bar["o"], low=bar["l"], close=bar["c"], prev_close=prev_c,
                    limit_up=bar["c"] >= lu_p - 1e-6,
                    limit_down=bar["c"] <= dn_p + 1e-6,
                    open_at_limit_down=bar["o"] <= dn_p + 1e-6,
                ))
                seq_days.append(d)
                prev_c = bar["c"]
                if len(exit_days) >= 15:
                    break
            n_board = int(t.get("d_lbc") or 1)
            e3 = e3_exit(bool(t_close >= limit_price - 1e-6), n_board, exit_days)
            reason_map = {
                "weak_open_auction": "8板以上弱开竞价卖",
                "intraday_break": "6板以上盘中破昨收-8%立跑",
                "limit_down_defer": "跌停顺延后可卖日尾盘卖",
                "next_close_fail": "次日未封涨停尾盘卖",
                "break_day_close": "断板日尾盘卖",
                "break_close": "断板日尾盘卖",
                "max_hold_close": "满15个交易日尾盘卖",
                "limit_down_locked": "满15日遇跌停锁死收盘卖",
            }
            if e3.price is None or e3.unfinished:
                last_close = prev_c
                fl = _r2((last_close / limit_price - 1) * 100)
                item.update({
                    "status": "holding", "status_label": "持仓中(E3)",
                    "reason": f"E3 持有中（连板未断/跌停顺延）：已看 {len(exit_days)} 日，最新收 {last_close:.2f} 元，较 B 浮盈 {fl:+.2f}%",
                })
            else:
                exit_day = seq_days[int(e3.offset) - 1]
                exit_price = float(e3.price)
                item.update({
                    "status": "closed", "status_label": "已平仓",
                    "exit_date": exit_day.isoformat(), "exit_price": exit_price,
                    "ret_pct": _r2((exit_price / limit_price - 1) * 100),
                    "hold_days": int(e3.offset), "exit_reason": e3.reason,
                    "reason": f"E3·{reason_map.get(e3.reason or '', e3.reason or '')}（持有 {e3.offset} 个交易日后卖出）",
                })
            out.append(item)
            continue

        # T+1 开盘卖出；若开盘一字跌停顺延（最多看 3 个交易日）
        exit_price: float | None = None
        exit_day: date | None = None
        deferred = False
        prev_close_for_day = t_close
        exit_candidates = later_days[1:4]
        for d in exit_candidates:
            bar = sym_bars.get(d)
            if bar is None:
                break
            if bar["o"] <= limit_down_10pct(prev_close_for_day) + 1e-6:
                prev_close_for_day = bar["c"]
                deferred = True
                continue
            exit_price = bar["o"]
            exit_day = d
            break

        if exit_price is None or exit_day is None:
            item.update({
                "status": "holding", "status_label": "持仓待结算",
                "reason": "T 日已按 B 成交，等待 T+1 开盘价结算" if not deferred else "次日一字跌停顺延中",
            })
        else:
            item.update({
                "status": "closed", "status_label": "已平仓",
                "exit_date": exit_day.isoformat(), "exit_price": exit_price,
                "ret_pct": _r2((exit_price / limit_price - 1) * 100),
                "reason": "T+1 开盘价卖出" if not deferred else "一字跌停顺延，次日开盘价卖出",
            })
        out.append(item)

    out.sort(key=lambda x: (-date.fromisoformat(x["buy_date"]).toordinal(), 0 if x["kind"] == "主选 1" else 1, x["code"]))
    return out


def _avg_optional(items: list[dict[str, Any]], key: str) -> float | None:
    vals = [float(x[key]) for x in items if x.get(key) is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def summarize_trades(items: list[dict[str, Any]]) -> dict[str, Any]:
    closed = [x for x in items if x["status"] == "closed" and x["ret_pct"] is not None]
    rets = [float(x["ret_pct"]) for x in closed]
    wins = sum(1 for r in rets if r > 0)
    n = len(closed)
    return {
        "total": len(items),
        "closed_count": n,
        "not_filled_count": sum(1 for x in items if x["status"] == "not_filled"),
        "holding_count": sum(1 for x in items if x["status"] == "holding"),
        "pending_count": sum(1 for x in items if x["status"] == "pending"),
        "win_rate": round(wins / n * 100, 1) if n else None,
        "avg_ret": round(sum(rets) / n, 2) if n else None,
        "sum_ret": round(sum(rets), 2) if n else None,
        "max_ret": round(max(rets), 2) if n else None,
        "min_ret": round(min(rets), 2) if n else None,
        "avg_t1_max_pct": _avg_optional(closed, "t1_max_pct"),
    }


def sync_ledger_from_reports() -> int:
    """把所有已成功报告的第 4 节推荐快照全量镜像到 ai_shortline_trades（每日分析必留痕）。"""
    schema.ensure_schema_once(get_engine())
    rt = schema.ai_shortline_reports
    tt = schema.ai_shortline_trades
    bt = schema.stock_daily_bars

    with session_scope() as session:
        reports = session.execute(
            select(rt.c.trade_date, rt.c.picks, rt.c.main_line, rt.c.report_md).where(rt.c.status == "succeeded").order_by(rt.c.trade_date)
        ).all()

    rows: list[dict[str, Any]] = []
    keys: list[tuple[str, date]] = []
    for rep in reports:
        for pick in rep.picks or []:
            if not pick.get("code") or pick.get("limit_price") is None:
                continue
            vt = str(pick.get("vt_symbol") or "")
            if not vt:
                continue
            lo, hi = parse_auction_bounds(str(pick.get("auction_range") or ""))
            rows.append({
                "d_date": rep.trade_date,
                "vt_symbol": vt,
                "kind": str(pick.get("kind") or "主选 1")[:16],
                "code": str(pick["code"])[:8],
                "name": str(pick.get("name") or "")[:40],
                "score": int(pick["score"]) if pick.get("score") is not None else None,
                "main_line": (rep.main_line or parser.parse_main_line(rep.report_md or "") or None),
                "role": str(pick.get("role") or "")[:200],
                "limit_price": float(pick["limit_price"]),
                "auction_low": lo,
                "auction_high": hi,
                "auction_text": str(pick.get("auction_range") or "")[:200],
                "entry_mode": str(pick.get("entry_mode") or "auction")[:16],
            })
            keys.append((vt, rep.trade_date))

    close_map: dict[tuple[str, date], float] = {}
    if keys:
        with session_scope() as session:
            bars = session.execute(
                select(bt.c.vt_symbol, bt.c.trade_date, bt.c.close_price).where(tuple_(bt.c.vt_symbol, bt.c.trade_date).in_(keys))
            ).all()
            for b in bars:
                close_map[(b.vt_symbol, b.trade_date)] = float(b.close_price)
    for r in rows:
        r["d_close"] = close_map.get((r["vt_symbol"], r["d_date"]))

    with session_scope() as session:
        # 派生快照整体按现存成功报告重建，避免强制重算改票后残留旧行
        session.execute(delete(tt))
        if rows:
            session.execute(pg_insert(tt).values(rows))
    return len(rows)


def get_ledger(limit_days: int = 120, rule: str = "strict", sell: str = "e3") -> dict[str, Any]:
    buy_note = BUY_NOTE_STRICT
    sell_note = SELL_NOTE_OPEN if sell == "open" else SELL_NOTE_E3
    note = buy_note + "\n" + sell_note
    sync_ledger_from_reports()
    tt = schema.ai_shortline_trades
    bt = schema.stock_daily_bars

    with session_scope() as session:
        rows = session.execute(select(tt).order_by(desc(tt.c.d_date)).limit(max(20, limit_days * 5))).all()

    trade_dicts = [
        {
            "d_date": r.d_date, "vt_symbol": r.vt_symbol, "code": r.code, "name": r.name,
            "kind": r.kind, "score": r.score, "main_line": r.main_line, "role": r.role, "limit_price": r.limit_price,
            "auction_low": r.auction_low, "auction_high": r.auction_high, "auction_text": r.auction_text,
            "d_close": r.d_close,
            "entry_mode": getattr(r, "entry_mode", None) or "auction",
        }
        for r in rows
    ]
    if not trade_dicts:
        return {
            "rule_note": note,
            "rule": rule,
            "sell": sell,
            "summary": summarize_trades([]),
            "main_summary": summarize_trades([]),
            "items": [],
        }

    min_d = min(r["d_date"] for r in trade_dicts)
    symbols = sorted({r["vt_symbol"] for r in trade_dicts})
    bars_by_symbol: dict[str, dict[date, dict[str, float]]] = {s: {} for s in symbols}
    with session_scope() as session:
        bars = session.execute(
            select(bt.c.vt_symbol, bt.c.trade_date, bt.c.open_price, bt.c.high_price, bt.c.low_price, bt.c.close_price, bt.c.turnover_rate)
            .where(bt.c.trade_date >= min_d)
            .where(bt.c.vt_symbol.in_(symbols))
        ).all()
        for b in bars:
            bars_by_symbol.setdefault(b.vt_symbol, {})[b.trade_date] = {
                "o": float(b.open_price), "h": float(b.high_price),
                "l": float(b.low_price), "c": float(b.close_price),
                "to": float(b.turnover_rate) if b.turnover_rate is not None else None,
            }
        cal_rows = session.execute(
            select(bt.c.trade_date).where(bt.c.trade_date >= min_d - timedelta(days=25)).distinct().order_by(bt.c.trade_date)
        ).all()
    calendar_dates = [r[0] for r in cal_rows]

    pool_info: dict[tuple[str, date], dict[str, Any]] = {}
    pool_lbc_map: dict[tuple[str, date], int] = {}
    pt = schema.limit_up_pool_snapshots
    with session_scope() as session:
        prows = session.execute(
            select(pt.c.vt_symbol, pt.c.trade_date, pt.c.pool_type, pt.c.break_count, pt.c.last_limit_time, pt.c.first_limit_time, pt.c.limit_up_count)
            .where(pt.c.trade_date >= min_d)
            .where(pt.c.pool_type.in_(["zt", "zbgc"]))
            .where(pt.c.vt_symbol.in_(symbols))
        ).all()
    for r in prows:
        key = (r.vt_symbol, r.trade_date)
        # zt 池（收盘封住）优先于 zbgc
        if r.pool_type == "zt" and r.limit_up_count is not None:
            pool_lbc_map[key] = int(r.limit_up_count)
        if key not in pool_info or r.pool_type == "zt":
            pool_info[key] = {
                "pool_type": r.pool_type, "break_count": r.break_count,
                "last_limit_time": r.last_limit_time, "first_limit_time": r.first_limit_time,
            }

    lbc_map = dict(pool_lbc_map)
    for r_d in trade_dicts:
        r_d["d_lbc"] = lbc_map.get((r_d["vt_symbol"], r_d["d_date"]))
    items = evaluate_trades(trade_dicts, bars_by_symbol, calendar_dates, pool_info=pool_info, rule=rule, sell=sell)
    # 严格结构标签：连板(lbc>=2) / 反包(lbc=1,昨日未板,10日内有板) / 纯首板（机器复算，不用模型自贴标签）
    max_d_date = max(date.fromisoformat(x["d_date"]) for x in items)
    lut = schema.stock_limit_up_daily
    with session_scope() as session:
        lu_rows = session.execute(
            select(lut.c.vt_symbol, lut.c.trade_date, lut.c.is_limit_up, lut.c.limit_up_count)
            .where(lut.c.trade_date >= min_d - timedelta(days=25), lut.c.trade_date <= max_d_date)
            .where(lut.c.vt_symbol.in_(symbols))
        ).all()
    lu_map: dict[str, dict[date, tuple[bool, int]]] = {}
    for r in lu_rows:
        lu_map.setdefault(r.vt_symbol, {})[r.trade_date] = (bool(r.is_limit_up), int(r.limit_up_count or 0))
    for x in items:
        dd = date.fromisoformat(x["d_date"])
        sym_lu = lu_map.get(x["vt_symbol"], {})
        lbc = sym_lu.get(dd, (False, 0))[1]
        priors = [cd for cd in calendar_dates if cd < dd]
        prev_lu = sym_lu.get(priors[-1], (False, 0))[0] if priors else False
        prior10 = priors[-10:]
        had_lu_10 = any(sym_lu.get(cd, (False, 0))[0] for cd in prior10)
        bt, bl = classify_board_type(lbc, prev_lu, had_lu_10)
        x["board_type"] = bt
        x["board_label"] = bl
        x["d_lbc"] = lbc
    structure_summary = {
        "lianban": summarize_trades([x for x in items if x["board_type"] == "lianban"]),
        "fanbao": summarize_trades([x for x in items if x["board_type"] == "fanbao"]),
        "first": summarize_trades([x for x in items if x["board_type"] == "first"]),
    }
    main_items = [x for x in items if not x["kind"].startswith("替代")]
    return {
        "rule_note": note,
        "rule": rule,
        "sell": sell,
        "summary": summarize_trades(items),
        "main_summary": summarize_trades(main_items),
        "structure_summary": structure_summary,
        "items": items,
    }
