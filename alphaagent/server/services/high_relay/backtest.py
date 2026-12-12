"""高位接力打板回测引擎:日线口径全量回放 + 物化报告。

口径 = 打板口诀卡八条(源自连板链组合方案 A1~D2 七方案(2026-09-25 定稿,汇总/连板链组合总结.md),v6.11 拆 C3 后八条),
事件构建逐行对齐研究脚本 relay_research.py build_events:
- 事件 = 普通口诀昨日收盘恰好 N 连板(N=2/3);S3 另补建三高位入选的 N>=4 候选,
  今日盘中严格突破+9%时按首个可报价买入(开盘已高于触发价按开盘价);样本自 2020-01 起
- 9:25 先从全部合规候选按今开选前二,未触发名额留现金,不按最终触发名单递补;
  开盘≥9.5% 顶格一律不命中=正常开盘口径
- 收益主算法(E0/锚点口径) = 持有到首次不再涨停日收盘,15 个交易日兜底;
  胜率 = 次日收盘收益≥0(研究「好票」口径:炸板次日涨回=好票,恰平也算);未完不进统计
- 产品卖出纪律(E3,v7.36,实现=exit_rules.e3_exit,与实时记账共用) = 买入日次日起每天
  只看尾盘一眼:封住涨停→继续拿;尾盘封死跌停(收盘=跌停价)=卖不出去,顺延次日尾盘;
  其余情形尾盘(收盘价)卖;15 个交易日兜底。两个提前跑只看连板高度:8 板以上偏弱开(开盘<+3%)
  →竞价直接卖;6 板以上非深开(>-5%)盘中跌破昨收 -8%→立马卖。炸板与封住从次日起同一套判定
- 执行口径 = E0(持有到断板,收盘) vs E3(E0+跌停顺延+两条提前跑)对比;
  链式方案不靠首触时刻选股,首触时刻表只作展示;9:25前二未触发留现金不递补
统计口径: avg_pct=次日收%均值;win=次日收%≥0占比(=研究好票率);bw_pct=持有到断板均值;
bw_median=中位;e3_pct/e3_win=产品卖出纪律口径;锚点数字=研究定稿。
双口径(v6.1):点成绩/锚点/分年=全信号研究口径(信号质量与资金占用无关);
净值曲线/交割单收益汇总/execution=可执行口径——同票 E3 持仓未退时的新信号不成交
(轻仓一票一份+T+1,真实买不进,标「同票持仓重叠」;前笔平仓后的新信号照常打)。
"""

from __future__ import annotations

import math
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
from sqlalchemy import select

from alphaagent.server.db import schema
from alphaagent.server.db.session import get_engine
from alphaagent.server.services.high_relay import (
    contracts, execution, ladder_rule, pair_rule, pool as pool_mod, repository,
)
from alphaagent.server.services.high_relay.exit_rules import ExitDay, e3_exit
from alphaagent.server.services.first_relay.execution import open9_entry, trigger_9pct

REPLAY_START = pd.Timestamp("2023-01-01")   # 报告主统计起点(强市组锚点窗口,不变)
EVENTS_START = pd.Timestamp("2020-01-01")   # 事件回放起点(v7.1 题库扩弱市组:20-22段出K系题)
BARS_START = "2019-06-01"  # 暖机窗口(前波120/h60/ma30 需要的全部历史深度;与研究一致)
MAX_K = 15                 # 前向列深度:n1=入场次日 … n15=兜底出口(研究 15 日口径)


def run_backtest() -> dict[str, object]:
    """全量回放并返回物化 payload(不写库,由调用方持久化)。"""
    E, _bars = build_events()
    return assemble_report(E, _bars)


