from __future__ import annotations

from datetime import date

import pandas as pd

from alphaagent.server.services.high_relay import execution


def _trade(code: str, buy: str, exit_day: str, point: str) -> dict[str, object]:
    return {"代码": code, "买入日": buy, "E3退出日": exit_day,
            "E3%": 5.0, "方案点": point}


def test_first_touch_not_rule_family_or_code_order_wins():
    # A按代码靠前但较晚触板;Z是原口诀但较晚触板,都不能插队。
    trades = pd.DataFrame([
        _trade("A", "2024-08-01", "2024-08-02", "S1"),
        _trade("Z", "2024-08-01", "2024-08-05", "B1"),
    ])
    touches = {("A", date(2024, 8, 1)): "10:00",
               ("Z", date(2024, 8, 1)): "09:45"}
    out, decisions = execution.first_touch_replay(trades, touches)
    assert out["代码"].tolist() == ["Z"]
    assert decisions[0] == execution.SKIPPED_LATER
    assert decisions[1] == execution.ENTERED


def test_qibing_can_win_when_it_touches_first():
    trades = pd.DataFrame([
        _trade("B", "2024-08-01", "2024-08-05", "B1"),
        _trade("S", "2024-08-01", "2024-08-02", "S1"),
    ])
    touches = {("B", date(2024, 8, 1)): "10:00",
               ("S", date(2024, 8, 1)): "09:45"}
    out, _ = execution.first_touch_replay(trades, touches)
    assert out["方案点"].tolist() == ["S1"]


def test_other_stock_holding_does_not_block_later_days_or_reverse_filter():
    trades = pd.DataFrame([
        _trade("S", "2024-08-01", "2024-08-05", "S1"),
        _trade("B", "2024-08-02", "2024-08-06", "B1"),
        _trade("C", "2024-08-08", "2024-08-09", "C2"),
    ])
    out, _ = execution.first_touch_replay(trades, {})
    # 不同股票跨日不互斥;也不能因为后面有B就反过滤前面的S1。
    assert out["代码"].tolist() == ["S", "B", "C"]


def test_same_stock_holding_is_filtered_before_other_stock_competes():
    trades = pd.DataFrame([
        _trade("A", "2024-08-01", "2024-08-05", "S1"),
        _trade("A", "2024-08-02", "2024-08-06", "B1"),
        _trade("B", "2024-08-02", "2024-08-06", "C2"),
        _trade("A", "2024-08-08", "2024-08-09", "C2"),
    ])
    out, decisions = execution.first_touch_replay(trades, {})
    assert out["代码"].tolist() == ["A", "B", "A"]
    assert decisions[1] == execution.SKIPPED_HOLDING
    assert decisions[2] == execution.ENTERED


def test_single_touch_needs_no_timestamp_but_multiple_unknown_do_not_guess():
    single = pd.DataFrame([_trade("A", "2020-01-02", "2020-01-03", "B1")])
    out, _ = execution.first_touch_replay(single, {})
    assert out["代码"].tolist() == ["A"]

    multiple = pd.DataFrame([
        _trade("A", "2020-01-02", "2020-01-03", "B1"),
        _trade("B", "2020-01-02", "2020-01-03", "S1"),
    ])
    out, decisions = execution.first_touch_replay(multiple, {})
    assert out.empty
    assert set(decisions.values()) == {execution.SKIPPED_TIMING}


def test_earliest_tie_is_not_resolved_by_stock_code():
    trades = pd.DataFrame([
        _trade("A", "2024-08-01", "2024-08-02", "B1"),
        _trade("B", "2024-08-01", "2024-08-02", "S1"),
    ])
    touches = {("A", date(2024, 8, 1)): "09:45",
               ("B", date(2024, 8, 1)): "09:45"}
    out, decisions = execution.first_touch_replay(trades, touches)
    assert out.empty
    assert set(decisions.values()) == {execution.SKIPPED_TIMING}


def test_exit_day_close_blocks_same_stock_but_not_other_stock():
    trades = pd.DataFrame([
        _trade("A", "2024-08-01", "2024-08-05", "B1"),
        _trade("A", "2024-08-05", "2024-08-06", "S1"),
        _trade("B", "2024-08-05", "2024-08-06", "C2"),
    ])
    out, decisions = execution.first_touch_replay(trades, {})
    assert out["代码"].tolist() == ["A", "B"]
    assert decisions[1] == execution.SKIPPED_HOLDING
    assert decisions[2] == execution.ENTERED


