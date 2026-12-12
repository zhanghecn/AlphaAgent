"""高位接力统一成交:9:25前二固定仓位,盘中严格突破+9%才成交。

所有口诀只负责候选;同日按今开%选前二,未触发名额留现金,低竞价候选不得递补。
v7.46 全释放门槛:任何持仓未完全释放(含尾盘卖出日当天)时,当日所有候选不买。
首触时刻只在交割单展示,不参与成交。
"""
from __future__ import annotations

from collections.abc import Hashable

import pandas as pd

ENTERED = "entered"
SKIPPED_HOLDING = "skipped_holding"
SKIPPED_LATER = "skipped_later"      # 仅兼容旧数据展示
SKIPPED_TIMING = "skipped_timing"    # 仅兼容旧数据展示
SKIPPED_NOT_SELECTED = "not_selected"
SKIPPED_SOLE_ONLY = "skipped_sole_only"
SKIPPED_CAPITAL = "skipped_capital"
BASKET_MAX = 2


def _open_pct_value(value: object) -> float:
    """今开%排序键:缺失/NaN 排最后。"""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return float("-inf")
    return number if number == number else float("-inf")


def select_basket_keys(
    candidates: list[tuple[Hashable, str, object, str]],
    max_per_day: int = BASKET_MAX,
    sole_only_points: set[str] | None = None,
    capital_blocked: bool = False,
) -> tuple[list[Hashable], dict[Hashable, str]]:
    """9:25 先选前二,不读当天后续走势;候选=(键,代码,今开%,口诀)。

    返回(入选键,排除状态)。入选票之后是否成交由 +9% 触发决定;未入选/被挡状态在这里
    一次定死,实时与历史回放共用,不能再按最终触板名单事后补位。
    """
    sole_only_points = sole_only_points or set()
    if capital_blocked:
        return [], {key: SKIPPED_CAPITAL for key, _, _, _ in candidates}
    has_other = any(point not in sole_only_points for _, _, _, point in candidates)
    available: list[tuple[Hashable, str, object, str]] = []
    decisions: dict[Hashable, str] = {}
    for item in candidates:
        key, _, _, point = item
        if point in sole_only_points and has_other:
            decisions[key] = SKIPPED_SOLE_ONLY
        else:
            available.append(item)
    available.sort(key=lambda item: (-_open_pct_value(item[2]), item[1]))
    cap = max(1, int(max_per_day))
    selected = [item[0] for item in available[:cap]]
    decisions.update({item[0]: SKIPPED_NOT_SELECTED for item in available[cap:]})
    return selected, decisions


def basket_replay(trades: pd.DataFrame, max_per_day: int = BASKET_MAX,
                  sole_only_points: set[str] | None = None,
                  ) -> tuple[pd.DataFrame, dict[object, str]]:
    """9:25 前二占位 + 盘中 +9% 触发成交;未触发名额留现金,绝不递补。

    trades 必须包含当天全部合规候选,未触发候选用 _触发=False 保留;旧测试缺该列时按
    已触发兼容。每个入选名额固定 1/N 仓位,只有触发才进入 executed 并占用后续仓位。
    """
    sole_only_points = sole_only_points or set()
    if not len(trades):
        return trades.copy(), {}
    work = trades.copy()
    work["_buy_dt"] = pd.to_datetime(work["买入日"])
    decisions: dict[object, str] = {}
    accepted: list[tuple[object, float]] = []
    last_exit: dict[str, pd.Timestamp] = {}
    for day, group in work.groupby("_buy_dt", sort=True):
        positions_open = any(exit_day >= day for exit_day in last_exit.values())
        candidates = [
            (idx, str(row["代码"]), row.get("买入开盘%"), str(row.get("方案点") or ""))
            for idx, row in group.iterrows()
        ]
        selected, daily_decisions = select_basket_keys(
            candidates, max_per_day=max_per_day, sole_only_points=sole_only_points,
            capital_blocked=positions_open)
        decisions.update(daily_decisions)
        weight = 1.0 / len(selected) if selected else 0.0
        for idx in selected:
            row = work.loc[idx]
            if not bool(row.get("_触发", True)):
                decisions[idx] = "no_trigger"
                continue
            accepted.append((idx, weight))
            decisions[idx] = ENTERED
            exit_day = pd.to_datetime(row.get("E3退出日"), errors="coerce")
            if pd.notna(exit_day):
                last_exit[str(row["代码"])] = exit_day
    if not accepted:
        out = work.iloc[0:0].drop(columns=["_buy_dt"]).copy()
        out["weight"] = pd.Series(dtype=float)
        out["同票持仓重叠"] = False
        return out, decisions
    out = work.loc[[idx for idx, _ in accepted]].drop(columns=["_buy_dt"]).copy()
    out["weight"] = [weight for _, weight in accepted]
    out["同票持仓重叠"] = False
    return out, decisions