def assemble_report(E: pd.DataFrame, bars: pd.DataFrame | None = None) -> dict[str, object]:
    """由事件表组装物化报告(service  rebuild 时与题库构建共用同一次回放)。

    只在此处挂「同票持仓重叠」标记(题库构建用原始 E 表,不受影响)。
    bars 传入时附 pose_cases(地基姿态案例K线窗,规则页四宫格图解用,v6.10)。
    v7.1:E 含 2020 起事件(题库弱市组段)——主统计仍过滤回 2023+(强市锚点零漂移),
    弱市组单独出 K 系分口诀 summary(2023+段)+ weak_era(20-22 段合计锚点)。"""
    selection_all = E.attrs.get("candidate_events")
    E.attrs = {}  # attrs中的DataFrame不能随切片流入pd.concat(会比较布尔值而报错)
    if not isinstance(selection_all, pd.DataFrame):
        selection_all = E
    done_all = E[~E["未完"]].copy()
    # 弱市时代段(2020~2022):弱市组定型样本,出 weak_era 锚点;不再进主统计
    weak_era = done_all[done_all["买入日"] < REPLAY_START]
    done = done_all[done_all["买入日"] >= REPLAY_START]
    _mark_overlap(done)

    keys = list(contracts.POINT_KEYS) + ["all", "miss"]

    def subset(key: str) -> pd.DataFrame:
        if key == "all":
            return done[done["方案点"] != "—"]
        if key == "miss":
            # 研究对照=正常开盘(顶格≥9.5不计)未命中池,顶格票剔出
            return done[(done["方案点"] == "—") & done["N"].isin([2, 3])
                        & (done["买入开盘%"] < contracts.TODAY_CAP)]
        return done[done["方案点"] == key]

    frames = {k: subset(k) for k in keys}
    summary = {k: _stats(frames[k]) for k in keys}
    # 弱市组(v7.1):K 系 2023+ 段分口诀 + 合计;弱市时代段(20-22)合计锚点
    for k in list(contracts.WEAK_POINT_KEYS) + ["weak_all"]:
        sel = done["弱口诀"] != "—" if k == "weak_all" else done["弱口诀"] == k
        summary[k] = _stats(done[sel])
    summary["weak_era"] = _stats(weak_era[weak_era["弱口诀"] != "—"])
    coverage = {
        "from": _date_str(done["买入日"].min()) if len(done) else None,
        "to": _date_str(done["买入日"].max()) if len(done) else None,
        "months": int(pd.to_datetime(done["买入日"]).dt.to_period("M").nunique())
        if len(done) else 0,
    }
    payload: dict[str, object] = {
        "rules_version": contracts.HPR_RULES_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "coverage": coverage,
        "caliber": ("日线口径:昨日恰好2/3连板,盘中严格突破+9%按首个可报价买入(开盘高于触发价按开盘价),"
                    "9:25全部合规候选先按今开选前二,未触发名额留现金不递补,开盘≥9.5%顶格不命中;"
                    "E3=买入次日起每天只看尾盘:涨停继续拿、封死跌停卖不出去顺延次日尾盘"
                    "(顺延日同样看这三条)、其余尾盘按收盘价卖;"
                    "提前跑只看连板高度:8板以上偏弱开(开盘<+3%)竞价直接卖,"
                    "6板以上非深开(>-5%)盘中跌破昨收-8%立马卖;"
                    "胜率=次日收盘收益≥0;"
                    "无滑点,日线未复权。池=昨日2/3连板全量(雷达),出手=链式八方案命中(正常开盘口径)。"
                    "双口径(v6.1):点成绩/锚点=全信号研究口径;净值曲线/交割单收益汇总=可执行口径"
                    "(同票持仓未退时的新信号不成交,交割单保留行并标注)。"
                    "C2先手小阳腿(v6.2):首板前日涨1~3%×三板开<7不命中,三开≥7强开链照打。"
                    "A2前10日腿(v6.3):首板前10个交易日涨幅≥10%(近端透支)不命中,阳组专属。"
                    "v7.1:事件回放含2020起(题库弱市组段);主统计2023+;弱市组K系另行"
                    "summary(K*/weak_all=2023+段,weak_era=2020-22定型段);动态口诀组="
                    "近9月两组剔3均值高者整组启用(v7.15)。"
                    "v7.43:同日多候选不再依赖首触时刻,按今开%取前2只等权(各1/2),"
                    "只有1只时满仓;头部成绩=日篮(n=成交天数),分口诀明细=入选票逐笔。"
                    "v7.44:S1只在当日独占时出手,有其它候选时让位,避免半仓稀释更强候选。"
                    "v7.45:全景核对(先放宽看数据再收窄)后四处边界修正——A1平开今开上界6→5.5、"
                    "K4一板平开今开下界0→2、K5二板开上界3→3.25、C3三换手下界3→2.75;均为剔亏或双笔独立正收益。"
                    "v7.46:全释放门槛(主人拍板「更真实」)——任何仓位未完全释放(含尾盘卖出日当天,竞价时"
                    "旧仓仍占用)不开新仓,当日候选标仓位占用;交割单带仓位占用灰行可对账;"
                    "统一账本233→164天/+2784.2→+2090.3,日均11.95→12.75,胜率79.8→80.5,被挡75笔+696.3。"),
        "group4_labels": contracts.GROUP4_LABELS,
        "point_labels": contracts.POINT_LABELS,
        "point_levels": contracts.POINT_LEVELS,
        "summary": summary,
        "yearly": {k: _yearly(frames[k]) for k in keys},
        "monthly": {k: _monthly(frames[k]) for k in keys},
        "curves": {k: _curve(frames[k]) for k in keys},
        "yearly_totals": _yearly_totals(frames["all"]),
        "execution": _execution_caliber(done),
        "anchors": contracts.BACKTEST_ANCHORS,
        "anchor_tolerances": contracts.ANCHOR_TOLERANCES,
        "anchor_check": _anchor_check(summary),
        "case_gates": _case_gates(done_all),
        "avoid_stats": _avoid_stats(done),
        "radar": _radar_stats(done),
    }
    touch_map = repository.load_touch_map()
    payload["ledger_days"] = _ledger_days(frames["all"], touch_map)
    # v7.1:dyn_trades 用全时段(2020 起)——切换历史完整六年;
    # v7.3 月状态也由这份轻表派生(单一数据源,构建一次共用)
    dyn_trades = _dyn_trades(done_all)
    payload["dyn_trades"] = dyn_trades
    payload["weak_point_labels"] = contracts.WEAK_POINT_LABELS
    # v7.2 弱市时代段(20-22)分条+分年——回测卡主数字换时代成绩,2023+ 段降为参考小字
    weak_era_hit = weak_era[weak_era["弱口诀"] != "—"]
    payload["weak_era_by_point"] = {
        **{k: _stats(weak_era_hit[weak_era_hit["弱口诀"] == k])
           for k in contracts.WEAK_POINT_KEYS},
        "all": summary["weak_era"],
    }
    payload["weak_era_yearly"] = _yearly(weak_era_hit)

    # v7.3 动态组模拟(实盘口径):月状态=物化单一事实源(contracts.dyn_month_states,
    # 题库/交割单/koujue 共用);按月过滤出手笔——weak月=K系/strong月=八条/
    # both月=两组任一;对照=全开(两组并集全时段)
    data_end = (bars["trade_date"].max() if bars is not None and len(bars)
                else E["买入日"].max())
    through_month = pd.Timestamp(data_end).strftime("%Y-%m") if pd.notna(data_end) else None
    month_states = contracts.dyn_month_states(dyn_trades, through_month=through_month)
    payload["dyn_month_states"] = month_states
    # v7.47 所有口诀只负责产生9:25候选;先按今开选前二,再等待+9%触发。
    # 未触发名额留现金,不按最终触发名单递补;任何旧仓未释放时整篮不开。
    original_hits = done_all[(done_all["方案点"] != "—")
                             | (done_all["弱口诀"] != "—")].copy()

    def _dyn_take(row) -> str:
        st = contracts.dyn_state_at(month_states, str(row["月"]))
        wk = str(row["弱口诀"]) if row["弱口诀"] == row["弱口诀"] else "—"
        return contracts.dyn_take_point(st, str(row["方案点"]), wk, row.get("方案子项"))

    take = selection_all.apply(_dyn_take, axis=1)
    _avoid_mask = selection_all["回避"].fillna(False).astype(bool)
    take = take.where(~_avoid_mask, "")
    if "S1候选" not in selection_all.columns:
        selection_all["S1候选"] = False
    if "S3候选" not in selection_all.columns:
        selection_all["S3候选"] = False
    s1_hit = selection_all["S1候选"].fillna(False).astype(bool)
    s3_hit = selection_all["S3候选"].fillna(False).astype(bool)
    special_points = pd.Series("", index=selection_all.index, dtype=str)
    special_points.loc[s3_hit] = ladder_rule.TRIPLE_POINT
    special_points.loc[s1_hit] = pair_rule.PAIR_POINT  # 同票双奇兵保留S1归属，零历史漂移
    special_mask = special_points.ne("") & ~_avoid_mask
    special_points = special_points.where(~_avoid_mask, "")

    def _candidate_frame(mask: pd.Series, points: pd.Series) -> pd.DataFrame:
        frame = selection_all[mask].copy()
        frame["方案点"] = points[mask]
        return frame

    combined_points = take.where(take != "", special_points)
    combined_candidates = _candidate_frame((take != "") | special_mask, combined_points)
    # v7.47 成交模型:输入含未触发的完整9:25候选,先按今开选前二;
    # 只有真正突破+9%的入选票才成交,未触发名额留现金,杜绝事后补位。
    executed, decisions = execution.basket_replay(
        combined_candidates, sole_only_points={"S1"})
    base_candidates = _candidate_frame(take != "", take)
    base, _ = execution.basket_replay(
        base_candidates, sole_only_points={"S1"})
    # 旧版同票去重账本仅作回归审计,不参与新成绩计算或独立展示。
    legacy = base_candidates.copy()
    _mark_overlap(legacy)
    legacy = legacy[~legacy["同票持仓重叠"]]
    summary["dyn_legacy"] = _stats(legacy)
    payload["dyn_legacy_totals"] = _yearly_totals(legacy)
    summary["dyn_without_qibing"] = _basket_stats(base)
    summary["dyn_sim"] = _basket_stats(executed)

    # 历史票与主成绩读取同一次篮子选择;同票持仓中只标 holding,
    # 未入选标 not_selected,不再有“首触顺序不明不成交”。
    actual_by_event = {idx: str(row["方案点"]) for idx, row in executed.iterrows()}
    selected_weight = {idx: float(row["weight"]) for idx, row in executed.iterrows()}
    skip_states = {execution.SKIPPED_HOLDING}
    original_hits["_执行状态"] = [
        decisions.get(idx) if take.loc[idx] else None for idx in original_hits.index
    ]
    special_hit_frames = []
    for point, hit_mask in ((pair_rule.PAIR_POINT, s1_hit), (ladder_rule.TRIPLE_POINT, s3_hit)):
        special = done_all[hit_mask.reindex(done_all.index, fill_value=False)].copy()
        special["方案点"] = point
        special["方案子项"] = ""
        special["弱口诀"] = "—"
        special["弱子项"] = ""
        special["_执行状态"] = [decisions.get(idx) for idx in special.index]
        special_hit_frames.append(special)
    hit_frames = []
    for frame in (original_hits, *special_hit_frames):
        frame["_实际口诀"] = [actual_by_event.get(idx) for idx in frame.index]
        frame["_入篮"] = [status == execution.ENTERED for status in frame["_执行状态"]]
        frame["_权重"] = [selected_weight.get(idx) for idx in frame.index]
        frame["同票持仓重叠"] = [status in skip_states for status in frame["_执行状态"]]
        hit_frames.append(frame)
    hit_frame = pd.concat(hit_frames, ignore_index=True)
    payload["koujue_trades"] = _koujue_trades(hit_frame, month_states)
    payload["stat_rows"] = _stat_rows(payload["koujue_trades"])

    # 全开对照也走同一触板竞争器,只取消强弱月组过滤,不另建收益口径。
    weak_all = selection_all["弱口诀"].fillna("—").astype(str)
    open_points = weak_all.where(weak_all != "—", selection_all["方案点"].astype(str))
    open_points = open_points.where(open_points != "—", "").where(~_avoid_mask, "")
    open_combined_points = open_points.where(open_points != "", special_points)
    open_candidates = _candidate_frame((open_points != "") | special_mask, open_combined_points)
    open_combined, _ = execution.basket_replay(
        open_candidates, sole_only_points={"S1"})
    daily_executed = _basket_daily(executed)
    daily_base = _basket_daily(base)
    daily_open = _basket_daily(open_combined)
    summary["dyn_open_all"] = _basket_stats(open_combined)
    payload["dyn_sim_yearly"] = _yearly(daily_executed)
    payload["dyn_sim_totals"] = _yearly_totals(daily_executed)
    payload["dyn_without_qibing_yearly"] = _yearly(daily_base)
    payload["dyn_without_qibing_totals"] = _yearly_totals(daily_base)
    payload["dyn_open_yearly"] = _yearly(daily_open)
    # 分口诀表=入选票逐笔(一次一只票,n=票数);头部 dyn 行=日篮组合(n=成交天数)
    payload["dyn_point_yearly"] = {pk: _yearly(g_) for pk, g_ in executed.groupby("方案点")}
    payload["dyn_point_monthly"] = {pk: _monthly(g_) for pk, g_ in executed.groupby("方案点")}
    payload["dyn_point_totals"] = {pk: _stats(g_) for pk, g_ in executed.groupby("方案点")}
    payload["dyn_point_monthly"]["all"] = _monthly(daily_executed)
    payload["ref_point_yearly"] = {
        **{pk: _yearly(done_all[done_all["方案点"] == pk]) for pk in contracts.POINT_KEYS},
        **{k: _yearly(done_all[done_all["弱口诀"] == k]) for k in contracts.WEAK_POINT_KEYS},
    }
    # v7.46 交割单带"仓位占用"参考行:被全释放门槛挡掉的候选也按日显示
    # (overlap=True 灰行、weight=None、不进日篮收益),与成交行同源可对账。
    blocked_idx = [idx for idx, s in decisions.items() if s == execution.SKIPPED_CAPITAL]
    blocked = combined_candidates.loc[blocked_idx].copy() if blocked_idx \
        else combined_candidates.iloc[0:0].copy()
    blocked["weight"] = np.nan
    blocked["同票持仓重叠"] = True
    payload["dyn_ledger_days"] = _ledger_days(
        pd.concat([executed, blocked], ignore_index=False), touch_map)
    touch_days = sorted({day for _, day in touch_map})
    payload["execution_coverage"] = {
        "mode": "basket_top2_all_release",
        "candidate_n": int(len(combined_candidates)),
        "selected_trades": int(len(executed)),
        "selected_days": int(executed["买入日"].nunique()) if len(executed) else 0,
        "max_per_day": int(execution.BASKET_MAX),
        "skipped_capital": sum(s == execution.SKIPPED_CAPITAL for s in decisions.values()),
        "skipped_sole_only": sum(s == execution.SKIPPED_SOLE_ONLY for s in decisions.values()),
        "not_selected": sum(s == execution.SKIPPED_NOT_SELECTED for s in decisions.values()),
        "touch_from": touch_days[0].isoformat() if touch_days else None,
        "touch_to": touch_days[-1].isoformat() if touch_days else None,
        "note": "9:25全部合规候选按今开%取前2只固定仓位(只有1只候选时满仓),严格突破+9%才成交;未触发名额留现金不递补;S1只在独占日出手;任何仓位未完全释放不开新仓",
    }
    if bars is not None:
        payload["pose_cases"] = _pose_cases(E, bars)
    return payload


