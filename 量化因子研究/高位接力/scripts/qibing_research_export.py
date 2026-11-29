# -*- coding: utf-8 -*-
"""奇兵与梯队环境研究数据导出（容器内运行，stdout 为 ZIP）。

复用当前 backtest.build_events、e3_exit、execution，不改产品口径。
包含当前事件/候选/成交状态、四接五及以上真实触板事件、双三/双四完整
两票成员、每日二板及以上完整梯队快照和首触表。梯队快照保留次日未触板者。
宇宙沿用产品当前主板非 ST/退名单，不是历史时点 ST/退名单；该既有数据限制
不能被本研究脚本消除。只有 T-1 实际出现在梯队的股票才可被新规则选中，
与盘前池一致；长期停牌后仅凭同票上一根 K 线形成的事件不纳入新增候选。
"""
from __future__ import annotations

import io
import json
import sys
import zipfile

import numpy as np
import pandas as pd

from alphaagent.server.services.high_relay import backtest, contracts, execution, pair_rule
from alphaagent.server.services.high_relay import pool as pool_mod
from alphaagent.server.services.high_relay import repository
from alphaagent.server.services.high_relay.exit_rules import ExitDay, e3_exit


def log(*args) -> None:
    print(*args, file=sys.stderr, flush=True)


def build_high_events(bars: pd.DataFrame, name_map: dict[str, str],
                      min_n: int = 4) -> pd.DataFrame:
    """用当前 E3 卖出纪律补建高位事件；只增加研究样本，不改产品事件池。"""
    ctx = pool_mod.make_ctx(bars)
    cols = {c: bars[c].to_numpy() for c in
            ["close_price", "open_price", "prev_close", "limit_price", "is_lim",
             "turnover_rate", "vol_rel5", "mkt_lim", "mkt_prev", "trade_date"]}
    ev = bars[(bars["streak_prev"] >= min_n) & bars["touch"] & ~bars["one_word"]
              & (bars["trade_date"] >= backtest.EVENTS_START)]
    rows: list[dict[str, object]] = []
    for i in ev.index.to_numpy():
        i = int(i)
        i_last = i - 1
        n_board = int(bars["streak"].iat[i_last])
        if n_board < min_n:
            continue
        rec = pool_mod.static_fields(ctx, i_last, n_board)
        if rec is None:
            continue
        td = pd.Timestamp(cols["trade_date"][i])
        code = str(bars["vt_symbol"].iat[i])
        buy = round(float(cols["limit_price"][i]), 2)
        buy_open = round((float(cols["open_price"][i])
                          / float(cols["prev_close"][i]) - 1) * 100, 2)
        sealed = bool(cols["is_lim"][i])
        n1c = bars["n1_close"].iat[i]
        n1o = bars["n1_open"].iat[i]
        exit_e0, hold_days = np.nan, None
        exit_idx = None
        capped = False
        for k in range(1, backtest.MAX_K + 1):
            v = bars[f"n{k}_is_lim"].iat[i]
            c = bars[f"n{k}_close"].iat[i]
            if c != c:
                break
            if not bool(v):
                exit_e0, hold_days = c, k
                exit_idx = i + k
                break
        if (exit_e0 != exit_e0
                and bars[f"n{backtest.MAX_K}_close"].iat[i]
                == bars[f"n{backtest.MAX_K}_close"].iat[i]):
            exit_e0 = bars[f"n{backtest.MAX_K}_close"].iat[i]
            hold_days = backtest.MAX_K
            exit_idx = i + backtest.MAX_K
            capped = True
        exit_days: list[ExitDay] = []
        for k in range(1, backtest.MAX_K + 1):
            kc = bars[f"n{k}_close"].iat[i]
            if kc != kc:
                break
            prev_c = (float(cols["close_price"][i]) if k == 1
                      else float(bars[f"n{k - 1}_close"].iat[i]))
            exit_days.append(ExitDay(
                open=float(bars[f"n{k}_open"].iat[i]),
                low=float(bars[f"n{k}_low"].iat[i]),
                close=float(kc), prev_close=prev_c,
                limit_up=bool(bars[f"n{k}_is_lim"].iat[i]),
                limit_down=bool(bars[f"n{k}_is_dnlim"].iat[i]),
                open_at_limit_down=bool(bars[f"n{k}_open_dnlim"].iat[i])))
        e3 = e3_exit(sealed, n_board, exit_days)
        unfinished = e3.unfinished
        exit_e3 = np.nan if unfinished else float(e3.price)
        e3_date = None if unfinished else i + int(e3.offset)
        e3_exit_date = (pd.Timestamp(bars["trade_date"].iat[e3_date]).date().isoformat()
                        if e3_date is not None else None)
        row: dict[str, object] = {
            "_event_id": f"high{n_board}_{code}_{td.date().isoformat()}",
            "_bar_i": i,
            "代码": code, "名称": str(name_map.get(code) or ""), "买入日": td,
            "组": f"{n_board}接{n_board + 1}",
            "四组": f"{n_board}接{n_board + 1}" + ("阳" if rec["foundation_yang"] else "阴"),
            "N": n_board, "阴阳": "阳" if rec["foundation_yang"] else "阴",
            "方案点": "—", "方案子项": "", "买入方式": "触板打板",
            "弱口诀": "—", "弱子项": "", "回避": "", "买价": buy,
            "涨停价": buy, "买入开盘%": buy_open, "封住": sealed,
            "次日开%": round((n1o / buy - 1) * 100, 2) if n1o == n1o else np.nan,
            "次日收%": round((n1c / buy - 1) * 100, 2) if n1c == n1c else np.nan,
            "持有到断板%": (round((exit_e0 / buy - 1) * 100, 2)
                            if exit_e0 == exit_e0 else np.nan),
            "E3%": (round((exit_e3 / buy - 1) * 100, 2) if not unfinished else np.nan),
            "E3退出日": e3_exit_date,
            "E3退出价": round(float(exit_e3), 3) if not unfinished else None,
            "E3原因": None if unfinished else e3.reason,
            "_e3_exit_i": e3_date, "持有天数": hold_days, "未完": unfinished,
            "地基涨跌%": rec["foundation_chg"], "距60日新高%": rec["dist_h60"],
            "均线": rec["ma_state"], "距MA10%": rec["dist_ma10"],
            "前板高度": rec["prior_height"], "前波60日最高板": rec["prev_wave60"],
            "前波120日最高板": rec["prev_wave120"], "链": rec["chain"],
            "前20日涨幅%": rec.get("pre20_pct"), "前10日涨幅%": rec.get("pre10_pct"),
            "首3日涨幅%": rec.get("pre3_pct"),
            "地基距MA20%": rec.get("foundation_ma20_gap"),
            "地基姿态": rec.get("foundation_pose"), "锚位%": rec.get("anchor_pos"),
            "锚距": rec.get("anchor_dist"), "换手梯度": rec["turn_grad"],
            "一板/地基换手": rec.get("b1_f_turn_ratio"),
            "昨日涨停家数": (int(cols["mkt_prev"][i])
                            if cols["mkt_prev"][i] == cols["mkt_prev"][i] else None),
            "S1候选": False,
        }
        for k in range(1, n_board + 1):
            row[f"b{k}板型"] = rec.get(f"b{k}_type")
            row[f"b{k}开盘%"] = rec.get(f"b{k}_open")
            row[f"b{k}换手%"] = rec.get(f"b{k}_turn")
        rows.append(row)
    out = pd.DataFrame(rows)
    if len(out):
        out["月"] = out["买入日"].dt.strftime("%Y-%m")
        out["年"] = out["买入日"].dt.strftime("%Y")
    log(f"{min_n}板及以上真实触板事件 {len(out)}")
    return out


