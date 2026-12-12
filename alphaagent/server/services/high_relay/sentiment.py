"""高位接力「情绪」:某交易日早盘竞价的高位梯队快照(交割单/口诀历史票点日期下钻)。

情绪只是一个名字,实际含义 = 该日二接三、三接四及以上票(昨日收盘 ≥2 连板)今天的
竞价情况:今开%、开盘档,以及全天结果(触板/封板/收盘),用来还原当天高位接力的冷暖。

口径与池/回测同源,不另立定义:
- 梯队 = 主板非ST票中,信号日(T-1)收盘恰好连板 ≥2 的一致命中(收盘=昨收×1.10 四舍五入到分);
  连板数由 pool.derive_daily 计算,窗口起点 = 信号日前 300 自然日(与 compute_pool 同窗,
  上市不足 5 根日线的新股同样不计)——交割单里成交的票一定在当日梯队里,板位一致。
- 竞价 = 今开 ÷ 昨收 - 1(日线口径,与交割单「竞价」列同一个数字;历史没有竞价逐笔,
  不读 stock_auction_snapshots——该表只有上线后的近期数据)。
- 开盘档与 hpr「今天开」同一把尺:顶格 ≥9.5 / 高开 ≥3 / 平开 ≥0 / 低开 ≥-5 / 深低开 <-5。
- 结果:封板=收盘涨停(晋级到 N+1 板);炸板=盘中触及涨停价但收盘未封;断板=全天未触板;
  停牌/无当日日线单列,不进竞价统计。
- 收益(E3):梯队里今开<9.5%、盘中严格突破+9%的票,按首个可报价买入(开盘已高于触发价
  则按开盘价),走产品卖出纪律 exit_rules.e3_exit;未突破+9%=打不进、今开≥9.5%=顶格回避,
  均不算;数据尾部未走完=持有中。封板/炸板/断板仍按涨停价判定,与+9%入场分开。
- 月度情绪条(month_sentiment):当月每个交易日的梯队摘要(不含逐票),交割单月份联动,
  看哪些天有成交、当天情绪如何;整月一次算,与单日接口逐项同口径。
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
import statistics
import time
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sqlalchemy import select

from alphaagent.server.db import schema
from alphaagent.server.db.session import get_engine
from alphaagent.server.services.high_relay import contracts, pool as pool_mod
from alphaagent.server.services.high_relay.exit_rules import ExitDay, e3_exit
from alphaagent.server.services.first_relay.execution import open9_entry

_LOOKBACK_CAL_DAYS = pool_mod._LOOKBACK_CAL_DAYS  # 300:与 compute_pool 同窗,连板资格(pos>=5)口径一致
_SHORT_CAL_DAYS = 20   # 候选粗筛窗口:保证信号日前有上一根日线(跨小长假也够)
_FORWARD_CAL_DAYS = 45  # 买入日往后:15 个交易日兜底 + 春节/国庆长假余量(E3 要走到退出)
_HIGH_OPEN = 3.0
_DEEP_OPEN = -5.0

OPEN_BUCKETS: tuple[tuple[str, str], ...] = (
    ("cap", "顶格"), ("high", "高开"), ("flat", "平开"), ("low", "低开"), ("deep", "深低开"),
)
CALIBER = ("情绪=当日二接三、三接四及以上(昨日收盘≥2连板)主板非ST票的竞价与全天结果;"
           "竞价=今开÷昨收-1(日线口径,与交割单竞价列一致);"
           "封板=收盘涨停(晋级),炸板=盘中触涨停价未封,断板=全天未触板;"
           "档位:顶格≥9.5/高开≥3/平开≥0/低开≥-5/深低开<-5;"
           "收益(E3)=今开<9.5%且严格突破+9%的票按首个可报价买入(跳空按开盘价)、按产品卖出纪律退出;"
           "未突破+9%/顶格不计,未完结=持有中,均收益只计已完结;封板/炸板/断板仍按涨停价判定")


def open_bucket(pct: float) -> str:
    """竞价档键(cap/high/flat/low/deep),阈值与 hpr 今天开口径一致。"""
    if pct >= contracts.TODAY_CAP:
        return "cap"
    if pct >= _HIGH_OPEN:
        return "high"
    if pct >= 0:
        return "flat"
    if pct >= _DEEP_OPEN:
        return "low"
    return "deep"


def candidate_symbols(short_bars: pd.DataFrame, prev: pd.Timestamp) -> list[str]:
    """粗筛:信号日收盘精确命中涨停价的票(连板数留给窗口重算,这里只认「昨日涨停」)。"""
    bars = short_bars.sort_values(["vt_symbol", "trade_date"], ignore_index=True)
    bars["prev_close"] = bars.groupby("vt_symbol", sort=False)["close_price"].shift(1)
    sig = bars[bars["trade_date"] == prev]
    limit = np.round(sig["prev_close"] * 1.10 + 1e-9, 2)
    hit = (sig["close_price"] - limit).abs() <= 1e-6
    return sorted(sig.loc[hit & sig["prev_close"].gt(0), "vt_symbol"].tolist())


_NO_E3: dict[str, object] = {"e3_ret_pct": None, "e3_exit_date": None,
                             "e3_exit_reason": None, "e3_unfinished": False}
_EMPTY = pd.DataFrame()


def _e3_trade(after: pd.DataFrame, sealed: bool, n_board: int, buy: float) -> dict[str, object]:
    """假设买入日按涨停价打进去,走产品卖出纪律(exit_rules.e3_exit,与回测/实时记账同一实现)。

    after = 该票买入日之后的日线(derive_daily 过,按日期升序),最多看 MAX_HOLD_DAYS 根;
    数据尾部不足 = 持有中(e3_unfinished=True)。买价 = 严格突破+9%的首个可报价,与回测事件口径一致。
    """
    days = [
        ExitDay(open=float(r.open_price), low=float(r.low_price), close=float(r.close_price),
                prev_close=float(r.prev_close), limit_up=bool(r.is_lim),
                limit_down=bool(r.is_dnlim), open_at_limit_down=bool(r.open_dnlim))
        for r in after.head(contracts.MAX_HOLD_DAYS).itertuples()
    ]
    result = e3_exit(sealed, n_board, days)
    if result.unfinished:
        return {**_NO_E3, "e3_unfinished": True}
    return {
        "e3_ret_pct": round((float(result.price) / buy - 1) * 100, 2),
        "e3_exit_date": pd.Timestamp(after["trade_date"].iloc[int(result.offset) - 1]).date().isoformat(),
        "e3_exit_reason": result.reason,
        "e3_unfinished": False,
    }


def build_ladder(window_bars: pd.DataFrame, prev: pd.Timestamp, ts: pd.Timestamp,
                 names: dict[str, str] | None = None
                 ) -> tuple[list[dict[str, object]], dict[str, object]]:
    """由候选票的日线窗口(信号日前300自然日~当日,可含当日之后的日线)算梯队逐票行。

    window_bars 须含 vt_symbol/trade_date/open/high/low/close/volume/turnover_rate
    列(derive_daily 输入契约);连板数/涨停价/触板全部走 pool.derive_daily。
    当日无日线(停牌或未入库)的票保留行,suspended=True、竞价为空。
    当日之后的日线用来算收益(E3):今开<9.5%且严格突破+9%的票按实际触发价买入、按卖出纪律退出。
    返回 (梯队行, {"mkt_lim_prev": 信号日涨停家数})——后者与池的 mkt_lim_tm1 同一资格口径
    (新股不足 5 根日线不计),粗筛多算的在这里被剔回。
    """
    dw = pool_mod.derive_daily(window_bars)
    forward = {str(code): frame for code, frame in
               dw[dw["trade_date"] > ts].groupby("vt_symbol", sort=False)}
    prev_rows = dw[dw["trade_date"] == prev]
    stats = {"mkt_lim_prev": int(prev_rows["is_lim"].sum())}
    ladder = prev_rows[prev_rows["streak"] >= 2]
    today = dw[dw["trade_date"] == ts].set_index("vt_symbol")
    entries: list[dict[str, object]] = []
    for row in ladder.itertuples():
        code = str(row.vt_symbol)
        entry: dict[str, object] = {
            "vt_symbol": code,
            "name": (names or {}).get(code, ""),
            "n_board": int(row.streak),
        }
        if code not in today.index:
            entry.update({"suspended": True, "auction_pct": None, "open_bucket": None,
                          "prev_close": round(float(row.close_price), 2), "limit_price": None,
                          "open_price": None, "high_pct": None, "low_pct": None,
                          "close_pct": None, "cap_open": None, "touched": None,
                          "sealed": None, "one_word": None, "streak_today": 0,
                          "turnover_rate": None, **_NO_E3})
            entries.append(entry)
            continue
        bar = today.loc[code]
        prev_close = float(bar["prev_close"])
        # 与回测 buy_open、实时扫描一致:竞价先保留两位,再判 9.5% 顶格硬上限
        pct = round((float(bar["open_price"]) / prev_close - 1) * 100, 2)
        sealed = bool(bar["is_lim"])
        one_word = bool(bar["one_word"])
        touched = sealed or bool(bar["touch"])
        turn = bar["turnover_rate"]
        limit_price = round(float(bar["limit_price"]), 2)
        entry_value = open9_entry(float(bar["open_price"]), float(bar["high_price"]), prev_close)
        buy = round(float(entry_value), 2) if entry_value is not None else None
        # 收益(E3):今开<9.5%且严格突破+9%才可买;涨停价只用于封板/连板结果判定
        e3 = (_e3_trade(forward.get(code, _EMPTY), sealed, int(row.streak), buy)
              if pct < contracts.TODAY_CAP and buy is not None and not one_word else dict(_NO_E3))
        entry.update({
            "suspended": False,
            "prev_close": round(prev_close, 2),
            "limit_price": limit_price,
            "open_price": round(float(bar["open_price"]), 2),
            "auction_pct": pct,
            "open_bucket": open_bucket(pct),
            "cap_open": bool(float(bar["open_price"]) >= float(bar["limit_price"]) - 1e-6),
            "high_pct": round((float(bar["high_price"]) / prev_close - 1) * 100, 2),
            "low_pct": round((float(bar["low_price"]) / prev_close - 1) * 100, 2),
            "close_pct": round((float(bar["close_price"]) / prev_close - 1) * 100, 2),
            "touched": touched,
            "sealed": sealed,
            "one_word": one_word,
            "streak_today": int(bar["streak"]) if sealed else 0,
            "turnover_rate": round(float(turn), 2) if turn == turn else None,
            **e3,
        })
        entries.append(entry)
    # 高板位在前,同板位按竞价从强到弱——先看最高位怎么开
    entries.sort(key=lambda e: (-int(e["n_board"]),
                                -(e["auction_pct"] if e["auction_pct"] is not None else -100.0)))
    return entries, stats


def summarize(entries: list[dict[str, object]]) -> dict[str, object]:
    """梯队汇总:板位家数/竞价均值中位/开盘档分布/封板炸板断板/最高板。只统计有当日日线的票。"""
    live = [e for e in entries if e["auction_pct"] is not None]
    pcts = [float(e["auction_pct"]) for e in live]
    closes = [float(e["close_pct"]) for e in live]
    buckets = Counter(str(e["open_bucket"]) for e in live)
    done = [float(e["e3_ret_pct"]) for e in entries if e.get("e3_ret_pct") is not None]
    return {
        "e3_n": len(done),
        "e3_avg_pct": round(statistics.fmean(done), 2) if done else None,
        "e3_win": sum(1 for v in done if v > 0),
        "e3_unfinished": sum(1 for e in entries if e.get("e3_unfinished")),
        "n": len(entries),
        "n2": sum(1 for e in entries if int(e["n_board"]) == 2),
        "n3": sum(1 for e in entries if int(e["n_board"]) == 3),
        "n4p": sum(1 for e in entries if int(e["n_board"]) >= 4),
        "suspended": len(entries) - len(live),
        "avg_auction_pct": round(statistics.fmean(pcts), 2) if pcts else None,
        "median_auction_pct": round(statistics.median(pcts), 2) if pcts else None,
        "avg_close_pct": round(statistics.fmean(closes), 2) if closes else None,
        "open_buckets": {key: buckets.get(key, 0) for key, _ in OPEN_BUCKETS},
        "sealed": sum(1 for e in live if e["sealed"]),
        "broken": sum(1 for e in live if e["touched"] and not e["sealed"]),
        "failed": sum(1 for e in live if not e["touched"]),
        "max_board": max((int(e["streak_today"]) for e in entries), default=0),
        "prev_top_board": max((int(e["n_board"]) for e in entries), default=0),
    }


# ── 取数(独立函数便于测试替换) ──

def _bar_columns() -> list:
    b = schema.stock_daily_bars.c
    return [b.vt_symbol, b.trade_date, b.open_price, b.high_price, b.low_price,
            b.close_price, b.volume, b.turnover_rate]


def _load_short_bars(engine, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """候选粗筛用:[start, end] 全市场日线(只用 vt_symbol/trade_date/close)。"""
    b = schema.stock_daily_bars.c
    return pd.read_sql(
        select(b.vt_symbol, b.trade_date, b.close_price)
        .where(b.trade_date >= start, b.trade_date <= end),
        engine, parse_dates=["trade_date"],
    )


def _load_window_bars(engine, symbols: list[str], start: pd.Timestamp,
                      end: pd.Timestamp) -> pd.DataFrame:
    """候选票的日线窗口(信号日前 300 自然日~当日),连板数/竞价/全天结果都从这里算。"""
    b = schema.stock_daily_bars.c
    return pd.read_sql(
        select(*_bar_columns())
        .where(b.trade_date >= start, b.trade_date <= end, b.vt_symbol.in_(symbols)),
        engine, parse_dates=["trade_date"],
    )


def _compute_day(trade_date: date) -> dict[str, object]:
    """某交易日的情绪快照(不带缓存);非交易日/日线未入库 → unavailable。"""
    ts = pd.Timestamp(trade_date)
    engine = get_engine()
    short = _load_short_bars(engine, ts - pd.Timedelta(days=_SHORT_CAL_DAYS), ts)
    if short.empty or ts not in set(short["trade_date"]):
        return {"status": "unavailable", "trade_date": trade_date.isoformat(),
                "reason": "该日不是交易日,或当日日线尚未入库"}
    universe = pool_mod.load_universe(engine)
    short = short[short["vt_symbol"].isin(set(universe["vt_symbol"]))]
    dates = sorted(short["trade_date"].unique())
    earlier = [d for d in dates if d < ts]
    if not earlier:
        return {"status": "unavailable", "trade_date": trade_date.isoformat(),
                "reason": "该日之前没有可用日线,算不出昨日梯队"}
    prev = max(earlier)
    candidates = candidate_symbols(short, prev)
    names = dict(zip(universe["vt_symbol"], universe["name"], strict=True))
    stats: dict[str, object] = {"mkt_lim_prev": 0}
    if candidates:
        window = _load_window_bars(engine, candidates,
                                   prev - pd.Timedelta(days=_LOOKBACK_CAL_DAYS),
                                   ts + pd.Timedelta(days=_FORWARD_CAL_DAYS))
        entries, stats = build_ladder(window, prev, ts, names)
    else:
        entries = []
    summary = summarize(entries)
    summary["mkt_lim_prev"] = stats["mkt_lim_prev"]   # 昨日主板非ST涨停家数(市场情绪背景)
    return {
        "status": "ok",
        "trade_date": trade_date.isoformat(),
        "prev_date": prev.date().isoformat(),
        "caliber": CALIBER,
        "summary": summary,
        "entries": entries,
    }


def day_sentiment(trade_date: date) -> dict[str, object]:
    """某交易日的情绪快照(进程内缓存:月度摘要算过的话直接命中);非交易日/日线未入库 → unavailable。"""
    key = trade_date.isoformat()
    cached = _cache_get(_DAY_CACHE, key)
    if cached is not None:
        return cached
    payload = _compute_day(trade_date)
    if payload.get("status") == "ok":
        _cache_put(_DAY_CACHE, key, payload, _DAY_CACHE_MAX)
    return dict(payload)


# ── 进程内缓存:单日梯队 + 月度摘要 ──
# 线上机器比开发机慢约 3 倍(单日 1.5s、整月 6s),而历史日线的梯队结果基本不变:
# 当月数据会随新交易日入库变化 → 10 分钟刷新;往月 → 6 小时(给日线回补留余地)。
# 月度摘要算的时候逐日梯队已经算过一遍,顺手存进单日缓存——情绪条加载完,
# 当月每个交易日的弹窗(逐日翻看)都秒开。

SHANGHAI = ZoneInfo("Asia/Shanghai")
_DAY_CACHE: dict[str, tuple[float, dict[str, object]]] = {}
_MONTH_CACHE: dict[str, tuple[float, dict[str, object]]] = {}
_TTL_CURRENT_MONTH = 600.0
_TTL_PAST_MONTH = 6 * 3600.0
_DAY_CACHE_MAX = 400
_MONTH_CACHE_MAX = 48


def _ttl(month: str) -> float:
    """缓存时长(秒):当月 10 分钟,往月 6 小时。"""
    return _TTL_CURRENT_MONTH if month == datetime.now(SHANGHAI).strftime("%Y-%m") else _TTL_PAST_MONTH


def _cache_get(store: dict[str, tuple[float, dict[str, object]]], key: str) -> dict[str, object] | None:
    hit = store.get(key)
    if hit is not None and time.monotonic() - hit[0] < _ttl(key[:7]):
        return dict(hit[1])
    return None


def _cache_put(store: dict[str, tuple[float, dict[str, object]]], key: str,
               payload: dict[str, object], cap: int) -> None:
    if len(store) >= cap and key not in store:
        store.pop(next(iter(store)))          # 插入序即近似 LRU(翻日是顺序访问)
    store[key] = (time.monotonic(), payload)


def _tag_limit_closes(short: pd.DataFrame) -> pd.DataFrame:
    """短窗全市场日线按票排好序,标出「收盘精确命中涨停价」(粗筛,连板数留给窗口重算)。"""
    bars = short.sort_values(["vt_symbol", "trade_date"], ignore_index=True)
    bars["prev_close"] = bars.groupby("vt_symbol", sort=False)["close_price"].shift(1)
    bars["is_lim"] = (bars["close_price"] - np.round(bars["prev_close"] * 1.10 + 1e-9, 2)).abs() <= 1e-6
    return bars


def _compute_month(month: str) -> dict[str, object]:
    start = pd.Timestamp(f"{month}-01")
    end = start + pd.offsets.MonthEnd(0)
    engine = get_engine()
    short = _load_short_bars(engine, start - pd.Timedelta(days=_SHORT_CAL_DAYS), end)
    if short.empty:
        return {"status": "unavailable", "month": month, "reason": "该月日线尚未入库"}
    universe = pool_mod.load_universe(engine)
    short = short[short["vt_symbol"].isin(set(universe["vt_symbol"]))]
    short = _tag_limit_closes(short)
    all_dates = sorted(short["trade_date"].unique())
    per_day: list[tuple[pd.Timestamp, pd.Timestamp, list[str]]] = []
    for day in (d for d in all_dates if start <= d <= end):
        earlier = [x for x in all_dates if x < day]
        if not earlier:
            continue
        prev = max(earlier)
        lim = short[(short["trade_date"] == prev) & short["is_lim"]]
        per_day.append((day, prev, sorted(lim["vt_symbol"].tolist())))
    if not per_day:
        return {"status": "unavailable", "month": month, "reason": "该月没有可用交易日日线"}
    names = dict(zip(universe["vt_symbol"], universe["name"], strict=True))
    union = sorted(set().union(*(c for _, _, c in per_day)))
    window = (_load_window_bars(engine, union,
                                per_day[0][1] - pd.Timedelta(days=_LOOKBACK_CAL_DAYS),
                                end + pd.Timedelta(days=_FORWARD_CAL_DAYS))
              if union else pd.DataFrame())
    days: list[dict[str, object]] = []
    for day, prev, candidates in per_day:
        if candidates:
            # 每天都切出与单日接口完全相同的窗口(信号日前300自然日~当日往后45天),结果逐项一致
            sub = window[(window["trade_date"] >= prev - pd.Timedelta(days=_LOOKBACK_CAL_DAYS))
                         & (window["trade_date"] <= day + pd.Timedelta(days=_FORWARD_CAL_DAYS))
                         & (window["vt_symbol"].isin(candidates))]
            entries, stats = build_ladder(sub, prev, day, names)
        else:
            entries, stats = [], {"mkt_lim_prev": 0}
        summary = summarize(entries)
        summary["mkt_lim_prev"] = stats["mkt_lim_prev"]
        trade_date = day.date().isoformat()
        prev_date = prev.date().isoformat()
        days.append({"trade_date": trade_date, "prev_date": prev_date, "summary": summary})
        # 逐票梯队与单日接口逐项同口径(同一个 build_ladder、同样的窗口),顺手留给逐日翻看
        _cache_put(_DAY_CACHE, trade_date,
                   {"status": "ok", "trade_date": trade_date, "prev_date": prev_date,
                    "caliber": CALIBER, "summary": summary, "entries": entries},
                   _DAY_CACHE_MAX)
    return {"status": "ok", "month": month, "caliber": CALIBER, "days": days}


def month_sentiment(month: str) -> dict[str, object]:
    """月度情绪条(进程内缓存):{"days": [{trade_date, prev_date, summary}], ...};
    无日线 → unavailable。"""
    cached = _cache_get(_MONTH_CACHE, month)
    if cached is not None:
        return cached
    payload = _compute_month(month)
    _cache_put(_MONTH_CACHE, month, payload, _MONTH_CACHE_MAX)
    return dict(payload)