def _dyn_trades(done: pd.DataFrame) -> list[dict[str, object]]:
    """动态口诀组逐笔轻表(v7.0「近一年哪组赚得多就用哪组」的数据底座)。

    每笔 {m:月, g:组(weak/strong), p:口诀编号, r:E3%};组归属——弱市组(K系)优先,
    双命中的票归弱市组(研究 v5 口径,窄格先拿);强市组=方案点命中且非 K 系。
    get_current_koujue 按此表滚动汇总近窗两组成绩与切换判断,数字永远动态。"""
    out: list[dict[str, object]] = []
    for _, r in done.iterrows():
        # v7.34 高价锁仓回避行不进成交模拟(可执行口径:命中也不买)。
        if bool(r.get("回避")):
            continue
        e3 = r.get("E3%")
        if e3 is None or e3 != e3:
            continue
        wk = str(r.get("弱口诀") or "—")
        pt = str(r.get("方案点") or "—")
        exit_day = _text(r.get("E3退出日"))
        exit_month = exit_day[:7] if exit_day else None
        if wk != "—":
            item = {"m": str(r["月"]), "g": "weak", "p": wk,
                    "r": round(float(e3), 2)}
            if exit_month:
                item["x"] = exit_month
            out.append(item)
        elif pt != "—":
            item = {"m": str(r["月"]), "g": "strong", "p": pt,
                    "s": str(r.get("方案子项") or ""), "r": round(float(e3), 2)}
            if exit_month:
                item["x"] = exit_month
            out.append(item)
    return out