def build_pairs(bars: pd.DataFrame, events: pd.DataFrame,
                name_map: dict[str, str]) -> pd.DataFrame:
    """完整保留 T-1 恰好两只三板/四板的双方，包括次日未触板者。"""
    ctx = pool_mod.make_ctx(bars)
    all_market_days = sorted(pd.Timestamp(d) for d in bars["trade_date"].unique())
    first = next(j for j, day in enumerate(all_market_days) if day >= backtest.EVENTS_START)
    # 保留开始日前一个交易日，覆盖 2020 年首个买入日；其信号日在 2019 年末。
    market_days = all_market_days[max(0, first - 1):]
    next_day = {day: market_days[j + 1] for j, day in enumerate(market_days[:-1])}
    day_positions = bars.groupby("trade_date", sort=False).indices
    event_by_key = {f"{r['代码']}|{pd.Timestamp(r['买入日']).date().isoformat()}": r["_event_id"]
                    for _, r in events.iterrows()}
    rows: list[dict[str, object]] = []
    for n in (3, 4):
        last = bars[(bars["streak"] == n) & bars["trade_date"].isin(next_day)]
        for day, group in last.groupby("trade_date", sort=True):
            if len(group) != 2:
                continue
            tday = next_day[pd.Timestamp(day)]
            today = bars.iloc[day_positions[tday]]
            today_by_code = {str(r.vt_symbol): r for r in today.itertuples()}
            for last_row in group.itertuples():
                i_last = int(last_row.Index)
                code = str(last_row.vt_symbol)
                rec = pool_mod.static_fields(ctx, i_last, n) or {}
                item = today_by_code.get(code)
                key = f"{code}|{tday.date().isoformat()}"
                open_pct = (round((float(item.open_price) / float(item.prev_close) - 1) * 100, 2)
                            if item is not None and item.prev_close == item.prev_close
                            and float(item.prev_close) > 0 else None)
                row: dict[str, object] = {
                    "pair_id": f"{pd.Timestamp(day).date().isoformat()}_N{n}",
                    "N": n, "信号日": pd.Timestamp(day), "买入日": tday,
                    "代码": code, "名称": str(name_map.get(code) or ""),
                    "event_id": event_by_key.get(key), "有次日行情": item is not None,
                    "买入开盘%": open_pct,
                    "触板": bool(item.touch) if item is not None else False,
                    "一字": bool(item.one_word) if item is not None else False,
                    "可买触板": key in event_by_key,
                    "买价": (round(float(item.limit_price), 2) if item is not None else None),
                    "封住": bool(item.is_lim) if item is not None else False,
                    "阴阳": ("阳" if rec.get("foundation_yang") else "阴") if rec else None,
                    "地基涨跌%": rec.get("foundation_chg"),
                    "距60日新高%": rec.get("dist_h60"), "距MA10%": rec.get("dist_ma10"),
                    "前波60日最高板": rec.get("prev_wave60"),
                    "前波120日最高板": rec.get("prev_wave120"),
                    "前10日涨幅%": rec.get("pre10_pct"), "前20日涨幅%": rec.get("pre20_pct"),
                    "首3日涨幅%": rec.get("pre3_pct"), "地基姿态": rec.get("foundation_pose"),
                    "地基距MA20%": rec.get("foundation_ma20_gap"),
                    "锚位%": rec.get("anchor_pos"), "锚距": rec.get("anchor_dist"),
                    "均线": rec.get("ma_state"), "链": rec.get("chain"),
                }
                for k in range(1, n + 1):
                    # static_fields 失败时仍直接补板链原始值，防止完整两票被静默删掉。
                    j = i_last - n + k
                    turn = bars["turnover_rate"].iat[j]
                    row[f"b{k}换手%"] = (round(float(turn), 2) if turn == turn else None)
                    row[f"b{k}开盘%"] = rec.get(f"b{k}_open")
                    row[f"b{k}板型"] = rec.get(f"b{k}_type")
                rows.append(row)
        log(f"N={n} 完整两票成员累计 {sum(r['N'] == n for r in rows)}")
    return pd.DataFrame(rows)


