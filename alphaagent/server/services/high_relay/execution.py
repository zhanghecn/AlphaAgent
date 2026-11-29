"""高位接力统一成交:所有口诀只负责候选,同一天第一个真实触板者买入。

同一股票的多口诀归属仍在 contracts.dyn_take_point;不同股票跨日不互斥,
同票持仓未退出时不重复买。历史缺首触时间或最早时间并列时不猜顺序、不按代码排名。
"""
from __future__ import annotations

from collections.abc import Hashable
from datetime import date, datetime

import pandas as pd

ENTERED = "entered"
SKIPPED_HOLDING = "skipped_holding"
SKIPPED_LATER = "skipped_later"
SKIPPED_TIMING = "skipped_timing"


def _time_value(value: object) -> float | None:
    """HH:MM、datetime或Unix秒统一成可比较数字;未知返回None。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.timestamp()
    text = str(value).strip()
    if not text or text.lower() in {"nan", "nat", "none"}:
        return None
    try:
        if len(text) >= 5 and text[2] == ":":
            seconds = int(text[6:8]) if len(text) >= 8 and text[5] == ":" else 0
            return float(int(text[:2]) * 3600 + int(text[3:5]) * 60 + seconds)
        return float(text)
    except (TypeError, ValueError):
        return None


def choose_first_touch(candidates: list[tuple[Hashable, object]],
                       ) -> tuple[Hashable | None, str]:
    """返回(唯一最早候选键,原因);只有一只时不需要知道具体时刻。

    多只候选必须都有时刻;最早时刻并列或缺时刻都返回 None，调用方标
    skipped_timing。绝不使用代码、口诀编号或DataFrame顺序冒充触板先后。
    """
    if not candidates:
        return None, "empty"
    if len(candidates) == 1:
        return candidates[0][0], "single"
    timed = [(key, _time_value(touch)) for key, touch in candidates]
    if any(touch is None for _, touch in timed):
        return None, "unknown"
    first = min(float(touch) for _, touch in timed if touch is not None)
    winners = [key for key, touch in timed if touch == first]
    if len(winners) != 1:
        return None, "tie"
    return winners[0], "first"


def choose_historical_first_touch(
    candidates: list[tuple[Hashable, str]],
    day: date,
    touch_map: dict[tuple[str, date], str],
    exact_touch_map: dict[tuple[str, date], str] | None = None,
) -> tuple[Hashable | None, str]:
    """历史同刻优先用双方秒级归档;缺一方精确值时仍按15分钟桶判断。

    若桶也相同则返回并列,不会把“一个精确值+一个粗桶”强行比大小。
    """
    exact_touch_map = exact_touch_map or {}
    if len(candidates) > 1 and all((code, day) in exact_touch_map for _, code in candidates):
        return choose_first_touch([(key, exact_touch_map[(code, day)])
                                   for key, code in candidates])
    return choose_first_touch([(key, touch_map.get((code, day)))
                               for key, code in candidates])


def first_touch_replay(
    trades: pd.DataFrame,
    touch_map: dict[tuple[str, date], str],
    exact_touch_map: dict[tuple[str, date], str] | None = None,
) -> tuple[pd.DataFrame, dict[object, str]]:
    """同日首触+同票跨日去重回放;返回实际成交行和每个候选的执行状态。

    trades已按各自口诀通过竞价/月组/回避门,且只含真实触板事件。
    每天最多新买一只;不同股票跨日不互斥。同票退出日按收盘卖出,
    当天不能重复买。首触成交后,当天其他股票标为较晚触板。
    """
    if not len(trades):
        return trades.copy(), {}
    work = trades.copy()
    work["_buy_dt"] = pd.to_datetime(work["买入日"])
    decisions: dict[object, str] = {}
    accepted: list[object] = []
    last_exit: dict[str, pd.Timestamp] = {}
    for day, group in work.groupby("_buy_dt", sort=True):
        candidates = []
        for idx, row in group.iterrows():
            code = str(row["代码"])
            prior_exit = last_exit.get(code)
            if prior_exit is not None and day <= prior_exit:
                decisions[idx] = SKIPPED_HOLDING
            else:
                candidates.append((idx, code))
        winner, reason = choose_historical_first_touch(
            candidates, pd.Timestamp(day).date(), touch_map, exact_touch_map)
        if winner is None:
            if reason != "empty":
                decisions.update({idx: SKIPPED_TIMING for idx, _ in candidates})
            continue
        row = work.loc[winner]
        exit_day = pd.to_datetime(row.get("E3退出日"), errors="coerce")
        if pd.isna(exit_day):
            decisions[winner] = SKIPPED_TIMING
            continue
        accepted.append(winner)
        decisions[winner] = ENTERED
        last_exit[str(row["代码"])] = exit_day
        for idx, _ in candidates:
            if idx != winner:
                decisions[idx] = SKIPPED_LATER
    out = work.loc[accepted].drop(columns=["_buy_dt"])
    out["同票持仓重叠"] = False
    return out, decisions