def _koujue_trades(done: pd.DataFrame,
                   month_states: dict[str, str]) -> list[dict[str, object]]:
    """规则页「点口诀看历史票」逐笔明细(v7.24)。

    每笔命中输出一行;双命中(弱口诀+强方案点)= 两条行,便于按口诀分别排查。
    字段:d 买入日 / m 月 / code,name / g 组(weak/strong)/ p 口诀 / s 子项 /
    g4 四组 / n 板数 / ep 买价 / ap 今开% / sealed 封住 / hold 持有板数 /
    xd,xp,xr 退出日/价/原因 / r E3% / ov 同票重叠 / st 当月动态组状态 /
    tk 该口诀当月是否成交 / tp 实际成交口诀 / b1o,b2o,b3o 板链开盘% /
    b1t,b2t,b3t 板链换手% / fc 地基涨跌% / fp 地基姿态 / dh 距60日新高% /
    ch 板型链。tk=false 的命中=当月未启用该组,保留为研究参考。
    """
    out: list[dict[str, object]] = []
    for _, r in done.iterrows():
        e3 = r.get("E3%")
        if e3 is None or pd.isna(e3):
            continue
        month = str(r["月"])
        state = contracts.dyn_state_at(month_states, month)
        weak_no = _text(r.get("弱口诀")) or "—"
        strong_no = _text(r.get("方案点")) or "—"
        sub = _text(r.get("方案子项")) or ""
        weak_sub = _text(r.get("弱子项")) or sub
        eligible_take = contracts.dyn_take_point(state, strong_no, weak_no, sub)
        # 同票可能同时命中S1与原口诀;实际成交归属以统一篮子选择结果为准。
        in_basket = r.get("_入篮")
        # 旧测试/旧物化帧没有 _入篮 列,按旧语义视为已成交;生产 hit_frame 必带该列。
        selected = bool(in_basket) if in_basket is not None else True
        weight = _sr(r.get("_权重"), 2) if selected else None
        take = _text(r.get("_实际口诀")) or eligible_take
        # v7.34 高价锁仓回避行=命中也不买:tk 恒 false(面板保留可考,不计成交)。
        avoid_hit = bool(r.get("回避"))
        base: dict[str, object] = {
            "d": _date_str(r["买入日"]), "m": month,
            "code": str(r["代码"]), "name": str(r["名称"]),
            "g4": str(r["四组"]), "n": int(r["N"]),
            "ep": _sr(r["买价"], 3), "ap": _sr(r["买入开盘%"], 2),
            "sealed": bool(r["封住"]),
            "hold": int(r["持有天数"]) if pd.notna(r["持有天数"]) else 0,
            "xd": _text(r.get("E3退出日")), "xp": _sr(r.get("E3退出价"), 3),
            "xr": _text(r.get("E3原因")), "r": _sr(r["E3%"], 2),
            "ov": bool(r["同票持仓重叠"]), "st": state,
            "sel": selected, "w": weight,
            "skip": _text(r.get("_执行状态")),
            "b1o": _sr(r.get("b1开盘%"), 2), "b2o": _sr(r.get("b2开盘%"), 2),
            "b3o": _sr(r.get("b3开盘%"), 2),
            "b1t": _sr(r.get("b1换手%"), 2), "b2t": _sr(r.get("b2换手%"), 2),
            "b3t": _sr(r.get("b3换手%"), 2),
            "fc": _sr(r.get("地基涨跌%"), 2), "fp": _text(r.get("地基姿态")),
            "dh": _sr(r.get("距60日新高%"), 2), "ch": _text(r.get("链")),
        }
        if weak_no != "—":
            out.append({**base, "s": weak_sub, "g": "weak", "p": weak_no,
                        "tk": selected and take == weak_no and not base["ov"] and not avoid_hit,
                        "tp": take or None})
        if strong_no != "—":
            out.append({**base, "s": sub, "g": "strong", "p": strong_no,
                        "tk": selected and take == strong_no and not base["ov"] and not avoid_hit,
                        "tp": take or None})
    out.sort(key=lambda t: str(t.get("d") or ""), reverse=True)
    return out


def _pose_cases(E: pd.DataFrame, bars: pd.DataFrame) -> list[dict[str, object]]:
    """地基姿态四案例的K线窗(地基日前12根~决策日,含ma20线与地基日序号)。

    规则说明页四宫格渲染用(v6.10,主人2026-10-05:示意图须真实案例票K线,
    放大到能看清地基日K线与20日线的距离)。"""
    out: list[dict[str, object]] = []
    for case in contracts.FOUNDATION_POSE_CASES:
        d = pd.Timestamp(case["date"])
        row = E[(E["名称"].str.replace(" ", "", regex=False) == case["name"])
                & (E["买入日"] == d)]
        if not len(row):
            continue
        r = row.iloc[0]
        i = int(r["_bar_i"])
        f = i - 1 - int(r["N"])              # 地基日
        w0 = max(0, f - 12)
        sub = bars.iloc[w0:i + 1]
        sub = sub[sub["vt_symbol"] == str(r["代码"])]
        kline = [{
            "time": pd.Timestamp(b["trade_date"]).date().isoformat(),
            "open": float(b["open_price"]), "high": float(b["high_price"]),
            "low": float(b["low_price"]), "close": float(b["close_price"]),
            "ma20": (float(b["ma20"]) if b["ma20"] == b["ma20"] else None),
        } for _, b in sub.iterrows()]
        out.append({**case, "code": str(r["代码"]), "kline": kline,
                    "foundation_idx": int(f - w0), "e3": float(r["E3%"])})
    return out


# ── 事件池构建(买入日 D 行;静态字段由 pool.static_fields 按行算) ──