def build_ladder(bars: pd.DataFrame, events: pd.DataFrame,
                 name_map: dict[str, str]) -> pd.DataFrame:
    """每日 T-1 二板及以上完整梯队，并连接 T 日 9:25 开盘与真实触板事件。

    数量只由 T-1 收盘梯队决定；T 日开盘只来自当天开盘价。次日停牌、未触板、
    一字和顶格都保留，不能把分母缩成后来可买或后来盈利的股票。
    """
    ctx = pool_mod.make_ctx(bars)
    all_market_days = sorted(pd.Timestamp(d) for d in bars["trade_date"].unique())
    first = next(j for j, day in enumerate(all_market_days) if day >= backtest.EVENTS_START)
    # 保留开始日前一个交易日，覆盖 2020 年首个买入日；其信号日在 2019 年末。
    market_days = all_market_days[max(0, first - 1):]
    next_day = {day: market_days[j + 1] for j, day in enumerate(market_days[:-1])}
    day_positions = bars.groupby("trade_date", sort=False).indices
    event_by_key = {f"{r['代码']}|{pd.Timestamp(r['买入日']).date().isoformat()}": r["_event_id"]
                    for _, r in events.iterrows()}
    rows: list[dict[str, object]] = []
    last = bars[(bars["streak"] >= 2) & bars["trade_date"].isin(next_day)]
    for day, group in last.groupby("trade_date", sort=True):
        tday = next_day[pd.Timestamp(day)]
        today = bars.iloc[day_positions[tday]]
        today_by_code = {str(r.vt_symbol): r for r in today.itertuples()}
        high_n = int((group["streak"] >= 3).sum())
        two_n = int((group["streak"] == 2).sum())
        market_top = int(group["streak"].max())
        for last_row in group.itertuples():
            i_last = int(last_row.Index)
            code = str(last_row.vt_symbol)
            n_board = int(last_row.streak)
            rec = pool_mod.static_fields(ctx, i_last, n_board) or {}
            item = today_by_code.get(code)
            key = f"{code}|{tday.date().isoformat()}"
            open_pct = (round((float(item.open_price) / float(item.prev_close) - 1) * 100, 2)
                        if item is not None and item.prev_close == item.prev_close
                        and float(item.prev_close) > 0 else None)
            row: dict[str, object] = {
                "信号日": pd.Timestamp(day), "买入日": tday,
                "代码": code, "名称": str(name_map.get(code) or ""), "N": n_board,
                "event_id": event_by_key.get(key), "有次日行情": item is not None,
                "买入开盘%": open_pct,
                "触板": bool(item.touch) if item is not None else False,
                "一字": bool(item.one_word) if item is not None else False,
                "封住": bool(item.is_lim) if item is not None else False,
                "可买触板": key in event_by_key,
                "买价": (round(float(item.limit_price), 2) if item is not None else None),
                "高位只数": high_n, "二板只数": two_n,
                "同高只数": int((group["streak"] == n_board).sum()),
                "更高只数": int((group["streak"] > n_board).sum()),
                "市场最高板": market_top,
                "昨日涨停家数": (int(last_row.mkt_lim)
                                  if last_row.mkt_lim == last_row.mkt_lim else None),
                "阴阳": ("阳" if rec.get("foundation_yang") else "阴") if rec else None,
                "地基涨跌%": rec.get("foundation_chg"),
                "距60日新高%": rec.get("dist_h60"), "距MA10%": rec.get("dist_ma10"),
                "前波60日最高板": rec.get("prev_wave60"),
                "前波120日最高板": rec.get("prev_wave120"),
                "前10日涨幅%": rec.get("pre10_pct"), "前20日涨幅%": rec.get("pre20_pct"),
                "首3日涨幅%": rec.get("pre3_pct"), "地基姿态": rec.get("foundation_pose"),
                "地基距MA20%": rec.get("foundation_ma20_gap"),
                "锚位%": rec.get("anchor_pos"), "锚距": rec.get("anchor_dist"),
                "均线": rec.get("ma_state"), "链": rec.get("chain"),
            }
            for k in range(1, n_board + 1):
                j = i_last - n_board + k
                turn = bars["turnover_rate"].iat[j]
                row[f"b{k}换手%"] = round(float(turn), 2) if turn == turn else None
                if rec:
                    row[f"b{k}开盘%"] = rec.get(f"b{k}_open")
                    row[f"b{k}板型"] = rec.get(f"b{k}_type")
                else:
                    prev = bars["prev_close"].iat[j]
                    op = bars["open_price"].iat[j]
                    row[f"b{k}开盘%"] = (round((float(op) / float(prev) - 1) * 100, 2)
                                          if prev == prev and float(prev) > 0 else None)
                    row[f"b{k}板型"] = pool_mod.board_type(
                        bool(bars["one_word"].iat[j]), float(bars["lshadow"].iat[j]))
            rows.append(row)
    out = pd.DataFrame(rows)
    log(f"完整梯队快照 {len(out)} 行／{out['信号日'].nunique()} 个信号日")
    return out


