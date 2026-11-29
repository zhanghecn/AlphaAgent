# -*- coding: utf-8 -*-
"""三高位低一板换手候选的最终可复跑验收。

主候选刻意采用 3~4.5 的保守自然窗口，不采用贴近单票收益的边界。
历史宇宙沿用产品当前主板非 ST/退名单；本脚本不把该限制伪装成时点名单。
"""
from __future__ import annotations

import pandas as pd

import ladder_context_research_check as research
from alphaagent.server.services.high_relay import backtest, contracts, execution

YEARS = list(range(2020, 2027))
MAIN_WINDOW = (3.0, 4.5)


def replay_candidate(data, events, candidates, touch_map, exact_map, window):
    selected = research.selected_rows(data, "H3", "b1_low", window, "gt_two_mean")
    touched = research.completed_touch(selected)
    new = touched[~touched["event_id"].isin(candidates.index)]
    extra = events.loc[sorted(new["event_id"])].copy()
    extra["候选口诀"] = "R3"
    extra["方案点"] = "R3"
    combined, decisions = execution.first_touch_replay(
        pd.concat([candidates, extra]), touch_map, exact_map)
    return selected, touched, new, extra, combined, decisions


def main() -> None:
    current, _, candidates, ladder, events, touch_map, exact_map, meta = research.load_data()
    data = research.add_context(ladder, events)
    base, _ = execution.first_touch_replay(candidates, touch_map, exact_map)
    assert len(base) == 217 and abs(base["E3%"].sum() - 2583.89) < 0.01

    # 新候选与 S1 一样只负责选票，不参与强/弱月组投票；先独立重算原月组作锚。
    done = current[~current["未完"].fillna(False).astype(bool)].copy()
    done["回避"] = done["回避"].fillna("")
    dyn_trades = backtest._dyn_trades(done)
    through_month = pd.Timestamp(current["买入日"].max()).strftime("%Y-%m")
    states = contracts.dyn_month_states(dyn_trades, through_month=through_month)
    assert states == meta["month_states"]

    selected, touched, new, extra, combined, decisions = replay_candidate(
        data, events, candidates, touch_map, exact_map, MAIN_WINDOW)
    actual = combined[combined["候选口诀"].eq("R3")]
    removed = base[~base.index.isin(combined.index)]
    added = combined[~combined.index.isin(base.index)]
    assert len(selected) == 11, len(selected)
    assert len(touched) == len(new) == len(actual) == 8
    assert len(added) == 8 and removed.empty
    assert len(combined) == 225
    assert abs(combined["E3%"].sum() - 2629.39) < 0.01
    assert (actual["E3%"] > 0).all()
    assert all(decisions.get(idx) == execution.ENTERED for idx in extra.index)
    # 三只高位票的一板换手必须全部已知，不能在缺值时假装知道谁最低。
    for day in selected["信号日"].unique():
        group = data[(data["信号日"] == day) & data["N"].ge(3)]
        assert len(group) == 3 and group["b1换手%"].count() == 3
    print("主规则：T-1产品宇宙（主板非ST/退）恰好3只三板及以上；选一板换手最低者（同值不选）；")
    print("T日9:25今开[3,4.5)且高于全部有二板开盘票的平均今开；触板且非一字后按涨停价买。")
    print("BASE", research.metric_text(base))
    print("RESULT", research.metric_text(combined))
    print("R3", research.metric_text(actual))
    print("盘前选择", len(selected), "；实际触板", len(touched), "；未触板不计交易", len(selected) - len(touched))
    print("月组状态变化", 0, "；删旧", len(removed), "；新增", len(added))
    print("早段2020~2022", research.metric_text(actual[actual["买入日"].dt.year <= 2022]))
    print("近期2023~2026", research.metric_text(actual[actual["买入日"].dt.year >= 2023]))
    print("R3分年")
    print(research.yearly(actual).round(2).to_string(index=False))

    base_year = base.groupby(base["买入日"].dt.year)["E3%"].sum().reindex(YEARS, fill_value=0)
    year_diff = combined.groupby(combined["买入日"].dt.year)["E3%"].sum().reindex(
        YEARS, fill_value=0).subtract(base_year, fill_value=0)
    assert (year_diff >= -0.005).all()
    print("账户分年差", year_diff.round(2).to_dict())
    print("成本敏感性（无删旧，直接从8笔新增逐笔扣除）")
    for cost in (0.0, 0.5, 1.0):
        adjusted = actual["E3%"] - cost
        by_year = adjusted.groupby(actual["买入日"].dt.year).sum()
        positive_years = year_diff[year_diff > 0].index
        assert all(by_year.get(year, 0.0) > 0 for year in positive_years)
        print(f"每笔扣{cost:.1f}: 净差{adjusted.sum():+.2f}，剔3{adjusted.drop(adjusted.nlargest(3).index).mean():+.2f}")

    cols = ["买入日", "名称", "N", "E3%", "买入开盘%", "two_open_mean", "two_open_max",
            "b1换手%", "high_open_gap_other", "链"]
    print("八笔实际新增")
    print(actual[["_event_id"]].join(data.set_index("event_id"), how="left")
          .sort_values("买入日")[cols].round(2).to_string(index=False))
    print("三只盘前入选但未触板（保留在分母，不改买其他票）")
    print(selected[~selected["触板"].astype(bool)][["买入日", "名称", "N", "买入开盘%",
                                                    "two_open_mean", "b1换手%"]]
          .round(2).to_string(index=False))

    rows = []
    for lo in (3.0, 3.25, 3.5):
        for hi in (4.0, 4.25, 4.5, 4.7, 4.8):
            _, _, _, extra_n, combined_n, _ = replay_candidate(
                data, events, candidates, touch_map, exact_map, (lo, hi))
            actual_n = combined_n[combined_n["候选口诀"].eq("R3")]
            diff_n = combined_n.groupby(combined_n["买入日"].dt.year)["E3%"].sum().reindex(
                YEARS, fill_value=0).subtract(base_year, fill_value=0)
            m = research.metric(actual_n)
            rows.append({"窗": f"{lo:g}~{hi:g}", "R3笔": m["n"], "R3合计": m["sum"],
                         "R3剔3": m["trim3"], "净差": combined_n["E3%"].sum() - base["E3%"].sum(),
                         "负年": int((diff_n < -0.005).sum())})
    neighbors = pd.DataFrame(rows)
    assert (neighbors["负年"] == 0).all()
    assert (neighbors["净差"] > 0).all() and (neighbors["R3剔3"] > 0).all()
    print("15个开窗邻域全部通过")
    print(neighbors.round(2).to_string(index=False))
    for hi in (4.9, 5.0):
        _, _, _, _, wider, _ = replay_candidate(
            data, events, candidates, touch_map, exact_map, (3.0, hi))
        wider_diff = wider.groupby(wider["买入日"].dt.year)["E3%"].sum().reindex(
            YEARS, fill_value=0).subtract(base_year, fill_value=0)
        assert wider_diff.loc[2021] < -0.005
        print(f"上界扩到{hi:g}：净差{wider['E3%'].sum() - base['E3%'].sum():+.2f}，"
              f"2021={wider_diff.loc[2021]:+.2f}，不扩窗")

    for label, mask in (
            ("高位恰2只且二板空档", data["高位只数"].eq(2) & data["二板只数"].eq(0)),
            ("高位1~3只且二板空档", data["高位只数"].between(1, 3) & data["二板只数"].eq(0))):
        sample = research.completed_touch(
            data[mask & data["N"].ge(3) & data["买入开盘%"].lt(9.5)])
        print(label, research.metric_text(sample))
    print("LADDER_CONTEXT_FINAL_OK")


if __name__ == "__main__":
    main()
