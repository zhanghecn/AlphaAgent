# -*- coding: utf-8 -*-
"""梯队环境首轮候选的邻域与统一账户终审。"""
from __future__ import annotations

import pandas as pd

import ladder_context_research_check as research
from alphaagent.server.services.high_relay import execution

YEARS = list(range(2020, 2027))


def main() -> None:
    _, _, candidates, ladder, events, touch_map, exact_map, _ = research.load_data()
    data = research.add_context(ladder, events)
    base, _ = execution.first_touch_replay(candidates, touch_map, exact_map)
    assert len(base) == 217 and abs(base["E3%"].sum() - 2583.89) < 0.01
    candidate_ids = set(candidates.index)
    base_year = base.groupby(base["买入日"].dt.year)["E3%"].sum().reindex(YEARS, fill_value=0)

    targets = []
    for hi in (3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0):
        targets.append((f"双高竞价领先0~{hi}", "H2", "open_top", (0.0, hi), "none"))
    for window in ((3.0, 5.0), (3.0, 7.0), (-90.0, 9.5), (5.0, 9.5)):
        targets.append((f"双高竞价领先{window}", "H2", "open_top", window, "none"))
    for hi in (4.0, 4.5, 5.0, 5.5, 6.0, 7.0):
        targets.append((f"三高低一板换手3~{hi}×强于二板均", "H3", "b1_low",
                        (3.0, hi), "gt_two_mean"))
    for window in ((2.5, 5.0), (3.5, 5.0), (3.0, 5.0), (3.0, 7.0)):
        targets.append((f"三高低一板换手{window}×无二板条件", "H3", "b1_low",
                        window, "none"))
    for comparison in ("gt_two_max", "two_max_ge4", "gap_two_1", "two_max_0_4"):
        for hi in (5.0, 7.0):
            targets.append((f"三高低一板换手3~{hi}×{comparison}", "H3", "b1_low",
                            (3.0, hi), comparison))
    for context in ("H3", "H1~3有二", "H2"):
        for hi in (4.0, 5.0):
            targets.append((f"{context}竞价领先0~{hi}×强于二板均", context, "open_top",
                            (0.0, hi), "gt_two_mean"))
    for context in ("H1~3有二", "H3"):
        targets.append((f"{context}低一板换手3~5×强于二板均", context, "b1_low",
                        (3.0, 5.0), "gt_two_mean"))

    records = []
    details = {}
    for label, context, selector, window, comparison in targets:
        selected = research.selected_rows(data, context, selector, window, comparison)
        touched = research.completed_touch(selected)
        new = touched[~touched["event_id"].isin(candidate_ids)]
        extra = events.loc[sorted(new["event_id"])].copy()
        extra["候选口诀"] = "R1"
        extra["方案点"] = "R1"
        combined, decisions = execution.first_touch_replay(
            pd.concat([candidates, extra]), touch_map, exact_map)
        actual = combined[combined["候选口诀"].eq("R1")]
        year_diff = combined.groupby(combined["买入日"].dt.year)["E3%"].sum().reindex(
            YEARS, fill_value=0).subtract(base_year, fill_value=0)
        removed = base[~base.index.isin(combined.index)]
        added = combined[~combined.index.isin(base.index)]
        record = {
            "候选": label, "原始新票": len(new), "实际R1": len(actual),
            "R1均": research.metric(actual)["avg"], "R1剔3": research.metric(actual)["trim3"],
            "总笔": len(combined), "净差": combined["E3%"].sum() - base["E3%"].sum(),
            "负年": int((year_diff < -0.005).sum()), "最差年": year_diff.min(),
            **{str(y): year_diff.loc[y] for y in YEARS},
        }
        records.append(record)
        details[label] = (selected, touched, new, combined, actual, removed, added,
                          year_diff, decisions)
    result = pd.DataFrame(records).sort_values(["负年", "净差"], ascending=[True, False])
    print("== 定向候选终审 ==")
    print(result.round(2).to_string(index=False))

    passing = result[(result["负年"] == 0) & (result["净差"] > 0)
                     & (result["实际R1"] >= 8) & (result["R1剔3"] > 0)]
    print(f"\n== 当前无年份下降且R1剔三为正：{len(passing)} 个 ==")
    for label in passing["候选"]:
        selected, touched, new, combined, actual, removed, added, year_diff, _ = details[label]
        print(f"\n{label}\n总账={research.metric_text(combined)}；R1={research.metric_text(actual)}")
        print("原始新票分年")
        print(research.yearly(new).round(2).to_string(index=False))
        print("实际R1分年")
        print(research.yearly(actual).round(2).to_string(index=False))
        print("删旧", [(r["买入日"].date().isoformat(), r["名称"], r["E3%"])
                       for _, r in removed.iterrows()])
        cols = ["买入日", "名称", "N", "E3%", "买入开盘%", "高位只数", "二板只数",
                "two_open_max", "two_open_mean", "high_open_gap_other", "b1换手%"]
        source = new.set_index("event_id", drop=False)
        rows = []
        for idx, r in added.iterrows():
            item = {"买入日": r["买入日"], "名称": r["名称"], "N": r["N"], "E3%": r["E3%"]}
            if idx in source.index:
                item.update(source.loc[idx, cols[4:]].to_dict())
            rows.append(item)
        print("新增明细")
        print(pd.DataFrame(rows).round(2).to_string(index=False))


if __name__ == "__main__":
    main()
