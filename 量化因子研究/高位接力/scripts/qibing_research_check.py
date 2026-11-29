# -*- coding: utf-8 -*-
"""奇兵后续候选终审：双四低一板换手、B2 深低开。

在仓库根目录用 .venv/bin/python 运行；数据由 qibing_research_export.py 生成。
所有新增/删除都经当前 execution.first_touch_replay，不用独立收益口径。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from alphaagent.server.services.high_relay import backtest, contracts, execution, pair_rule

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "量化因子研究/高位接力/qibing_research_data.zip"


def load_data():
    zf = zipfile.ZipFile(DATA)

    def read(name: str, **kwargs) -> pd.DataFrame:
        with zf.open(name) as src:
            return pd.read_csv(src, **kwargs)

    current = read("current_events.csv", low_memory=False)
    n4 = read("n4_events.csv", low_memory=False).set_index("_event_id", drop=False)
    candidates = read("current_candidates.csv", low_memory=False).set_index("_event_id", drop=False)
    pairs = read("pairs.csv", dtype={"代码": str})
    events = pd.concat([current, n4.reset_index(drop=True)], ignore_index=True)
    returns = events[["_event_id", "E3%"]].rename(columns={"_event_id": "event_id"})
    pairs = pairs.merge(returns, on="event_id", how="left")
    for frame in (current, n4, candidates):
        frame["买入日"] = pd.to_datetime(frame["买入日"])
    touch = read("touch.csv", dtype={"代码": str})
    touch_map = {(r.代码, pd.Timestamp(r.买入日).date()): r.首触 for r in touch.itertuples()}
    exact = read("exact_touch.csv", dtype={"代码": str})
    exact_map = {(r.代码, pd.Timestamp(r.买入日).date()): r.秒级首触
                 for r in exact.itertuples()}
    return current, n4, candidates, pairs, touch_map, exact_map


def pair_choice(pairs: pd.DataFrame, n: int, board: int, high: bool,
                open_lo: float, open_hi: float) -> pd.DataFrame:
    """完整两票中选一只；双方换手相同或缺值时不选。"""
    out = []
    col = f"b{board}换手%"
    for _, group in pairs[pairs["N"] == n].groupby("pair_id"):
        group = group.dropna(subset=[col])
        if len(group) != 2 or group[col].nunique() != 2:
            continue
        group = group.sort_values([col, "代码"], ascending=[not high, True])
        chosen, other = group.iloc[0].copy(), group.iloc[1]
        chosen["对手代码"] = other["代码"]
        chosen["对手名称"] = other["名称"]
        chosen["对手买入开盘%"] = other["买入开盘%"]
        chosen["对手末板开盘%"] = other[f"b{n}开盘%"]
        chosen["对手末板换手%"] = other[f"b{n}换手%"]
        chosen["对手一板换手%"] = other["b1换手%"]
        chosen["选择换手差"] = chosen[col] - other[col]
        out.append(chosen)
    frame = pd.DataFrame(out)
    if not len(frame):
        return frame
    return frame[(frame["买入开盘%"] >= open_lo) & (frame["买入开盘%"] < open_hi)
                 & frame["event_id"].notna() & frame["E3%"].notna()].copy()


def stats(frame: pd.DataFrame) -> str:
    returns = frame["E3%"].dropna()
    if not len(returns):
        return "0笔"
    trim = returns.drop(returns.nlargest(3).index).mean() if len(returns) > 3 else np.nan
    return (f"{len(returns)}笔／胜{(returns >= 0).mean():.1%}／均{returns.mean():+.2f}／"
            f"合计{returns.sum():+.2f}／剔3{trim:+.2f}")


def main() -> None:
    current, n4, candidates, pairs, touch_map, exact_map = load_data()

    def replay(extra: pd.DataFrame | None = None, block: pd.Series | None = None):
        base = candidates if block is None else candidates[~block.fillna(False)]
        work = base if extra is None else pd.concat([base, extra])
        return execution.first_touch_replay(work, touch_map, exact_map)

    base, _ = replay()
    assert len(base) == 220
    assert abs(base["E3%"].sum() - 2566.62) < 0.01
    base_year = base.groupby(base["买入日"].dt.year)["E3%"].sum()
    print("BASE", stats(base))

    def bridge(new: pd.DataFrame, label: str) -> None:
        removed = base[~base.index.isin(new.index)]
        added = new[~new.index.isin(base.index)]
        years = new.groupby(new["买入日"].dt.year)["E3%"].sum().subtract(base_year, fill_value=0)
        print(f"\n{label}: {stats(new)}；净差{new['E3%'].sum() - base['E3%'].sum():+.2f}")
        print("分年差", years.round(2).to_dict())
        print("删旧", [(r["买入日"].date().isoformat(), r["名称"], r["E3%"])
                       for _, r in removed.iterrows()])
        print("新增", [(r["买入日"].date().isoformat(), r["名称"], r["E3%"])
                       for _, r in added.iterrows()])

    choice = pair_choice(pairs, 4, 1, False, 4.0, 7.0)
    extra = n4.loc[choice["event_id"]].copy()
    extra["候选口诀"] = "S2"
    extra["方案点"] = "S2"
    combined, decisions = replay(extra=extra)
    actual = combined[combined["候选口诀"] == "S2"]
    bridge(combined, "S2候选：双四低一板换手×今开4~7")
    print("S2实际", stats(actual))
    print("S2状态", pd.Series([decisions.get(i) for i in extra.index]).value_counts().to_dict())
    detail = actual[["买入日", "名称", "E3%", "买入开盘%", "b1换手%", "b2换手%",
                     "b3换手%", "b4换手%", "前波60日最高板", "地基涨跌%"]].merge(
        choice[["event_id", "对手名称", "对手一板换手%", "对手买入开盘%", "对手末板开盘%"]],
        left_on=actual["_event_id"], right_on="event_id", how="left")
    print(detail.sort_values("买入日").round(2).to_string(index=False))
    print("S2实际分年")
    print(actual.groupby(actual["买入日"].dt.year)["E3%"].agg(["count", "mean", "sum"])
          .round(2).to_string())

    print("\nS2开盘邻域（统一账本；按总净差排序）")
    rows = []
    for lo in (3.0, 3.5, 4.0, 4.5, 5.0):
        for hi in (6.0, 6.5, 7.0, 7.5, 8.0):
            if hi <= lo:
                continue
            selected = pair_choice(pairs, 4, 1, False, lo, hi)
            add = n4.loc[selected["event_id"]].copy()
            add["候选口诀"] = "S2"
            add["方案点"] = "S2"
            new, _ = replay(extra=add)
            s2 = new[new["候选口诀"] == "S2"]
            years = new.groupby(new["买入日"].dt.year)["E3%"].sum().subtract(base_year, fill_value=0)
            rows.append({"窗口": f"{lo}~{hi}", "原始": len(selected), "实际S2": len(s2),
                         "S2合计": s2["E3%"].sum(), "总笔": len(new),
                         "总净差": new["E3%"].sum() - base["E3%"].sum(),
                         "负年": int((years < -0.005).sum()), "最差年差": years.min()})
    print(pd.DataFrame(rows).sort_values("总净差", ascending=False).round(2).to_string(index=False))

    print("\nB2深低开邻域")
    for threshold in (-3.0, -3.25, -3.5, -3.75, -4.0, -4.5):
        block = ((candidates["候选口诀"] == "B2")
                 & (candidates["买入开盘%"] <= threshold))
        new, _ = replay(block=block)
        bridge(new, f"B2今开<={threshold}")
        b2 = new[new["候选口诀"] == "B2"]
        print("B2余下", stats(b2))

    print("\nB2全信号（含未启用月份）深低开")
    b2_all = current[(current["方案点"] == "B2") & ~current["未完"]
                     & current["回避"].isna()]
    for threshold in (-3.0, -3.25, -3.5, -3.75, -4.0):
        selected = b2_all[b2_all["买入开盘%"] <= threshold]
        print(threshold, stats(selected),
              selected.groupby(selected["买入日"].dt.year)["E3%"].sum().round(2).to_dict())
    print("\nB2产品路径：先改信号和月组投票，再重算同日首触")

    def dynamic_replay(threshold: float | None):
        done = current[~current["未完"]].copy().set_index("_event_id", drop=False)
        done["回避"] = done["回避"].fillna("")
        if threshold is not None:
            risk = ((done["方案点"] == "B2") & (done["买入开盘%"] <= threshold))
            done.loc[risk, "回避"] = "B2深低开研究"
        dyn_trades = backtest._dyn_trades(done)
        through_month = pd.Timestamp(current["买入日"].max()).strftime("%Y-%m")
        states = contracts.dyn_month_states(dyn_trades, through_month=through_month)

        def take_point(row) -> str:
            state = contracts.dyn_state_at(states, str(row["月"]))
            return contracts.dyn_take_point(state, str(row["方案点"]), str(row["弱口诀"]),
                                            row.get("方案子项"))

        take = done.apply(take_point, axis=1)
        avoid = done["回避"].fillna(False).astype(bool)
        take = take.where(~avoid, "")
        pair_mask = done["S1候选"].fillna(False).astype(bool) & ~avoid
        selected = done[(take != "") | pair_mask].copy()
        selected["候选口诀"] = take[(take != "") | pair_mask].where(
            take[(take != "") | pair_mask] != "", pair_rule.PAIR_POINT)
        new, _ = execution.first_touch_replay(selected, touch_map, exact_map)
        return new, states

    original_dynamic, original_states = dynamic_replay(None)
    assert set(original_dynamic.index) == set(base.index)
    for threshold in (-3.25, -3.5):
        new, states = dynamic_replay(threshold)
        changed = {m: (original_states.get(m), states.get(m)) for m in states
                   if original_states.get(m) != states.get(m)}
        bridge(new, f"B2产品路径今开<={threshold}")
        print("月组状态变化", changed)


main()