def test_basket_takes_top2_by_open_pct_and_splits_weights():
    trades = pd.DataFrame([
        {**_trade("A", "2024-08-01", "2024-08-02", "B1"), "买入开盘%": 3.0},
        {**_trade("B", "2024-08-01", "2024-08-03", "C2"), "买入开盘%": 7.0},
        {**_trade("C", "2024-08-01", "2024-08-04", "A1"), "买入开盘%": 1.0},
    ])
    out, decisions = execution.basket_replay(trades)
    assert out["代码"].tolist() == ["B", "A"]
    assert out["weight"].tolist() == [0.5, 0.5]
    assert decisions[0] == execution.ENTERED
    assert decisions[1] == execution.ENTERED
    assert decisions[2] == execution.SKIPPED_NOT_SELECTED


def test_basket_single_candidate_gets_full_weight():
    trades = pd.DataFrame([
        {**_trade("A", "2024-08-01", "2024-08-02", "B1"), "买入开盘%": 3.0},
    ])
    out, _ = execution.basket_replay(trades)
    assert out["代码"].tolist() == ["A"]
    assert out["weight"].tolist() == [1.0]


def test_basket_blocks_all_candidates_while_position_open():
    """v7.46 全释放门槛:仓位未释放时当日所有候选不买,释放后才开新篮子。"""
    trades = pd.DataFrame([
        {**_trade("A", "2024-08-01", "2024-08-05", "B1"), "买入开盘%": 3.0},
        {**_trade("A", "2024-08-02", "2024-08-06", "S1"), "买入开盘%": 9.0},
        {**_trade("B", "2024-08-02", "2024-08-06", "C2"), "买入开盘%": 1.0},
        {**_trade("C", "2024-08-05", "2024-08-06", "C2"), "买入开盘%": 2.0},
        {**_trade("D", "2024-08-06", "2024-08-07", "A2"), "买入开盘%": 5.0},
    ])
    out, decisions = execution.basket_replay(trades)
    # 08-02/08-05 被 A 的持仓挡住(尾盘卖出日当天竞价时旧仓仍在);08-06 起重新开仓
    assert out["代码"].tolist() == ["A", "D"]
    assert decisions[0] == execution.ENTERED
    assert decisions[1] == execution.SKIPPED_CAPITAL
    assert decisions[2] == execution.SKIPPED_CAPITAL
    assert decisions[3] == execution.SKIPPED_CAPITAL
    assert decisions[4] == execution.ENTERED


def test_basket_puts_missing_open_pct_last():
    trades = pd.DataFrame([
        {**_trade("A", "2024-08-01", "2024-08-02", "B1"), "买入开盘%": None},
        {**_trade("B", "2024-08-01", "2024-08-03", "C2"), "买入开盘%": 2.0},
    ])
    out, _ = execution.basket_replay(trades)
    assert out["代码"].tolist() == ["B", "A"]


def test_basket_s1_yields_when_another_candidate_exists():
    trades = pd.DataFrame([
        {**_trade("S", "2024-08-01", "2024-08-02", "S1"), "买入开盘%": 9.0},
        {**_trade("B", "2024-08-01", "2024-08-03", "B1"), "买入开盘%": 3.0},
    ])
    out, decisions = execution.basket_replay(trades, sole_only_points={"S1"})
    assert out["代码"].tolist() == ["B"]
    assert out["weight"].tolist() == [1.0]
    assert decisions[0] == execution.SKIPPED_SOLE_ONLY
    assert decisions[1] == execution.ENTERED


def test_basket_s1_trades_when_alone():
    trades = pd.DataFrame([
        {**_trade("S", "2024-08-01", "2024-08-02", "S1"), "买入开盘%": 2.0},
    ])
    out, decisions = execution.basket_replay(trades, sole_only_points={"S1"})
    assert out["代码"].tolist() == ["S"]
    assert out["weight"].tolist() == [1.0]
    assert decisions[0] == execution.ENTERED


def test_same_bucket_uses_exact_archive_only_when_all_candidates_have_it():
    day = date(2026, 7, 30)
    buckets = {("A", day): "09:45", ("B", day): "09:45"}
    exact = {("A", day): "09:33:54", ("B", day): "09:30:09"}
    winner, reason = execution.choose_historical_first_touch(
        [("a", "A"), ("b", "B")], day, buckets, exact)
    assert (winner, reason) == ("b", "first")

    # 只有一方有秒级记录时,不能把另一方的09:45桶当成09:45:00精确时刻。
    winner, reason = execution.choose_historical_first_touch(
        [("a", "A"), ("b", "B")], day, buckets, {("B", day): "09:30:09"})
    assert winner is None
    assert reason == "tie"
