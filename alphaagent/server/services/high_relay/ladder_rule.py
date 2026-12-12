"""三高位低一板换手（S3）的共用形态与竞价判定。

T-1 产品宇宙恰好三只三板及以上，选一板换手最低者；同值或缺值不选。
T 日 9:25 今开 [3,4.5) 且高于有开盘二板票的平均今开。这里只负责候选，
真实买入仍由 execution 先定前二并等待严格突破+9%,未触发名额不递补。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

TRIPLE_POINT = "S3"
TRIPLE_OPEN_LO = 3.0
TRIPLE_OPEN_HI = 4.5


def triple_open_ok(open_pct: float, two_open_mean: float | None) -> bool:
    """S3 今开窗和二板平均对照；没有二板有效开盘时不命中。"""
    if two_open_mean is None or not np.isfinite(float(two_open_mean)):
        return False
    value = float(open_pct)
    return TRIPLE_OPEN_LO <= value < TRIPLE_OPEN_HI and value > float(two_open_mean)


def high3_low_turnover(bars: pd.DataFrame) -> dict[pd.Timestamp, dict[str, object]]:
    """返回每个 T-1 的三高位低一板换手领先者及当天全部二板代码。

    bars 必须先过 derive_daily，保持同票连续、日期升序。首板换手直接取当前
    连波段往前 N-1 行，与 static_fields 一致 round2。只要求最低值唯一，
    另外两只彼此同值不影响选择；任一缺值则不选。
    """
    required = {"vt_symbol", "trade_date", "sid", "streak", "turnover_rate"}
    missing = required - set(bars.columns)
    if missing:
        raise ValueError(f"high3_low_turnover missing columns: {sorted(missing)}")
    streak = bars["streak"].to_numpy()
    sid = bars["sid"].to_numpy()
    turns = bars["turnover_rate"].to_numpy()
    b1_turn = np.full(len(bars), np.nan)
    idx = np.flatnonzero(streak >= 3)
    first = idx - streak[idx].astype(int) + 1
    valid = first >= 0
    idx, first = idx[valid], first[valid]
    same = sid[first] == sid[idx]
    idx, first = idx[same], first[same]
    b1_turn[idx] = np.round(turns[first].astype(float), 2)

    work = bars[["vt_symbol", "trade_date", "streak"]].copy()
    work["b1_turn"] = b1_turn
    high = work[work["streak"] >= 3]
    two_by_day = {pd.Timestamp(day): tuple(str(v) for v in group["vt_symbol"])
                  for day, group in work[work["streak"] == 2].groupby("trade_date", sort=False)}
    out: dict[pd.Timestamp, dict[str, object]] = {}
    for day, group in high.groupby("trade_date", sort=False):
        if len(group) != 3 or group["b1_turn"].count() != 3:
            continue
        lowest = float(group["b1_turn"].min())
        chosen = group[group["b1_turn"].eq(lowest)]
        if len(chosen) != 1:
            continue
        row = chosen.iloc[0]
        out[pd.Timestamp(day)] = {
            "vt_symbol": str(row["vt_symbol"]), "b1_turn": lowest,
            "two_vt_symbols": two_by_day.get(pd.Timestamp(day), ()),
        }
    return out


def _open_values(prev_close: object, open_price: object) -> float | None:
    try:
        prev = float(prev_close)
        open_value = float(open_price)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(prev) or not np.isfinite(open_value) or prev <= 0:
        return None
    return round((open_value / prev - 1) * 100, 2)


def _open_pct(row: object) -> float | None:
    """单票 9:25 开盘涨幅，与产品事件和研究快照一样 round2。"""
    return _open_values(getattr(row, "prev_close", None), getattr(row, "open_price", None))


def pool_two_open_mean(pool: list[dict[str, object]],
                       items: dict[str, dict[str, object]]) -> float | None:
    """盘中/EOD 共用：T-1 全部二板票的 T 日有效开盘均值。"""
    values: list[float] = []
    for entry in pool:
        if int(entry.get("n_board") or 0) != 2:
            continue
        item = items.get(str(entry["vt_symbol"])) or {}
        prev = entry.get("prev_close")
        open_price = item.get("open_price")
        value = _open_values(prev, open_price)
        if value is not None:
            values.append(value)
    return float(np.mean(values)) if values else None


def triple_candidates(bars: pd.DataFrame,
                      start: pd.Timestamp | None = None) -> dict[tuple[str, pd.Timestamp], dict[str, object]]:
    """连接 T 日真实开盘，返回全部通过 S3 竞价条件的 (代码,买入日)。

    只连接全市场下一交易日，保证候选当时确实在 T-1 梯队；长期停牌后仅凭
    同票上一根 K 线形成的复牌事件不会被错接到旧梯队。未突破+9%也保留为候选，
    供9:25日篮占位,是否成交由 open9_entry 决定。
    """
    leaders = high3_low_turnover(bars)
    days = sorted(pd.Timestamp(d) for d in bars["trade_date"].unique())
    next_day = {day: days[i + 1] for i, day in enumerate(days[:-1])}
    day_positions = bars.groupby("trade_date", sort=False).indices
    out: dict[tuple[str, pd.Timestamp], dict[str, object]] = {}
    for signal_day, leader in leaders.items():
        tday = next_day.get(signal_day)
        if tday is None or (start is not None and tday < pd.Timestamp(start)):
            continue
        today = bars.iloc[day_positions[tday]]
        by_code = {str(r.vt_symbol): r for r in today.itertuples()}
        code = str(leader["vt_symbol"])
        item = by_code.get(code)
        if item is None:
            continue
        open_pct = _open_pct(item)
        two_opens = [_open_pct(by_code[v]) for v in leader["two_vt_symbols"] if v in by_code]
        valid_two = [v for v in two_opens if v is not None]
        two_mean = float(np.mean(valid_two)) if valid_two else None
        if open_pct is not None and triple_open_ok(open_pct, two_mean):
            out[(code, tday)] = {"b1_turn": leader["b1_turn"], "two_open_mean": two_mean}
    return out