def build_events() -> tuple[pd.DataFrame, pd.DataFrame]:
    """全量事件回放;返回 (事件表E, 派生+前向列后的全量日线bars)。

    bars 一并返回供答题题库构建切K线窗口(同一进程复用,避免二次全量加载)。
    """
    engine = get_engine()
    universe = pool_mod.load_universe(engine)
    name_map = universe.set_index("vt_symbol")["name"].to_dict()

    bars = pd.read_sql(
        select(schema.stock_daily_bars.c.vt_symbol,
               schema.stock_daily_bars.c.trade_date,
               schema.stock_daily_bars.c.open_price,
               schema.stock_daily_bars.c.high_price,
               schema.stock_daily_bars.c.low_price,
               schema.stock_daily_bars.c.close_price,
               schema.stock_daily_bars.c.volume,
               schema.stock_daily_bars.c.turnover_rate)
        .where(schema.stock_daily_bars.c.trade_date >= date.fromisoformat(BARS_START)),
        engine, parse_dates=["trade_date"])
    bars = bars[bars["vt_symbol"].isin(set(universe["vt_symbol"]))].copy()
    bars = pool_mod.derive_daily(bars)
    pair_leaders = pair_rule.board3_pair_leaders(bars)
    triple_candidates = ladder_rule.triple_candidates(bars, start=EVENTS_START)
    # S3 只为盘前入选的高位票补建四板及以上事件，不把全量高位雷达混进原锚点。
    triple_event_mask = np.zeros(len(bars), dtype=bool)
    day_positions = bars.groupby("trade_date", sort=False).indices
    for code, day in triple_candidates:
        positions = day_positions.get(day)
        if positions is None:
            continue
        codes = bars["vt_symbol"].iloc[positions].to_numpy()
        matched = positions[codes == code]
        if len(matched):
            triple_event_mask[int(matched[0])] = True
    g = bars.groupby("sid", sort=False)
    for k in range(1, MAX_K + 1):
        bars[f"n{k}_close"] = g["close_price"].shift(-k)
        bars[f"n{k}_open"] = g["open_price"].shift(-k)
        bars[f"n{k}_high"] = g["high_price"].shift(-k)
        bars[f"n{k}_low"] = g["low_price"].shift(-k)
        bars[f"n{k}_is_lim"] = g["is_lim"].shift(-k)
        bars[f"n{k}_is_dnlim"] = g["is_dnlim"].shift(-k)
        bars[f"n{k}_open_dnlim"] = g["open_dnlim"].shift(-k)

    # 决策事件保留全部二/三接及S3候选(含未触发),供9:25日篮先选前二;
    # 返回给研究/题库的E稍后只保留真正突破+9%的事件,杜绝事后按触板名单补位。
    ev_mask = ((bars["streak_prev"].isin([2, 3]) | triple_event_mask)
               & (bars["trade_date"] >= EVENTS_START) & (~bars["one_word"]))
    ev = bars[ev_mask]
    ctx = pool_mod.make_ctx(bars)

    cols = {c: bars[c].to_numpy() for c in
            ["close_price", "open_price", "prev_close", "limit_price", "is_lim",
             "turnover_rate", "vol_rel5", "mkt_lim", "mkt_prev", "trade_date"]}
    rows: list[dict[str, object]] = []
    for i in ev.index.to_numpy():
        i = int(i)
        i_last = i - 1
        n_board = int(bars["streak"].iat[i_last])
        if n_board not in (2, 3) and not triple_event_mask[i]:
            continue
        rec = pool_mod.static_fields(ctx, i_last, n_board)
        if rec is None:
            continue
        yang = bool(rec["foundation_yang"])
        group4 = ((("二接三" if n_board == 2 else "三接四") if n_board in (2, 3)
                   else f"{n_board}接{n_board + 1}") + ("阳" if yang else "阴"))
        buy_open = round((float(cols["open_price"][i])
                          / float(cols["prev_close"][i]) - 1) * 100, 2)
        prev_close = float(cols["prev_close"][i])
        open_price = float(cols["open_price"][i])
        high_price = float(bars["high_price"].iat[i])
        limit_price = round(float(cols["limit_price"][i]), 2)
        trigger_price = trigger_9pct(prev_close)
        potential_buy = (round(max(open_price, trigger_price), 2)
                         if open_price < limit_price - 1e-9 else np.nan)
        entry_value = open9_entry(open_price, high_price, prev_close)
        buy = round(float(entry_value), 2) if entry_value is not None else np.nan
        code = str(bars["vt_symbol"].iat[i])
        td = pd.Timestamp(cols["trade_date"][i])
        triple = triple_candidates.get((code, td))
        scheme = pool_mod.tag_scheme(
            group4, rec.get("b1_open"), rec.get("b2_open"),
            rec.get("b3_open"), auction_pct=buy_open, b2_turn=rec.get("b2_turn"),
            b3_turn=rec.get("b3_turn"), foundation_chg=rec.get("foundation_chg"),
            pre10_pct=rec.get("pre10_pct"),
            foundation_pose=rec.get("foundation_pose"),
            dist_ma10=rec.get("dist_ma10"),
            anchor_pos=rec.get("anchor_pos"), anchor_dist=rec.get("anchor_dist"),
            b1_f_turn_ratio=rec.get("b1_f_turn_ratio"))
        point = str(scheme["no"]) if scheme else "—"
        point_sub = str(scheme.get("sub") or "") if scheme else ""
        weak = pool_mod.tag_weak(
            group4, rec.get("b1_open"), rec.get("b2_open"),
            rec.get("b3_open"), auction_pct=buy_open, b1_turn=rec.get("b1_turn"),
            b2_turn=rec.get("b2_turn"), b3_turn=rec.get("b3_turn"),
            foundation_chg=rec.get("foundation_chg"),
            prev_wave60=rec.get("prev_wave60"), dist_h60=rec.get("dist_h60"),
            b1_type=rec.get("b1_type"), b2_type=rec.get("b2_type"),
            b3_type=rec.get("b3_type"), dist_ma10=rec.get("dist_ma10"),
            buy_price=potential_buy, b1_f_turn_ratio=rec.get("b1_f_turn_ratio"))
        avoid = pool_mod.static_avoid(point, group4, rec.get("b1_open"),
                                      rec.get("b2_open"), rec.get("pre3_pct"),
                                      buy_price=potential_buy, n_board=n_board,
                                      b2_turn=rec.get("b2_turn"),
                                      b3_turn=rec.get("b3_turn"))
        if triple is not None and not avoid and n_board == 3:
            avoid = pool_mod.static_avoid(
                ladder_rule.TRIPLE_POINT, group4, rec.get("b1_open"), rec.get("b2_open"),
                rec.get("pre3_pct"), buy_price=potential_buy, n_board=n_board,
                b2_turn=rec.get("b2_turn"), b3_turn=rec.get("b3_turn"))
        pair = pair_leaders.get(pd.Timestamp(cols["trade_date"][i_last])) if n_board == 3 else None
        d1_candidate = bool(pair and pair["vt_symbol"] == code
                            and pair_rule.pair_open_ok(buy_open))
        sealed = bool(cols["is_lim"][i])
        n1c = bars["n1_close"].iat[i]
        n1o = bars["n1_open"].iat[i]
        # E0 持有到断板: 次日(T+1)起首个不再涨停日收盘卖,15 日兜底
        triggered = buy == buy
        exit_e0, hold_days = np.nan, None
        for k in range(1, MAX_K + 1):
            if not triggered:
                break
            v = bars[f"n{k}_is_lim"].iat[i]
            c = bars[f"n{k}_close"].iat[i]
            if c != c:
                break
            if not bool(v):
                exit_e0, hold_days = c, k
                break
        if triggered and exit_e0 != exit_e0 and bars[f"n{MAX_K}_close"].iat[i] == bars[f"n{MAX_K}_close"].iat[i]:
            exit_e0, hold_days = bars[f"n{MAX_K}_close"].iat[i], MAX_K
        unfinished_e0 = exit_e0 != exit_e0
        # E3 产品卖出纪律(exit_rules.e3_exit 唯一实现,与 eod_finalize 共用):
        # 买入日次日起每天只看尾盘——涨停继续拿/封死跌停卖不出去顺延次日尾盘/其余收盘卖;
        # 8 板以上偏弱开竞价卖、6 板以上非深开盘中破昨收 -8% 立马卖(只看连板高度)。
        exit_days: list[ExitDay] = []
        for k in range(1, MAX_K + 1):
            if not triggered:
                break
            kc = bars[f"n{k}_close"].iat[i]
            if kc != kc:
                break
            prev_c = (float(cols["close_price"][i]) if k == 1
                      else float(bars[f"n{k - 1}_close"].iat[i]))
            exit_days.append(ExitDay(
                open=float(bars[f"n{k}_open"].iat[i]), low=float(bars[f"n{k}_low"].iat[i]),
                close=float(kc), prev_close=prev_c,
                limit_up=bool(bars[f"n{k}_is_lim"].iat[i]),
                limit_down=bool(bars[f"n{k}_is_dnlim"].iat[i]),
                open_at_limit_down=bool(bars[f"n{k}_open_dnlim"].iat[i])))
        e3 = e3_exit(sealed, n_board, exit_days) if triggered else None
        if e3 is None or e3.unfinished:
            exit_e3, e3_date, e3_reason = np.nan, None, None
        else:
            exit_e3 = float(e3.price)
            e3_date = i + int(e3.offset)
            e3_reason = e3.reason
        unfinished = pd.isna(exit_e3) or e3_date is None
        e3_exit_date = None
        if not unfinished and e3_date is not None:
            e3_exit_date = pd.Timestamp(bars["trade_date"].iat[e3_date]).date().isoformat()
        if not triggered:
            # 未突破+9%:仍是9:25候选,但没有买价/收益,不进研究和题库成交事件。
            unfinished = unfinished_e0 = True
            exit_e0 = exit_e3 = np.nan
            hold_days = None
            e3_date = e3_reason = e3_exit_date = None
        rows.append({
            "_bar_i": i,  # 决策日在 bars 中的行号(答题题库切K线窗口用;报告不读)
            "_触发": triggered,
            "代码": code,
            "名称": str(name_map.get(code) or ""),
            "买入日": td,
            "组": ("二接三" if n_board == 2 else "三接四" if n_board == 3
                   else f"{n_board}接{n_board + 1}"),
            "四组": group4,
            "N": n_board,
            "阴阳": "阳" if yang else "阴",
            "方案点": point,
            "方案子项": point_sub,
            "买入方式": "严格突破+9%买入",
            "弱口诀": str(weak["no"]) if weak else "—",
            "弱子项": str(weak.get("sub") or "") if weak else "",
            "回避": avoid,
            "买价": buy,
            "涨停价": limit_price,
            "买入开盘%": buy_open,
            "封住": sealed,
            "次日开%": round((n1o / buy - 1) * 100, 2) if n1o == n1o else np.nan,
            "次日收%": round((n1c / buy - 1) * 100, 2) if n1c == n1c else np.nan,
            "持有到断板%": round((exit_e0 / buy - 1) * 100, 2) if not unfinished_e0 else np.nan,
            "E3%": round((exit_e3 / buy - 1) * 100, 2) if not unfinished else np.nan,
            "E3退出日": e3_exit_date,
            "E3退出价": round(float(exit_e3), 3) if not unfinished else None,
            "E3原因": e3_reason if not unfinished else None,
            "_e3_exit_i": e3_date,  # E3 退出日在 bars 中的行号(答题切K线窗/持有天数用)
            "持有天数": hold_days,
            "未完": unfinished,
            "地基涨跌%": rec["foundation_chg"],
            "距60日新高%": rec["dist_h60"],
            "均线": rec["ma_state"],
            "距MA10%": rec["dist_ma10"],
            "前板高度": rec["prior_height"],
            "前波60日最高板": rec["prev_wave60"],
            "前波120日最高板": rec["prev_wave120"],
            "链": rec["chain"],
            "b1板型": rec.get("b1_type"),
            "b2板型": rec.get("b2_type"),
            "b3板型": rec.get("b3_type"),
            "b1开盘%": rec.get("b1_open"),
            "b2开盘%": rec.get("b2_open"),
            "b3开盘%": rec.get("b3_open"),
            "b1换手%": rec.get("b1_turn"),
            "b2换手%": rec.get("b2_turn"),
            "b3换手%": rec.get("b3_turn"),
            "前20日涨幅%": rec.get("pre20_pct"),
            "前10日涨幅%": rec.get("pre10_pct"),
            "地基距MA20%": rec.get("foundation_ma20_gap"),
            "地基姿态": rec.get("foundation_pose"),   # v6.10 B2/B3判定字段(站线上/骑线/贴线/掉线下)
            "锚位%": rec.get("anchor_pos"),      # 地基收盘距前20日最近涨停高点(v6.8 C2腿)
            "锚距": rec.get("anchor_dist"),
            "换手梯度": rec["turn_grad"],
            "一板/地基换手": rec.get("b1_f_turn_ratio"),
            "昨日涨停家数": int(cols["mkt_prev"][i]) if cols["mkt_prev"][i] == cols["mkt_prev"][i] else None,
            "S1候选": d1_candidate,
            "S1一板换手": pair["b1_turn"] if d1_candidate and pair else None,
            "S1对手一板换手": pair["other_b1_turn"] if d1_candidate and pair else None,
            "S3候选": triple is not None,
            "S3一板换手": triple["b1_turn"] if triple else None,
            "S3二板均开": round(float(triple["two_open_mean"]), 4) if triple else None,
        })
    events = pd.DataFrame(rows)
    if events.empty:
        events = pd.DataFrame({"买入日": pd.Series(dtype="datetime64[ns]"),
                               "E3%": pd.Series(dtype="float64"),
                               "次日收%": pd.Series(dtype="float64"),
                               "_触发": pd.Series(dtype="bool")})
    events["月"] = events["买入日"].dt.strftime("%Y-%m")
    events["年"] = events["买入日"].dt.strftime("%Y")
    events["胜"] = events["次日收%"] > 0
    E = events[events["_触发"].fillna(False)].copy()
    # 完整候选只随 attrs 供 assemble_report 做9:25选篮;外部研究/题库仍拿触发事件表。
    E.attrs["candidate_events"] = events
    return E, bars


