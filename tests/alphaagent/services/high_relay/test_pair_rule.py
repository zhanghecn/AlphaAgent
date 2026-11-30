from __future__ import annotations

from datetime import date

import pandas as pd

from alphaagent.server.db import schema
from alphaagent.server.services.high_relay import contracts, live_scan, pair_rule, repository, service


def _bars() -> pd.DataFrame:
    rows = []
    for sid, code, turn in [(0, "A", 8.0), (1, "B", 3.0)]:
        for i, day in enumerate(["2024-01-01", "2024-01-02", "2024-01-03"]):
            rows.append({"vt_symbol": code, "trade_date": pd.Timestamp(day), "sid": sid,
                         "streak": i + 1, "turnover_rate": turn + i})
    return pd.DataFrame(rows)


def test_board3_pair_leader_uses_first_board_turnover():
    leaders = pair_rule.board3_pair_leaders(_bars())
    leader = leaders[pd.Timestamp("2024-01-03")]
    assert leader["vt_symbol"] == "A"
    assert leader["b1_turn"] == 8.0
    assert leader["other_b1_turn"] == 3.0
    assert leader["other_vt_symbol"] == "B"


def test_board3_pair_rejects_tie_and_wrong_count():
    bars = _bars()
    bars["turnover_rate"] = 5.0
    assert pair_rule.board3_pair_leaders(bars) == {}
    bars = pd.concat([bars, bars.iloc[[-1]].assign(vt_symbol="C", sid=2)])
    assert pair_rule.board3_pair_leaders(bars) == {}


def test_pair_open_boundaries():
    assert pair_rule.pair_open_ok(0)
    assert pair_rule.pair_open_ok(3.99)
    assert not pair_rule.pair_open_ok(4)
    assert not pair_rule.pair_open_ok(-0.01)


def test_s1_auction_hint_distinguishes_pending_pass_and_fail():
    assert "当前竞价未出" in pair_rule.pair_action_hint()
    assert "+2.34%" in pair_rule.pair_action_hint(2.34)
    assert "在0~4" in pair_rule.pair_action_hint(0)
    assert "不在0~4" in pair_rule.pair_action_hint(4)
    assert "不在0~4" in pair_rule.pair_action_hint(-0.01)


def _pool_row(code: str, point: str, gate: str, open_price: float,
              *, pair: bool = False, actionable: bool = True):
    entry = {"vt_symbol": code, "point": point, "actionable": actionable,
             "auction_gate": gate, "weak_point": "—", "prev_close": 10.0,
             "limit_price": 11.0, "group4": "三接四阳",
             "pair_candidate": pair, "avoid_static": None}
    return entry, {"open_price": open_price, "last_price": open_price, "volume": 100}


def test_original_and_qibing_are_equal_candidates_before_touch():
    original, item_a = _pool_row("A", "B1", "today_5_9", 10.5)
    special, item_b = _pool_row("B", "S1", "today_0_4", 10.2, pair=True)
    access = live_scan._prepare_pool_access(
        [original, special], {"A": item_a, "B": item_b}, "strong")
    assert access["A"]["original_ok"]
    assert access["B"]["special_ok"]
    # 原候选不再因09:25存在就压制S1;只有真实触板后才比较先后。
    assert not access["B"]["original_ok"]


def test_original_gate_failure_does_not_block_qibing_window():
    original, item_a = _pool_row("A", "B1", "today_5_9", 10.2)
    special, item_b = _pool_row("B", "S1", "today_0_4", 10.2, pair=True)
    access = live_scan._prepare_pool_access(
        [original, special], {"A": item_a, "B": item_b}, "strong")
    assert not access["A"]["original_ok"]
    assert access["B"]["special_ok"]


def test_qibing_does_not_count_as_original_candidate():
    special, item = _pool_row("A", "S1", "today_0_4", 10.2, pair=True)
    access = live_scan._prepare_pool_access([special], {"A": item}, "strong")
    assert not access["A"]["original_ok"]
    assert access["A"]["special_ok"]


def test_live_readback_shows_s1_auction_explanation(monkeypatch):
    entry, _ = _pool_row("A", "S1", "today_0_4", 10.4, pair=True)
    entry["n_board"] = 3
    monkeypatch.setattr(service.repository, "load_pool", lambda _day: [entry])
    monkeypatch.setattr(service.repository, "latest_scan_run", lambda _day: None)
    monkeypatch.setattr(service, "current_dyn_group", lambda: {"group": "strong", "asof": "2026-11"})
    monkeypatch.setattr(service, "_live_holdings", lambda: [])
    monkeypatch.setattr(service.repository, "load_signal_map", lambda _day: {
        "A": {"vt_symbol": "A", "point": "S1", "status": "skipped_auction", "auction_pct": 4.0},
    })
    failed = service.get_live(date(2026, 11, 30))["entries"][0]
    assert not failed["active"]
    assert "不在0~4" in failed["action_hint"]
    monkeypatch.setattr(service.repository, "load_signal_map", lambda _day: {})
    pending = service.get_live(date(2026, 11, 30))["entries"][0]
    assert pending["active"]
    assert "当前竞价未出" in pending["action_hint"]


