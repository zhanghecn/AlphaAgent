"""三接四两票相对一板换手规则(S1)的共用形态判定。

口径:T-1 全市场恰好两只三板,选一板换手更高者;T 日 9:25 今开 0~4%。
本模块只负责选票;所有口诀统一由 execution 按同日真实触板先后成交。
"""
from __future__ import annotations

import pandas as pd

PAIR_POINT = "S1"
PAIR_OPEN_LO = 0.0
PAIR_OPEN_HI = 4.0


def pair_open_ok(open_pct: float) -> bool:
    """S1 今开窗,半开 [0,4)。"""
    return PAIR_OPEN_LO <= float(open_pct) < PAIR_OPEN_HI


def pair_action_hint(auction_pct: float | None = None) -> str:
    """S1 盘前/竞价后的人话提示；未出竞价时明确等待，不假装已复核。"""
    if auction_pct is None:
        return "9:25复核今开0~4;触板非一字买（当前竞价未出）"
    value = float(auction_pct)
    if pair_open_ok(value):
        return f"今开{value:+.2f}%，在0~4竞价窗，等触板非一字买"
    return f"今开{value:+.2f}%，不在0~4，不碰"


def board3_pair_leaders(bars: pd.DataFrame) -> dict[pd.Timestamp, dict[str, object]]:
    """返回每个 T-1 的两三板换手领先者。

    只取 streak==3 的当日记录;一板换手=当前行往前两行,与 static_fields 一致 round2。
    恰好两只且一板换手不同才有领先者;三只以上、缺换手、同换手都不给 S1。
    """
    required = {"vt_symbol", "trade_date", "sid", "streak", "turnover_rate"}
    missing = required - set(bars.columns)
    if missing:
        raise ValueError(f"board3_pair_leaders missing columns: {sorted(missing)}")
    work = bars[["vt_symbol", "trade_date", "sid", "streak", "turnover_rate"]].copy()
    work["_b1_turn"] = work.groupby("sid", sort=False)["turnover_rate"].shift(2)
    work = work[work["streak"] == 3].copy()
    work["b1_turn"] = work["_b1_turn"].round(2)
    out: dict[pd.Timestamp, dict[str, object]] = {}
    for day, group in work.groupby("trade_date", sort=False):
        if len(group) != 2:
            continue
        group = group.dropna(subset=["b1_turn"])
        if len(group) != 2 or group["b1_turn"].nunique() != 2:
            continue
        group = group.sort_values(["b1_turn", "vt_symbol"], ascending=[False, True])
        leader, other = group.iloc[0], group.iloc[1]
        out[pd.Timestamp(day)] = {
            "vt_symbol": str(leader["vt_symbol"]),
            "b1_turn": float(leader["b1_turn"]),
            "other_b1_turn": float(other["b1_turn"]),
            "other_vt_symbol": str(other["vt_symbol"]),
        }
    return out