# ── 统计与物化 ──

def _mark_overlap(done: pd.DataFrame) -> None:
    """同票持仓重叠标记(可执行口径,v6.1):命中票按买入日顺序模拟「轻仓一票一份」——
    前一笔(同票,E3 口径)未退出时出现的新信号真实买不进(T+1 当天卖不了+仓位占用),
    标记不成交;未成交笔不占用仓位(占用以最近一笔已成交的退出日为准)。
    典型形态=二接三命中封住持有中,次日三接四延续信号(哈药 07-15 类)。
    研究口径统计(点成绩/锚点/分年)不读此列,零漂移。"""
    done["同票持仓重叠"] = False
    last_exit: dict[str, pd.Timestamp] = {}
    hit = done[done["方案点"] != "—"]
    for idx, r in hit.sort_values(["代码", "买入日"]).iterrows():
        code = str(r["代码"])
        exit_day = r["E3退出日"]
        le = last_exit.get(code)
        if le is not None and le >= pd.Timestamp(r["买入日"]):
            done.at[idx, "同票持仓重叠"] = True  # 持仓中,未加仓
        elif exit_day is not None and exit_day == exit_day:
            last_exit[code] = pd.Timestamp(str(exit_day))


def _stat_rows(trades: list[dict[str, object]]) -> dict[str, dict[str, object]]:
    """本口诀成交成绩(点+分支两级,全时段),供规则页/题库原样展示。

    tk=true 且无持仓重叠才计,与动态组合和交割单汇总同口径。
    """
    buckets: dict[str, list[float]] = {}
    for t in trades:
        r = t.get("r")
        if not t.get("tk") or t.get("ov") or r is None:
            continue
        point = str(t["p"])
        sub = str(t.get("s") or "")
        keys = [point, f"{point}|{sub}"] if sub else [point]
        for key in keys:
            buckets.setdefault(key, []).append(float(r))
    out: dict[str, dict[str, object]] = {}
    for key, vals in buckets.items():
        n = len(vals)
        out[key] = {"n": n,
                    "win": round(sum(1 for v in vals if v > 0) / n, 4),
                    "mean": round(sum(vals) / n, 4)}
    return out


