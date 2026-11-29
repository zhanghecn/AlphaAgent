"""hpr-v7.42 S3 三高位低一板换手：形态、竞价和二板对照。"""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from alphaagent.server.services.high_relay import ladder_rule
from alphaagent.server.services.high_relay import service


def _bars(a_open: float = 10.35, two_opens: tuple[float, float] = (10.0, 10.4),
          include_c: bool = True) -> tuple[pd.DataFrame, pd.Timestamp]:
    days = pd.bdate_range("2024-01-01", periods=7)
    signal_day, buy_day = days[-2], days[-1]
    rows = []
    specs = [("A", 3, 1.0), ("B", 4, 5.0)]
    if include_c:
        specs.append(("C", 5, 3.0))
    specs.extend([("D", 2, 8.0), ("E", 2, 9.0)])
    for sid, (code, height, first_turn) in enumerate(specs):
        chain_days = days[-(height + 1):-1]
        for i, day in enumerate(chain_days):
            rows.append({"vt_symbol": code, "trade_date": day, "sid": sid,
                         "streak": i + 1, "turnover_rate": first_turn + i,
                         "open_price": 10.0, "prev_close": 10.0})
        open_price = a_open if code == "A" else 10.0
        if code == "D":
            open_price = two_opens[0]
        elif code == "E":
            open_price = two_opens[1]
        rows.append({"vt_symbol": code, "trade_date": buy_day, "sid": sid,
                     "streak": 0, "turnover_rate": 1.0,
                     "open_price": open_price, "prev_close": 10.0})
    return pd.DataFrame(rows), buy_day


def test_high3_selects_unique_lowest_first_board_turnover():
    bars, _ = _bars()
    leaders = ladder_rule.high3_low_turnover(bars)
    leader = leaders[pd.Timestamp("2024-01-08")]
    assert leader["vt_symbol"] == "A"
    assert leader["b1_turn"] == 1.0
    assert leader["two_vt_symbols"] == ("D", "E")


def test_high3_rejects_low_tie_missing_value_and_wrong_count():
    bars, _ = _bars()
    bars.loc[(bars["vt_symbol"] == "C") & (bars["streak"] == 1), "turnover_rate"] = 1.0
    assert ladder_rule.high3_low_turnover(bars) == {}
    bars, _ = _bars()
    bars.loc[(bars["vt_symbol"] == "C") & (bars["streak"] == 1), "turnover_rate"] = None
    assert ladder_rule.high3_low_turnover(bars) == {}
    bars, _ = _bars(include_c=False)
    assert ladder_rule.high3_low_turnover(bars) == {}


def test_triple_candidate_uses_next_day_open_and_two_board_mean():
    bars, buy_day = _bars()
    candidates = ladder_rule.triple_candidates(bars)
    assert list(candidates) == [("A", buy_day)]
    assert candidates[("A", buy_day)]["two_open_mean"] == pytest.approx(2.0)


@pytest.mark.parametrize("open_price,expected", [
    (10.299, False), (10.30, True), (10.449, True), (10.45, False),
])
def test_triple_open_boundaries(open_price, expected):
    bars, buy_day = _bars(a_open=open_price)
    assert (("A", buy_day) in ladder_rule.triple_candidates(bars)) is expected


def test_triple_requires_strength_above_two_board_mean_and_two_quotes():
    bars, buy_day = _bars(two_opens=(10.6, 10.6))
    assert ladder_rule.triple_candidates(bars) == {}
    bars, buy_day = _bars()
    bars = bars[~bars["vt_symbol"].isin(["D", "E"])]
    assert ladder_rule.triple_candidates(bars) == {}


def test_future_bars_cannot_change_existing_candidate():
    bars, buy_day = _bars()
    before = ladder_rule.triple_candidates(bars)
    changed = bars.copy()
    # 再附加买入日之后的行情；无论后续板链、换手和开盘如何都不改历史候选。
    extra = bars[bars["trade_date"] == buy_day].copy()
    extra["trade_date"] = buy_day + pd.Timedelta(days=7)
    extra["turnover_rate"] = 999.0
    extra["open_price"] = 99.0
    changed = pd.concat([changed, extra], ignore_index=True)
    future = changed["trade_date"] > buy_day
    changed.loc[future, ["turnover_rate", "open_price"]] = 999.0
    assert ladder_rule.triple_candidates(changed) == before


def test_pool_two_open_mean_matches_backtest_rounding():
    bars, _ = _bars()
    pool = [
        {"vt_symbol": "D", "n_board": 2, "prev_close": 10.0},
        {"vt_symbol": "E", "n_board": 2, "prev_close": 10.0},
        {"vt_symbol": "A", "n_board": 3, "prev_close": 10.0},
    ]
    items = {"D": {"open_price": 10.0}, "E": {"open_price": 10.4},
             "A": {"open_price": 10.35}}
    assert ladder_rule.pool_two_open_mean(pool, items) == pytest.approx(2.0)
    assert ladder_rule.pool_two_open_mean(pool, {}) is None


@pytest.mark.parametrize("status,expected", [("entered", True), ("no_trigger", True),
                                             ("skipped_auction", False), ("skipped_gap", False)])
def test_live_readback_uses_finalized_s3_auction_result(monkeypatch, status, expected):
    pool = [{
        "vt_symbol": "T", "name": "三高位测试", "group4": "4接5阳", "n_board": 4,
        "point": "S3", "level": "A", "actionable": True, "avoid_static": None,
        "triple_candidate": True, "pair_candidate": False, "prev_close": 10.0,
        "limit_price": 11.0, "weak_point": "—", "auction_gate": "today_3_4.5",
    }]
    signal = {"vt_symbol": "T", "point": "S3", "status": status, "auction_pct": 3.5}
    monkeypatch.setattr(service.repository, "load_pool", lambda _day: pool)
    monkeypatch.setattr(service.repository, "load_signal_map", lambda _day: {"T": signal})
    monkeypatch.setattr(service.repository, "latest_scan_run", lambda _day: None)
    monkeypatch.setattr(service, "current_dyn_group", lambda: {"group": "strong", "asof": "2026-11"})
    monkeypatch.setattr(service, "_live_holdings", lambda: [])

    payload = service.get_live(date(2026, 11, 27))

    assert payload["entries"][0]["active"] is expected
    assert payload["entries"][0]["point"] == "S3"
    assert payload["counts"]["by_special_point"] == {"S1": 0, "S3": 1}