def test_qibing_is_common_but_not_a_monthly_strong_or_weak_group():
    assert pair_rule.PAIR_POINT == "S1"
    assert pair_rule.PAIR_POINT not in contracts.POINT_KEYS
    assert pair_rule.PAIR_POINT not in contracts.COMMON_POINT_KEYS
    assert pair_rule.PAIR_POINT in contracts.QIBING_POINT_KEYS
    assert contracts.is_common_scheme(pair_rule.PAIR_POINT)
    assert contracts.POINT_LABELS[pair_rule.PAIR_POINT] == "S1 奇兵·双三换手"
    assert [r["no"] for r in contracts.SPECIAL_CHEAT_ROWS] == ["S1", "S3"]


def test_pair_fields_are_persisted_in_pool_schema_and_save(monkeypatch):
    assert schema.hpr_pool_entries.c.chain.type.length == 160
    for field in ("pair_candidate", "pair_gate", "pair_other_vt_symbol",
                  "pair_other_b1_turn", "pair_b1_turn", "triple_candidate"):
        assert field in schema.hpr_pool_entries.c
    captured = {}

    class Insert:
        def values(self, **values):
            captured.update(values)
            return self

    class Session:
        def execute(self, _statement):
            return None

    class SessionScope:
        def __enter__(self):
            return Session()

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(repository.schema, "ensure_schema_once", lambda _engine: None)
    monkeypatch.setattr(repository, "get_engine", lambda: object())
    monkeypatch.setattr(repository, "session_scope", lambda: SessionScope())
    monkeypatch.setattr(repository, "pg_insert", lambda _table: Insert())

    saved = repository.save_pool(date(2026, 11, 30), [{
        "vt_symbol": "000001.SZSE", "name": "测试票", "group4": "三接四阳",
        "n_board": 3, "point": "S1", "pair_candidate": True,
        "pair_gate": "today_0_4", "pair_other_vt_symbol": "000002.SZSE",
        "pair_other_b1_turn": 3.21, "pair_b1_turn": 8.76, "triple_candidate": True,
    }], contracts.HPR_RULES_VERSION)

    assert saved == 1
    assert captured["pair_candidate"] is True
    assert captured["pair_gate"] == "today_0_4"
    assert captured["pair_other_vt_symbol"] == "000002.SZSE"
    assert captured["pair_other_b1_turn"] == 3.21
    assert captured["pair_b1_turn"] == 8.76
    assert captured["triple_candidate"] is True


def _triple_access(open_a: float = 10.35, two_opens=(10.0, 10.4)):
    selected, item = _pool_row("T", "S3", "today_3_4.5", open_a)
    selected.update(triple_candidate=True, n_board=4, group4="4接5阳")
    pool = [selected]
    items = {"T": item}
    for code, open_price in zip(("D", "E"), two_opens, strict=True):
        entry, quote = _pool_row(code, "—", "", open_price, actionable=False)
        entry.update(n_board=2, group4="二接三阴")
        pool.append(entry)
        items[code] = quote
    return live_scan._prepare_pool_access(pool, items, "strong")


def test_s3_live_access_uses_two_board_mean_and_window():
    access = _triple_access()
    assert access["T"]["special_ok"]
    assert access["T"]["special_point"] == "S3"
    assert access["T"]["two_open_mean"] == 2.0
    assert not access["T"]["original_candidate"]
    assert not _triple_access(two_opens=(10.6, 10.6))["T"]["special_ok"]
    assert not _triple_access(open_a=10.45)["T"]["special_ok"]


def test_s1_keeps_attribution_when_s1_and_s3_both_pass():
    entry, item = _pool_row("T", "S3", "today_3_4.5", 10.35, pair=True)
    entry.update(triple_candidate=True, n_board=3)
    access = live_scan._prepare_pool_access([entry], {"T": item}, "strong")
    # 没有二板时S3不成立；这里只验证S1不被新分支抢走。
    assert access["T"]["special_point"] == "S1"
    assert not access["T"]["triple_ok"]


def test_numeric_high_group_preserves_holding_board_height():
    assert contracts.group4_n_board("二接三阳") == 2
    assert contracts.group4_n_board("三接四阴") == 3
    assert contracts.group4_n_board("4接5阳") == 4
    assert contracts.group4_n_board("11接12阴") == 11
    assert live_scan.holding_boards({"group4": "6接7阳", "streak_h": 2}) == 8