def _stats(e: pd.DataFrame) -> dict[str, object]:
    if not len(e):
        return {"n": 0}
    d1 = e["次日收%"].dropna()
    bw = e["持有到断板%"].dropna()
    e3 = e["E3%"].dropna()
    return {
        "n": int(len(e)),
        "seal": round(float(e["封住"].mean()), 3),
        "avg_pct": round(float(d1.mean()), 2) if len(d1) else None,
        "win": round(float((d1 >= 0).mean()), 3) if len(d1) else None,
        "bw_pct": round(float(bw.mean()), 2) if len(bw) else None,
        "bw_median": round(float(bw.median()), 2) if len(bw) else None,
        "bw_win": round(float((bw > 0).mean()), 3) if len(bw) else None,
        "e3_pct": round(float(e3.mean()), 2) if len(e3) else None,
        "e3_win": round(float((e3 > 0).mean()), 3) if len(e3) else None,
    }


def _basket_daily(executed: pd.DataFrame) -> pd.DataFrame:
    """把当日实际触发的票折成一行日篮;未触发的入选名额留现金,权重不归一。

    头部成绩/分年/月度/净值曲线读这份日篮:日收益=Σ(9:25既定仓位×E3%),
    n=有实际成交的天数;分口诀明细仍读入选票逐笔。
    """
    if not len(executed):
        return executed.copy()
    rows: list[pd.Series] = []
    for _, g_ in executed.groupby("买入日", sort=True):
        weights = pd.to_numeric(g_.get("weight"), errors="coerce")
        if weights is None or weights.isna().all():
            weights = pd.Series(1.0 / len(g_), index=g_.index)  # 旧测试/旧物化=全部触发
        weights = weights.fillna(0.0)
        row = g_.iloc[0].copy()
        for column in ("E3%", "次日收%", "持有到断板%", "封住"):
            if column not in g_.columns:
                continue
            values = pd.to_numeric(g_[column], errors="coerce")
            mask = values.notna()
            if not bool(mask.any()):
                row[column] = np.nan
                continue
            row[column] = float((values[mask] * weights[mask]).sum())
        points = sorted({str(v) for v in g_["方案点"] if str(v) != "—"})
        row["方案点"] = "+".join(points) if points else "—"
        row["代码"] = "+".join(str(v) for v in g_["代码"])
        row["weight"] = 1.0
        row["同票持仓重叠"] = False
        rows.append(row)
    return pd.DataFrame(rows)


def _basket_stats(executed: pd.DataFrame) -> dict[str, object]:
    """日篮口径汇总:n=成交天数,胜率/均值按日篮收益算。"""
    return _stats(_basket_daily(executed))


def _yearly(e: pd.DataFrame) -> list[dict[str, object]]:
    if not len(e):
        return []
    return [{"year": y, **_stats(g_)} for y, g_ in e.groupby("年")]


def _monthly(e: pd.DataFrame) -> list[dict[str, object]]:
    if not len(e):
        return []
    return [{"month": m, **_stats(g_)} for m, g_ in e.groupby("月")]


def _curve(e: pd.DataFrame) -> list[dict[str, object]]:
    """逐笔等权累计收益曲线(每笔固定 1 单位,按入场日汇总后累加,不复利;v6.5 起=E3
    卖出纪律口径)。可执行口径(v6.1):同票持仓重叠笔不成交,不进曲线。"""
    e = e[~e["同票持仓重叠"].astype(bool)]
    if not len(e):
        return []
    daily = e.dropna(subset=["E3%"]).groupby(e["买入日"].dt.date)["E3%"].sum().sort_index()
    cum = daily.cumsum()
    return [{"date": d.isoformat(), "cum_pct": round(float(v), 2)} for d, v in cum.items()]


def _yearly_totals(e: pd.DataFrame) -> list[dict[str, object]]:
    """方案合计的一年总收益(单笔平均/年累计等权/年复利理论上限;v6.5 起=E3卖出
    纪律口径=实盘预期,不再用E0研究口径)。"""
    if not len(e):
        return []
    out = []
    for y, g_ in e.groupby("年"):
        r = g_["E3%"].dropna()
        out.append({"year": y, "n": int(len(g_)),
                    "avg_pct": round(float(r.mean()), 2) if len(r) else None,
                    "sum_pct": round(float(r.sum()), 1),
                    "compound_pct": round(float(((1 + r / 100).prod() - 1) * 100), 1)
                    if len(r) else None})
    return out


def _execution_caliber(done: pd.DataFrame) -> dict[str, object]:
    """执行口径:E0(持有到断板) vs E3(炸板当日走/封住→E0)对比(链式方案无首刻过滤);
    v6.1 增可执行口径对照(同票持仓重叠笔不成交)。"""
    hit = done[done["方案点"] != "—"].copy()
    if not len(hit):
        return {"caliber": "无命中样本", "subsets": []}
    exe = hit[~hit["同票持仓重叠"].astype(bool)]

    def row(name: str, s: pd.DataFrame) -> dict[str, object]:
        e0 = s["持有到断板%"].dropna()
        e3 = s["E3%"].dropna()
        yearly = [{"year": y, "n": int(len(g_)),
                   "e3_pct": round(float(g_["E3%"].mean()), 2)}
                  for y, g_ in s.groupby("年")]
        return {"name": name, "n": int(len(s)),
                "e0_win": round(float((e0 > 0).mean()), 3) if len(e0) else None,
                "e0_pct": round(float(e0.mean()), 2) if len(e0) else None,
                "e3_pct": round(float(e3.mean()), 2) if len(e3) else None,
                "e3_win": round(float((e3 > 0).mean()), 3) if len(e3) else None,
                "e3_worst": round(float(e3.min()), 1) if len(e3) else None,
                "yearly": yearly}

    return {
        "caliber": ("E0=持有到断板(研究锚点口径,收盘);E3=同一套尾盘判定+封死跌停顺延"
                    "+两条提前跑(8板以上偏弱开竞价卖/6板以上非深开盘中破-8%卖);"
                    "可执行口径=同票 E3 持仓未退时的新信号不成交(轻仓一票一份,v6.1)"),
        "subsets": [
            row("方案命中全部·E0", hit),
            row("方案命中全部·E3", hit),
            row("可执行口径·E0(去同票持仓重叠)", exe),
            row("可执行口径·E3(去同票持仓重叠)", exe),
        ],
    }


def _anchor_check(summary: dict[str, object]) -> dict[str, object]:
    """与研究定稿锚点自校对;容差吸收宇宙/数据口径微差,形态漂移不容忍。"""
    tol = contracts.ANCHOR_TOLERANCES
    out: dict[str, object] = {}
    for key, anchor in contracts.BACKTEST_ANCHORS.items():
        s = summary.get(key) or {}
        n = int(s.get("n", 0) or 0)
        bw = float(s.get("bw_pct", 0.0) or 0.0)
        # 锚点胜率=研究「好票率」=次日收%≥0 占比(恰平=好票)
        win = float(s.get("win", 0.0) or 0.0)
        n_diff = n - int(anchor["n"])
        bw_diff = round(bw - float(anchor["bw_pct"]), 2)
        win_diff = round(win - float(anchor["bw_win"]), 3)
        passed = (abs(n_diff) <= max(5, int(anchor["n"] * tol["n_pct"]))
                  and abs(bw_diff) <= tol["bw_pct"]
                  and abs(win_diff) <= tol["bw_win"])
        out[key] = {"n_diff": n_diff, "bw_diff": bw_diff, "win_diff": win_diff,
                    "pass": bool(passed)}
    out["note"] = "锚点=v7.47严格突破+9%全量实跑校准(E0持有到断板+次日胜率);与旧涨停价入场数字不混用"
    return out