def main() -> None:
    log("开始当前事件回放")
    current, bars = backtest.build_events()
    current = current.copy()
    current["_event_id"] = [f"cur_{i}" for i in current.index]
    log(f"当前事件 {len(current)}，bars {len(bars)}")
    name_map = pool_mod.load_universe(backtest.get_engine()).set_index("vt_symbol")["name"].to_dict()
    high = build_high_events(bars, name_map)
    n4 = high[high["N"] == 4].copy()

    done = current[~current["未完"]].copy()
    dyn_trades = backtest._dyn_trades(done)
    through_month = pd.Timestamp(bars["trade_date"].max()).strftime("%Y-%m")
    states = contracts.dyn_month_states(dyn_trades, through_month=through_month)

    def take_point(row) -> str:
        state = contracts.dyn_state_at(states, str(row["月"]))
        return contracts.dyn_take_point(state, str(row["方案点"]), str(row["弱口诀"]),
                                        row.get("方案子项"))

    take = done.apply(take_point, axis=1)
    avoid = done["回避"].fillna(False).astype(bool)
    take = take.where(~avoid, "")
    pair_mask = done["S1候选"].fillna(False).astype(bool) & ~avoid
    candidates = done[(take != "") | pair_mask].copy()
    candidates["候选口诀"] = take[(take != "") | pair_mask].where(
        take[(take != "") | pair_mask] != "", pair_rule.PAIR_POINT)
    touch_map = repository.load_touch_map()
    exact_touch_map = repository.load_exact_touch_map()
    entered, decisions = execution.first_touch_replay(candidates, touch_map, exact_touch_map)
    candidates["执行状态"] = [decisions.get(i) for i in candidates.index]
    candidates["实际成交"] = candidates.index.isin(entered.index)
    assert len(entered) == 217, len(entered)
    assert abs(entered["E3%"].sum() - 2583.89) < 0.01
    log(f"统一账本复核 {len(entered)} 笔，候选 {len(candidates)}")

    all_events = pd.concat([current, high], ignore_index=True, sort=False)
    pairs = build_pairs(bars, all_events, name_map)
    ladder = build_ladder(bars, all_events, name_map)
    touch = pd.DataFrame([{"代码": code, "买入日": day.isoformat(), "首触": value}
                          for (code, day), value in touch_map.items()])
    exact = pd.DataFrame([{"代码": code, "买入日": day.isoformat(), "秒级首触": value}
                          for (code, day), value in exact_touch_map.items()])
    meta = {
        "rules_version": contracts.HPR_RULES_VERSION,
        "current_events": len(current), "high_events": len(high), "n4_events": len(n4),
        "entered": len(entered), "candidate_n": len(candidates),
        "entered_e3_sum": round(float(entered["E3%"].sum()), 2),
        "ladder_rows": len(ladder), "ladder_days": int(ladder["信号日"].nunique()),
        "bars_through": str(pd.Timestamp(bars["trade_date"].max()).date()),
        "month_states": states,
    }
    with zipfile.ZipFile(sys.stdout.buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for filename, frame in [("current_events.csv", current), ("high_events.csv", high),
                                ("n4_events.csv", n4), ("current_candidates.csv", candidates),
                                ("pairs.csv", pairs), ("ladder.csv", ladder),
                                ("touch.csv", touch), ("exact_touch.csv", exact)]:
            buf = io.StringIO()
            frame.to_csv(buf, index=False)
            zf.writestr(filename, buf.getvalue())
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
    log("ZIP 导出完成", json.dumps({k: v for k, v in meta.items() if k != "month_states"},
                                      ensure_ascii=False))


if __name__ == "__main__":
    main()
