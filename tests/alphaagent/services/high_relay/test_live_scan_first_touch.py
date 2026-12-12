from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from alphaagent.data_sources import akshare_adapter
from alphaagent.server.services.high_relay import execution, live_scan, service

DAY = date(2026, 11, 27)
NOW = datetime(2026, 11, 27, 10, 30, tzinfo=ZoneInfo("Asia/Shanghai"))


def _entry(code: str, *, pair: bool = False, gate: str | None = None,
           prev_close: float = 10.0) -> dict[str, object]:
    return {
        "vt_symbol": code, "name": code, "group4": "三接四阳",
        "point": "S1" if pair else "B1", "level": "A", "actionable": True,
        "auction_gate": gate or ("today_0_4" if pair else "today_5_9"),
        "weak_point": "—", "prev_close": prev_close,
        "limit_price": round(prev_close * 1.10 + 1e-9, 2),
        "pair_candidate": pair, "avoid_static": None,
    }


def _item(open_price: float, last_price: float, high_price: float | None = None) -> dict[str, object]:
    return {"open_price": open_price, "last_price": last_price,
            "high_price": high_price if high_price is not None else last_price, "volume": 100}


def _scan(monkeypatch: pytest.MonkeyPatch, pool, prices, signals=None, prior=None):
    signals = signals if signals is not None else {}
    monkeypatch.setattr(
        akshare_adapter.AkShareAdapter, "all_stock_ohlcv_spot",
        lambda _self, force_refresh=True: {"items": [
            {"vt_symbol": code, **item} for code, item in prices.items()]},
    )
    monkeypatch.setattr(akshare_adapter, "count_fresh_spot_items", lambda *_args: 5000)
    monkeypatch.setattr(service, "current_dyn_group", lambda: {"group": "strong"})
    monkeypatch.setattr(live_scan.repository, "load_signal_map", lambda _day: signals)
    monkeypatch.setattr(live_scan.repository, "load_open_entry_signals", lambda: [
        *(prior or []),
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
    return signals


def test_open9_entry_does_not_wait_for_limit_price(monkeypatch: pytest.MonkeyPatch) -> None:
    signals = _scan(monkeypatch, [_entry("A")], {"A": _item(10.5, 10.91)})
    live_scan._scan_once(DAY, [_entry("A")], NOW)
    # 上面 _scan 只安装依赖;真实调用使用同一池,10.91是严格突破+9%的首个可报价。
    assert signals["A"]["status"] == "entered"
    assert signals["A"]["entry_price"] == 10.91
    assert signals["A"]["weight"] == 1.0


def test_open_above_trigger_uses_open_price_not_later_quote(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = [_entry("A", gate="today_0_9.5")]
    signals = _scan(monkeypatch, pool, {"A": _item(10.94, 10.80, 10.96)})
    live_scan._scan_once(DAY, pool, NOW)
    assert signals["A"]["entry_price"] == 10.94  # 今开+9.4%,已高于10.91触发价,按开盘价


def test_xiaxia_precision_enters_at_68_75_without_touching_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = [_entry("001306.SZSE", gate="todayx_-3.5_0", prev_close=63.07)]
    signals = _scan(monkeypatch, pool, {"001306.SZSE": _item(62.64, 66.08, 69.28)})
    live_scan._scan_once(DAY, pool, NOW)
    row = signals["001306.SZSE"]
    assert row["status"] == "entered"
    assert row["entry_price"] == 68.75
    assert row["limit_price"] == 69.38


def test_top2_is_fixed_before_trigger_and_untriggered_slot_stays_cash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = [_entry(code, gate="today_0_9") for code in ("A", "B", "C")]
    prices = {
        "A": _item(10.8, 10.8),                   # 竞价最高,未突破+9%,仍占第一席
        "B": _item(10.5, 10.91),                 # 第二席触发,固定半仓
        "C": _item(10.2, 10.91),                 # 第三席即使触发也不能递补
    }
    signals = _scan(monkeypatch, pool, prices)
    live_scan._scan_once(DAY, pool, NOW)
    assert signals["A"]["status"] == "watching" and signals["A"]["weight"] == 0.5
    assert signals["B"]["status"] == "entered" and signals["B"]["weight"] == 0.5
    assert signals["B"]["entry_price"] == 10.91
    assert signals["C"]["status"] == execution.SKIPPED_NOT_SELECTED
    assert signals["C"].get("entry_price") is None


def test_s1_yields_to_other_candidate_before_trigger(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = [_entry("A"), _entry("S", pair=True)]
    signals = _scan(monkeypatch, pool, {"A": _item(10.5, 10.91), "S": _item(10.2, 10.91)})
    live_scan._scan_once(DAY, pool, NOW)
    assert signals["A"]["status"] == "entered"
    assert signals["S"]["status"] == execution.SKIPPED_SOLE_ONLY


def test_any_prior_position_blocks_whole_new_basket(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = [_entry("A"), _entry("B", gate="today_0_9")]
    prior = [{"vt_symbol": "X", "trade_date": date(2026, 11, 26),
              "entry_price": 10.0, "exit_date": None}]
    signals = _scan(monkeypatch, pool, {"A": _item(10.5, 10.91), "B": _item(10.2, 10.91)}, prior=prior)
    live_scan._scan_once(DAY, pool, NOW)
    assert {row["status"] for row in signals.values()} == {execution.SKIPPED_CAPITAL}