def _case_gates(done: pd.DataFrame) -> list[dict[str, object]]:
    """案例门禁:具名案例买入日的方案点归属与期望比对。

    expect 支持 in_<point> / out_<point> / out_any,以及 in_<point>@<sub> 分支级校验
    (v7.31: K10 两分支各锁一个 in 案例,防止分支被改坏但点级仍 pass)。
    """
    out: list[dict[str, object]] = []
    for case in contracts.CASE_GATES:
        sub_df = done[(done["名称"] == case["name"])
                      & (done["买入日"] == pd.Timestamp(str(case["date"])))]
        expect = str(case["expect"])
        body = expect.split("_", 1)[1] if "_" in expect else ""
        point, _, sub_expect = body.partition("@")
        if point in contracts.QIBING_POINT_KEYS:
            pairs = set()
            for special_point in contracts.QIBING_POINT_KEYS:
                flag = f"{special_point}候选"
                if flag in sub_df.columns and sub_df[flag].fillna(False).astype(bool).any():
                    pairs.add((special_point, ""))
        else:
            col = "弱口诀" if point in contracts.WEAK_POINT_KEYS else "方案点"
            subcol = "弱子项" if col == "弱口诀" else "方案子项"
            subs = (sub_df[subcol] if subcol in sub_df.columns
                    else pd.Series([""] * len(sub_df), index=sub_df.index))
            pairs = {(str(p), str(s or ""))
                     for p, s in zip(sub_df[col], subs, strict=False) if pd.notna(p)}
        actual = sorted({p for p, _ in pairs})
        actual_subs = sorted({s for _, s in pairs if s})
        if expect == "out_any":
            passed = not actual or actual == ["—"]
        elif expect.startswith("out_"):
            passed = ((point, sub_expect) not in pairs if sub_expect
                      else point not in actual)
        else:  # in_<point>[@sub]
            passed = ((point, sub_expect) in pairs if sub_expect
                      else point in actual)
        out.append({"name": case["name"], "date": case["date"], "expect": expect,
                    "actual_points": actual, "actual_subs": actual_subs,
                    "pass": bool(passed), "note": case["note"]})
    return out


def _avoid_stats(done: pd.DataFrame) -> dict[str, object]:
    """静态回避影响(信息项;锚点口径=研究未回避数字,实时执行会回避)。"""
    hit = done[done["方案点"] != "—"]
    out: dict[str, object] = {}
    for p in contracts.POINT_KEYS:
        sub = hit[hit["方案点"] == p]
        av = sub[sub["回避"].astype(bool)]
        out[p] = {"hit_n": int(len(sub)), "avoid_n": int(len(av))}
    out["all"] = {"hit_n": int(len(hit)),
                  "avoid_n": int(len(hit[hit["回避"].astype(bool)]))}
    return out


def _radar_stats(done: pd.DataFrame) -> dict[str, object]:
    """原二/三接雷达；S3 补建的四板以上事件只进奇兵账本，不污染原锚点。"""
    done = done[done["N"].isin([2, 3])]
    out: dict[str, object] = {"all": {"trigger_n": int(len(done)),
                                      "hit_n": int((done["方案点"] != "—").sum())}}
    for g4 in contracts.GROUP4_KEYS:
        sub = done[done["四组"] == g4]
        out[g4] = {"trigger_n": int(len(sub)),
                   "hit_n": int((sub["方案点"] != "—").sum())}
    return out


def _ledger_days(trades: pd.DataFrame, touch_map: dict | None = None) -> list[dict[str, object]]:
    """全历史模拟交割单(v7.43 日篮口径;月份筛选由 API 层切片)。

    同日候选按今开%取前2只等权(各1/2,1只满仓),每票带 weight;
    日篮收益 = 各票 E3% 按权重加权平均,天胜率/月度汇总都按这个日收益。
    退出 = 产品卖出纪律(E3):买入次日起每天只看尾盘——涨停继续拿、封死跌停卖不出去
    顺延次日尾盘、其余尾盘按收盘价卖(15日兜底);收益=E3单一口径。
    touch: {(vt_symbol, 买入日): 'HH:MM'} 仅参考展示,不参与成交判定。
    overlap = 同票持仓重叠(前笔 E3 未退,真实买不进):行保留展示,收益汇总不计入。
    """
    touch_map = touch_map or {}
    e = trades.dropna(subset=["E3%"]).copy()
    if not len(e):
        return []
    e["entry_day"] = e["买入日"].dt.date
    out: list[dict[str, object]] = []
    for day, g_ in sorted(e.groupby("entry_day"), key=lambda kv: kv[0], reverse=True):
        items = [{
            "vt_symbol": str(r["代码"]),
            "name": str(r["名称"]),
            "point": str(r["方案点"]),
            # v7.3 K系出手点(动态组交割单)归A级(与实时推荐口径一致)
            "level": "A" if str(r["方案点"]).startswith("K")
                     else contracts.POINT_LEVELS.get(str(r["方案点"]), "—"),
            "group4": str(r["四组"]),
            "entry_price": _sr(r["买价"], 3),
            "auction_pct": _sr(r["买入开盘%"], 2),
            "sealed": bool(r["封住"]),
            "streak_h": int(r["持有天数"]) if pd.notna(r["持有天数"]) else 0,
            "exit_date": r["E3退出日"],
            "exit_price": _sr(r["E3退出价"], 3),
            "exit_reason": r["E3原因"],
            "ret_pct": _sr(r["E3%"], 2),
            "weight": None if bool(r["同票持仓重叠"]) else (
                _sr(r.get("weight"), 2) if r.get("weight") is not None else 1.0),
            "weighted_ret_pct": (
                round(float(r.get("weight")) * float(r["E3%"]), 2)
                if pd.notna(r["E3%"]) and pd.notna(r.get("weight"))
                and not bool(r["同票持仓重叠"]) else None
            ),
            "touch": touch_map.get((str(r["代码"]), r["entry_day"])),
            "overlap": bool(r["同票持仓重叠"]),
        } for _, r in g_.iterrows()]
        # 日篮收益=当日入选票按权重加权平均(1只=100%,2只=各50%)
        weighted = [(float(t["weight"] or 0.0), float(t["ret_pct"]))
                    for t in items
                    if t["ret_pct"] is not None and not t["overlap"]]
        # 未触发名额的现金收益为0,不能再按已触发仓位归一放大收益。
        day_ret = sum(w * r for w, r in weighted) if weighted else None
        out.append({
            "trade_date": day.isoformat(),
            "trades": items,
            "count": len(items),
            "days": 1,
            "win": 1 if day_ret is not None and day_ret > 0 else 0,
            "avg_ret_pct": round(day_ret, 2) if day_ret is not None else None,
        })
    return out


def _text(value: object) -> str | None:
    """空值/NaN -> None;其余转去空白字符串(口诀逐笔字段用)。"""
    if value is None:
        return None
    text = str(value).strip()
    return text if text and text.lower() not in {"nan", "nat", "none"} else None


def _date_str(value: object) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return pd.Timestamp(value).date().isoformat()  # type: ignore[arg-type]


def _sr(value: object, ndigits: int) -> float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if math.isnan(number):
        return None
    return round(number, ndigits) if math.isfinite(number) else None
