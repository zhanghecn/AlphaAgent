from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from alphaagent.data_sources import akshare_adapter
from alphaagent.server.services.high_relay import execution, live_scan, service

DAY = date(2026, 11, 27)
NOW = datetime(2026, 11, 27, 10, 30, tzinfo=ZoneInfo("Asia/Shanghai"))


def _entry(code: str, *, pair: bool = False) -> dict[str, object]:
    return {
        "vt_symbol": code, "name": code, "group4": "三接四阳",
        "point": "S1" if pair else "B1", "level": "A", "actionable": True,
        "auction_gate": "today_0_4" if pair else "today_5_9",
        "weak_point": "—", "prev_close": 10.0, "limit_price": 11.0,
        "pair_candidate": pair, "avoid_static": None,
    }


def _item(open_price: float, last_price: float) -> dict[str, object]:
    return {"open_price": open_price, "last_price": last_price, "volume": 100}


def _run_twice(monkeypatch: pytest.MonkeyPatch, first: str, prior_other: bool = False):
    pool = [_entry("A"), _entry("S", pair=True)]
    signals: dict[str, dict[str, object]] = {}
    prices = {
        "A": _item(10.5, 11.0 if first == "original" else 10.5),
        "S": _item(10.2, 11.0 if first == "qibing" else 10.2),
    }
    monkeypatch.setattr(
        akshare_adapter.AkShareAdapter, "all_stock_ohlcv_spot",
        lambda _self, force_refresh=True: {"items": [
            {"vt_symbol": code, **item} for code, item in prices.items()]},
    )
    monkeypatch.setattr(akshare_adapter, "count_fresh_spot_items", lambda *_args: 5000)
    monkeypatch.setattr(service, "current_dyn_group", lambda: {"group": "strong"})
    monkeypatch.setattr(live_scan.repository, "load_signal_map", lambda _day: signals)
    monkeypatch.setattr(live_scan.repository, "load_open_entry_signals", lambda: [
        *([{"vt_symbol": "X", "trade_date": date(2026, 11, 26),
            "entry_price": 10.0, "exit_date": None}] if prior_other else []),
        *[row for row in signals.values()
          if row.get("entry_price") is not None and row.get("exit_date") is None],
    ])
    monkeypatch.setattr(live_scan, "_scan_holdings", lambda *_args: 0)
    monkeypatch.setattr(live_scan, "_save_run", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(live_scan, "_point_after_auction",
                        lambda entry, *_args, **_kwargs: (entry["point"], "A"))

    def upsert(_day, vt, **fields):
        row = signals.setdefault(vt, {"vt_symbol": vt, "trade_date": _day,
                                      "status": "watching", "exit_date": None})
        row.update(fields)

    monkeypatch.setattr(live_scan.repository, "upsert_signal", upsert)
    live_scan._scan_once(DAY, pool, NOW)
    # 第二跳另一只才触板;已有持仓时必须跳过,不能再买。
    prices["A"]["last_price"] = 11.0
    prices["S"]["last_price"] = 11.0
    live_scan._scan_once(DAY, pool, NOW)
    return signals


@pytest.mark.parametrize("first", ["original", "qibing"])
def test_live_scan_uses_one_first_touch_account_for_all_rules(monkeypatch, first):
    signals = _run_twice(monkeypatch, first)
    winner, loser = ("A", "S") if first == "original" else ("S", "A")
    assert signals[winner]["status"] == "entered"
    assert signals[winner]["entry_price"] == 11.0
    assert signals[loser]["status"] == execution.SKIPPED_LATER
    assert signals[loser].get("entry_price") is None


def test_prior_other_stock_holding_does_not_block_today_first_touch(monkeypatch):
    signals = _run_twice(monkeypatch, "original", prior_other=True)
    # X是昨天买入的其他股票,不应挡今天A;S同日较晚触板才跳过。
    assert signals["A"]["status"] == "entered"
    assert signals["S"]["status"] == execution.SKIPPED_LATER


def test_live_scan_same_tick_tie_does_not_guess_by_code(monkeypatch):
    pool = [_entry("A"), _entry("S", pair=True)]
    writes = {}
    monkeypatch.setattr(
        akshare_adapter.AkShareAdapter, "all_stock_ohlcv_spot",
        lambda _self, force_refresh=True: {"items": [
            {"vt_symbol": "A", **_item(10.5, 11.0)},
            {"vt_symbol": "S", **_item(10.2, 11.0)},
        ]},
    )
    monkeypatch.setattr(akshare_adapter, "count_fresh_spot_items", lambda *_args: 5000)
    monkeypatch.setattr(service, "current_dyn_group", lambda: {"group": "strong"})
    monkeypatch.setattr(live_scan.repository, "load_signal_map", lambda _day: {})
    monkeypatch.setattr(live_scan.repository, "load_open_entry_signals", lambda: [])
    monkeypatch.setattr(live_scan, "_scan_holdings", lambda *_args: 0)
    monkeypatch.setattr(live_scan, "_save_run", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(live_scan, "_point_after_auction",
                        lambda entry, *_args, **_kwargs: (entry["point"], "A"))
    monkeypatch.setattr(live_scan.repository, "upsert_signal",
                        lambda _day, vt, **fields: writes.setdefault(vt, {}).update(fields))

    result = live_scan._scan_once(DAY, pool, NOW)

    assert result["entered"] == 0
    assert {row["status"] for row in writes.values()} == {execution.SKIPPED_TIMING}
