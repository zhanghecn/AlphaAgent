from __future__ import annotations

import pandas as pd

from alphaagent.server.services.high_relay import execution


def _trade(code: str, buy: str, exit_day: str, point: str) -> dict[str, object]:
    return {"代码": code, "买入日": buy, "E3退出日": exit_day,
            "E3%": 5.0, "方案点": point}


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


def test_basket_untriggered_high_open_slot_is_cash_and_third_cannot_backfill():
    trades = pd.DataFrame([
        {**_trade("A", "2024-08-01", "2024-08-02", "B1"), "买入开盘%": 8.0, "_触发": False},
        {**_trade("B", "2024-08-01", "2024-08-03", "C2"), "买入开盘%": 7.0, "_触发": True},
        {**_trade("C", "2024-08-01", "2024-08-04", "A1"), "买入开盘%": 6.0, "_触发": True},
    ])
    out, decisions = execution.basket_replay(trades)
    assert out["代码"].tolist() == ["B"]
    assert out["weight"].tolist() == [0.5]
    assert decisions[0] == "no_trigger"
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
