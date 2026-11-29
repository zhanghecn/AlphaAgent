# -*- coding: utf-8 -*-
"""高位稀缺、二板对照与竞价相对强弱研究。

在仓库根目录用 .venv/bin/python 运行；数据由 qibing_research_export.py 生成。
选股只读 T-1 梯队和 T 日 9:25 开盘；E3 仅做事后评价。新增候选最终都进入
当前 execution.first_touch_replay，不把原始信号收益当成账户净增收益。
本脚本的全样本扫描只用于发现假设，不构成样本外验证；候选必须另做时序、
邻域、静态回避和逐笔桥接终审。
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from alphaagent.server.services.high_relay import execution

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "量化因子研究/高位接力/ladder_context_research_data.zip"
YEARS = list(range(2020, 2027))
WINDOWS = [
    (-90.0, 9.5), (-3.0, 0.0), (0.0, 3.0), (0.0, 4.0), (0.0, 5.0),
    (3.0, 5.0), (3.0, 7.0), (5.0, 7.0), (5.0, 9.5), (7.0, 9.5),
]
SELECTORS = ("all", "open_top", "open_low", "top_board", "board_open_top",
             "b1_high", "b1_low")


def load_data():
    zf = zipfile.ZipFile(DATA)

    def read(name: str, **kwargs) -> pd.DataFrame:
        with zf.open(name) as src:
            return pd.read_csv(src, **kwargs)

    current = read("current_events.csv", low_memory=False)
    high = read("high_events.csv", low_memory=False)
    candidates = read("current_candidates.csv", low_memory=False).set_index(
        "_event_id", drop=False)
    ladder = read("ladder.csv", dtype={"代码": str}, low_memory=False)
    for frame in (current, high, candidates, ladder):
        frame["买入日"] = pd.to_datetime(frame["买入日"])
    ladder["信号日"] = pd.to_datetime(ladder["信号日"])
    events = pd.concat([current, high], ignore_index=True, sort=False)
    events = events.drop_duplicates("_event_id").set_index("_event_id", drop=False)
    touch = read("touch.csv", dtype={"代码": str})
    touch_map = {(r.代码, pd.Timestamp(r.买入日).date()): r.首触 for r in touch.itertuples()}
    exact = read("exact_touch.csv", dtype={"代码": str})
    exact_map = {(r.代码, pd.Timestamp(r.买入日).date()): r.秒级首触
                 for r in exact.itertuples()}
    meta = json.loads(zf.read("meta.json"))
    return current, high, candidates, ladder, events, touch_map, exact_map, meta


def _unique_extreme(frame: pd.DataFrame, column: str, high: bool) -> pd.Series:
    grouped = frame.groupby("信号日", sort=False)[column]
    extreme = grouped.transform("max" if high else "min")
    at_extreme = frame[column].notna() & frame[column].eq(extreme)
    count = at_extreme.groupby(frame["信号日"], sort=False).transform("sum")
    return at_extreme & count.eq(1)


def add_context(ladder: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """拼接每日竞价环境；所有排名都在完整梯队中计算，不看是否触板。"""
    out = ladder.copy()
    # 未触板行的 event_id 全为空，不能直接 merge（空键会互相配对）；按唯一事件映射。
    for column in ("E3%", "E3退出日", "持有天数", "次日收%", "回避"):
        out[column] = out["event_id"].map(events[column])
    high = out[out["N"] >= 3].copy()
    two = out[out["N"] == 2].copy()
    for prefix, frame in (("high", high), ("two", two)):
        grouped = frame.groupby("信号日", sort=False)["买入开盘%"]
        for stat in ("max", "min", "mean", "median"):
            out[f"{prefix}_open_{stat}"] = out["信号日"].map(getattr(grouped, stat)())
        out[f"{prefix}_open_n"] = out["信号日"].map(grouped.count()).fillna(0).astype(int)
        for threshold in (0.0, 3.0, 5.0):
            counts = frame[frame["买入开盘%"] >= threshold].groupby("信号日").size()
            key = f"{prefix}_open_ge{threshold:g}_n"
            out[key] = out["信号日"].map(counts).fillna(0).astype(int)
        negative = frame[frame["买入开盘%"] < 0].groupby("信号日").size()
        out[f"{prefix}_open_negative_n"] = out["信号日"].map(negative).fillna(0).astype(int)

    out["high_open_gap_two_max"] = out["买入开盘%"] - out["two_open_max"]
    out["high_open_gap_two_mean"] = out["买入开盘%"] - out["two_open_mean"]
    out["high_open_gap_other"] = np.nan
    out["high_open_mean_other"] = np.nan
    out["sel_open_top"] = False
    out["sel_open_low"] = False
    out["sel_b1_high"] = False
    out["sel_b1_low"] = False
    out["sel_top_board"] = False
    out["sel_board_open_top"] = False
    if len(high):
        other_sum = high.groupby("信号日")["买入开盘%"].transform("sum")
        other_count = high.groupby("信号日")["买入开盘%"].transform("count")
        # 只数=2 时直接得到对手开盘；更多时用均差另列，不把缺失值当 0。
        other_max = high.groupby("信号日")["买入开盘%"].transform("max")
        own_is_max = high["买入开盘%"].eq(other_max)
        top_count = own_is_max.groupby(high["信号日"], sort=False).transform("sum")
        unique_top = own_is_max & top_count.eq(1)
        second = high[~own_is_max].groupby("信号日")["买入开盘%"].max()
        # 非最高者的对手最高值就是全组最高；唯一最高者看第二名；并列最高者差距为0。
        other = other_max.copy()
        other.loc[unique_top] = high.loc[unique_top, "信号日"].map(second)
        out.loc[high.index, "high_open_gap_other"] = high["买入开盘%"] - other
        out.loc[high.index, "high_open_mean_other"] = (
            (other_sum - high["买入开盘%"]) / (other_count - 1).replace(0, np.nan))
        for selector, column, is_high in (
                ("sel_open_top", "买入开盘%", True), ("sel_open_low", "买入开盘%", False),
                ("sel_b1_high", "b1换手%", True), ("sel_b1_low", "b1换手%", False)):
            out.loc[high.index, selector] = _unique_extreme(high, column, is_high)
        top_n = high.groupby("信号日")["N"].transform("max")
        top = high[high["N"].eq(top_n)].copy()
        out.loc[top.index, "sel_top_board"] = True
        out.loc[top.index, "sel_board_open_top"] = _unique_extreme(top, "买入开盘%", True)
    out["sel_all"] = True
    return out


def completed_touch(frame: pd.DataFrame) -> pd.DataFrame:
    """已完结真实触板事件，且不得绕过现有静态硬回避。"""
    return frame[frame["event_id"].notna() & frame["E3%"].notna()
                 & frame["回避"].fillna("").astype(str).eq("")]


def metric(frame: pd.DataFrame) -> dict[str, float | int]:
    r = frame["E3%"].dropna()
    if not len(r):
        return {"n": 0, "win": np.nan, "avg": np.nan, "sum": 0.0, "trim3": np.nan}
    return {"n": len(r), "win": float((r > 0).mean()), "avg": float(r.mean()),
            "sum": float(r.sum()),
            "trim3": float(r.drop(r.nlargest(3).index).mean()) if len(r) > 3 else np.nan}


def metric_text(frame: pd.DataFrame) -> str:
    m = metric(frame)
    if not m["n"]:
        return "0笔"
    return (f"{m['n']}笔／胜{m['win']:.1%}／均{m['avg']:+.2f}／"
            f"合计{m['sum']:+.2f}／剔3{m['trim3']:+.2f}")


def yearly(frame: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for year, group in frame.groupby(frame["买入日"].dt.year):
        rows.append({"年": int(year), **metric(group)})
    return pd.DataFrame(rows)


def print_grouped(frame: pd.DataFrame, columns: list[str], min_n: int = 1) -> None:
    rows = []
    for keys, group in frame.groupby(columns, dropna=False):
        if len(group) < min_n:
            continue
        keys = keys if isinstance(keys, tuple) else (keys,)
        rows.append({**dict(zip(columns, keys, strict=True)), **metric(group)})
    if rows:
        print(pd.DataFrame(rows).round(2).to_string(index=False))
    else:
        print("无样本")


def comparison_mask(frame: pd.DataFrame, name: str) -> pd.Series:
    if name == "none":
        return pd.Series(True, index=frame.index)
    if name == "gt_two_max":
        return frame["high_open_gap_two_max"] > 0
    if name == "gt_two_mean":
        return frame["high_open_gap_two_mean"] > 0
    if name == "gap_two_1":
        return frame["high_open_gap_two_max"] >= 1
    if name == "gap_two_3":
        return frame["high_open_gap_two_max"] >= 3
    if name == "two_max_lt0":
        return frame["two_open_max"] < 0
    if name == "two_max_0_4":
        return frame["two_open_max"].between(0, 4, inclusive="left")
    if name == "two_max_ge4":
        return frame["two_open_max"] >= 4
    raise ValueError(name)


def window_text(window: tuple[float, float]) -> str:
    lo, hi = window
    return f"{lo:g}~{hi:g}"


def selected_rows(frame: pd.DataFrame, context: str, selector: str,
                  window: tuple[float, float], comparison: str) -> pd.DataFrame:
    high_n = frame["高位只数"]
    two_n = frame["二板只数"]
    contexts = {
        "H2无二": high_n.eq(2) & two_n.eq(0),
        "H1~3无二": high_n.between(1, 3) & two_n.eq(0),
        "H1~3有二": high_n.between(1, 3) & two_n.gt(0),
        "H2有二": high_n.eq(2) & two_n.gt(0),
        "H1": high_n.eq(1),
        "H2": high_n.eq(2),
        "H3": high_n.eq(3),
    }
    mask = contexts[context] & frame["N"].ge(3) & frame[f"sel_{selector}"]
    lo, hi = window
    mask &= frame["买入开盘%"].ge(lo) & frame["买入开盘%"].lt(hi)
    mask &= comparison_mask(frame, comparison)
    return frame[mask].copy()


def main() -> None:
    current, high, candidates, ladder, events, touch_map, exact_map, meta = load_data()
    data = add_context(ladder, events)
    base, base_decisions = execution.first_touch_replay(candidates, touch_map, exact_map)
    assert len(base) == 217, len(base)
    assert abs(base["E3%"].sum() - 2583.89) < 0.01
    print("DATA", {k: v for k, v in meta.items() if k != "month_states"})
    print("BASE", metric_text(base))
    candidate_ids = set(candidates.index)
    valid = completed_touch(data)
    valid = valid[valid["买入开盘%"].lt(9.5)].copy()
    high_valid = valid[valid["N"] >= 3].copy()

    print("\n== 完整梯队信号日数量 ==")
    days = data.drop_duplicates("信号日")
    print(pd.crosstab(pd.cut(days["高位只数"], [-0.5, 0.5, 1.5, 2.5, 3.5, np.inf],
                             labels=["0", "1", "2", "3", "4+"]),
                      days["二板只数"].eq(0).map({True: "无二板", False: "有二板"})).to_string())
    print("\n== 高位真实触板：高位只数×二板是否空档 ==")
    high_valid["高位桶"] = high_valid["高位只数"].clip(upper=4).astype(str).replace("4", "4+")
    high_valid["二板环境"] = np.where(high_valid["二板只数"].eq(0), "无二板", "有二板")
    print_grouped(high_valid, ["高位桶", "二板环境"])
    print("\n== 高位真实触板：自身板高×环境 ==")
    high_valid["自身板高"] = np.where(high_valid["N"] >= 5, "5+", high_valid["N"].astype(str))
    print_grouped(high_valid, ["自身板高", "高位桶", "二板环境"])

    for context in ("H2无二", "H1~3无二", "H1~3有二", "H2有二"):
        context_mask = {
            "H2无二": data["高位只数"].eq(2) & data["二板只数"].eq(0),
            "H1~3无二": data["高位只数"].between(1, 3) & data["二板只数"].eq(0),
            "H1~3有二": data["高位只数"].between(1, 3) & data["二板只数"].gt(0),
            "H2有二": data["高位只数"].eq(2) & data["二板只数"].gt(0),
        }[context]
        sample = valid[valid["N"].ge(3) & context_mask.loc[valid.index]].copy()
        sample["今开桶"] = pd.cut(sample["买入开盘%"], [-np.inf, -3, 0, 3, 5, 7, 9.5],
                                  right=False)
        print(f"\n== {context} 今开分档 == 总样本 {metric_text(sample)}")
        print_grouped(sample, ["今开桶"])

    print("\n== 有二板时：高位自身开盘减二板最高开盘 ==")
    compared = high_valid[high_valid["二板只数"].gt(0)].copy()
    compared["相对二板"] = pd.cut(compared["high_open_gap_two_max"],
                                 [-np.inf, -3, 0, 1, 3, np.inf], right=False)
    print_grouped(compared, ["高位桶", "相对二板"])

    comparisons = ("none", "gt_two_max", "gt_two_mean", "gap_two_1", "gap_two_3",
                   "two_max_lt0", "two_max_0_4", "two_max_ge4")
    records: list[dict[str, object]] = []
    for context in ("H2无二", "H1~3无二", "H1~3有二", "H2有二", "H1", "H2", "H3"):
        for selector in SELECTORS:
            for window in WINDOWS:
                for comparison in comparisons:
                    if context.endswith("无二") and comparison != "none":
                        continue
                    selected = selected_rows(data, context, selector, window, comparison)
                    touched = completed_touch(selected)
                    new = touched[~touched["event_id"].isin(candidate_ids)]
                    if len(new) < 5:
                        continue
                    all_m = metric(touched)
                    new_m = metric(new)
                    early = new[new["买入日"].dt.year <= 2022]
                    recent = new[new["买入日"].dt.year >= 2023]
                    records.append({
                        "环境": context, "选择": selector, "今开": window_text(window),
                        "二板对照": comparison, "盘前选": len(selected), "触板": len(touched),
                        "全信号均": all_m["avg"], "全信号合计": all_m["sum"],
                        "新票": len(new), "新票均": new_m["avg"], "新票合计": new_m["sum"],
                        "新票剔3": new_m["trim3"], "早期": early["E3%"].sum(),
                        "近期": recent["E3%"].sum(), "早期数": len(early), "近期数": len(recent),
                        "年数": new["买入日"].dt.year.nunique(),
                        "ids": tuple(sorted(new["event_id"])),
                    })
    result = pd.DataFrame(records)
    public_cols = [c for c in result.columns if c != "ids"]
    print("\n== 新票原始合计前30（至少5笔，尚未进入统一账户） ==")
    print(result.sort_values("新票合计", ascending=False)[public_cols].head(30)
          .round(2).to_string(index=False))
    stable = result[(result["新票"] >= 8) & (result["新票剔3"] > 0)
                    & (result["早期"] > 0) & (result["近期"] > 0)
                    & (result["早期数"] >= 2) & (result["近期数"] >= 2)
                    & (result["年数"] >= 3)].sort_values("新票合计", ascending=False)
    print(f"\n== 通过原始时序/剔三初筛的组合 {len(stable)} 个 ==")
    print(stable[public_cols].head(40).round(2).to_string(index=False))

    print("\n== 初筛候选统一首触终审（相同新票集合只回放一次） ==")
    base_year = base.groupby(base["买入日"].dt.year)["E3%"].sum().reindex(YEARS, fill_value=0)
    seen: set[tuple[str, ...]] = set()
    replayed = 0
    for rec in stable.to_dict("records"):
        ids = rec["ids"]
        if ids in seen:
            continue
        seen.add(ids)
        extra = events.loc[list(ids)].copy()
        extra["候选口诀"] = "R1"
        extra["方案点"] = "R1"
        combined, decisions = execution.first_touch_replay(
            pd.concat([candidates, extra]), touch_map, exact_map)
        year_diff = combined.groupby(combined["买入日"].dt.year)["E3%"].sum().reindex(
            YEARS, fill_value=0).subtract(base_year, fill_value=0)
        removed = base[~base.index.isin(combined.index)]
        added = combined[~combined.index.isin(base.index)]
        actual = combined[combined.get("候选口诀", pd.Series(index=combined.index)).eq("R1")]
        label = (f"{rec['环境']}/{rec['选择']}/开{rec['今开']}/{rec['二板对照']}")
        print(f"\n{label}\n{metric_text(combined)}；净差{combined['E3%'].sum() - base['E3%'].sum():+.2f}"
              f"；R1实际{metric_text(actual)}")
        print("分年差", year_diff.round(2).to_dict())
        print("删旧", [(r["买入日"].date().isoformat(), r["名称"], r["E3%"])
                       for _, r in removed.iterrows()])
        print("新增", [(r["买入日"].date().isoformat(), r["名称"], r["E3%"])
                       for _, r in added.iterrows()])
        replayed += 1
        if replayed >= 20:
            break

    print("\n== 每日最高E3票：当前未成交的高位大肉样本（仅用于找下一组假设） ==")
    day_top = valid.loc[valid.groupby("买入日")["E3%"].idxmax()]
    missed_top = day_top[day_top["N"].ge(3) & ~day_top["event_id"].isin(base.index)]
    cols = ["买入日", "名称", "N", "E3%", "买入开盘%", "高位只数", "二板只数",
            "市场最高板", "同高只数", "high_open_gap_two_max", "high_open_gap_other",
            "b1换手%", "b2换手%", "b3换手%", "链"]
    print(missed_top.sort_values("E3%", ascending=False)[cols].head(40).round(2)
          .to_string(index=False))


if __name__ == "__main__":
    main()
