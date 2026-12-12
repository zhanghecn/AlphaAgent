from __future__ import annotations

import pandas as pd

from alphaagent.server.services.high_relay import backtest


def _row(code: str, day: str, ret: float, weight: float) -> dict[str, object]:
    return {
        "代码": code, "名称": code, "买入日": pd.Timestamp(day),
        "年": pd.Timestamp(day).year, "月": day[:7], "方案点": "B1",
        "四组": "二接三阴", "买价": 10.0, "买入开盘%": 1.0,
        "封住": True, "持有天数": 1, "E3退出日": "2024-08-05",
        "E3退出价": 10.5, "E3原因": "break_close", "E3%": ret,
        "次日收%": ret, "持有到断板%": ret, "同票持仓重叠": False,
        "weight": weight,
    }


def test_basket_daily_weighted_average_is_one_row_per_day():
    frame = pd.DataFrame([
        _row("A", "2024-08-01", 10.0, 0.5),
        _row("B", "2024-08-01", -4.0, 0.5),
        _row("C", "2024-08-02", 6.0, 1.0),
    ])
    daily = backtest._basket_daily(frame)
    assert len(daily) == 2
    first = daily[daily["买入日"] == pd.Timestamp("2024-08-01")].iloc[0]
    assert first["E3%"] == 3.0
    assert first["代码"] == "A+B"
    stats = backtest._basket_stats(frame)
    assert stats["n"] == 2
    assert stats["e3_pct"] == 4.5


def test_ledger_day_uses_weighted_basket_return_and_keeps_both_rows():
    frame = pd.DataFrame([
        _row("A", "2024-08-01", 10.0, 0.5),
        _row("B", "2024-08-01", -4.0, 0.5),
    ])
    days = backtest._ledger_days(frame)
    assert len(days) == 1
    day = days[0]
    assert day["count"] == 2
    assert day["avg_ret_pct"] == 3.0
    assert day["win"] == 1
    assert [t["weight"] for t in day["trades"]] == [0.5, 0.5]


def test_half_filled_basket_keeps_other_half_cash_in_daily_and_ledger():
    frame = pd.DataFrame([_row("A", "2024-08-01", 10.0, 0.5)])
    daily = backtest._basket_daily(frame)
    assert daily.iloc[0]["E3%"] == 5.0
    days = backtest._ledger_days(frame)
    assert days[0]["avg_ret_pct"] == 5.0
    assert days[0]["trades"][0]["weighted_ret_pct"] == 5.0


def test_ledger_shows_capital_blocked_row_without_touching_basket_return():
    """v7.46 仓位占用行:灰行展示、weight=None、不进日篮收益。"""
    blocked = _row("X", "2024-08-01", 48.0, float("nan"))
    blocked["同票持仓重叠"] = True
    frame = pd.DataFrame([
        _row("A", "2024-08-01", 8.0, 1.0),
        blocked,
    ])
    days = backtest._ledger_days(frame)
    assert len(days) == 1
    day = days[0]
    assert day["count"] == 2
    assert day["avg_ret_pct"] == 8.0
    assert day["win"] == 1
    assert [t["weight"] for t in day["trades"]] == [1.0, None]
    assert [t["overlap"] for t in day["trades"]] == [False, True]
