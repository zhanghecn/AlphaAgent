"""hpr-v7.41 B2 深低开回避:今开≤-3.5%不碰,其他条件不变。"""
from alphaagent.server.services.high_relay import contracts, live_scan, pool, quiz, service


def _tag(b2_open: float, auction_pct: float):
    return pool.tag_scheme(
        "二接三阴", -1.0, b2_open, None,
        auction_pct=auction_pct, foundation_pose="站线上",
    )


def test_version_and_both_branches_share_cut():
    assert contracts.HPR_RULES_VERSION == "hpr-v7.45"
    assert quiz.QUIZ_CONTENT_VERSION == 68
    branches = [s for s in contracts.SCHEMES if s["no"] == "B2"]
    assert {s["sub"] for s in branches} == {"双低", "承接"}
    assert {s["today"] for s in branches} == {(-3.5, 0.0)}
    assert {s["today_min_exclusive"] for s in branches} == {contracts.B2_DEEP_OPEN_CUT}


def test_b2_deep_open_boundaries_for_both_branches():
    for b2_open in (-1.0, 2.5):
        assert _tag(b2_open, -3.51) is None
        assert _tag(b2_open, -3.50) is None
        hit = _tag(b2_open, -3.49)
        assert hit is not None and hit["no"] == "B2"
        assert _tag(b2_open, -0.01) is not None
        assert _tag(b2_open, 0.0) is None


def test_other_low_open_scheme_is_not_blocked():
    hit = pool.tag_scheme(
        "二接三阴", 8.0, 4.0, None,
        auction_pct=-4.0, dist_ma10=-1.0,
    )
    assert hit is not None and hit["no"] == "C1"


def test_pool_hint_and_live_gate_use_exclusive_lower_bound():
    branches = pool.match_schemes(
        "二接三阴", -1.0, -1.0, None, foundation_pose="站线上")
    assert [pool._gate_token(s) for s in branches] == ["todayx_-3.5_0"]
    assert "不含-3.5" in pool.action_hint(branches)
    entry = {"group4": "二接三阴", "auction_gate": "todayx_-3.5_0"}
    assert live_scan._first_jump_status(entry, -3.50) == "skipped_auction"
    assert live_scan._first_jump_status(entry, -3.49) is None
    assert service._parse_gate(entry["auction_gate"]) == [[-3.5, 0.0]]


def test_stored_pool_window_is_recomputed_with_current_contract():
    entry = {
        "actionable": True, "point": "B2", "group4": "二接三阴",
        "b1_open": -1.0, "b2_open": -1.0, "b3_open": None,
        "foundation_pose": "站线上", "auction_gate": "today_-99_0",
    }
    allowed, scan_entry = live_scan._strong_access(entry, "strong")
    assert allowed is True
    assert scan_entry["auction_gate"] == "todayx_-3.5_0"
    assert live_scan._first_jump_status(scan_entry, -3.50) == "skipped_auction"


def test_quiz_marks_deep_open_as_failed_today():
    text, near, fail_fields, row = quiz._nearest_scheme_line(
        "二接三阴", b1_open=-1.0, b2_open=-1.0, b3_open=None,
        b2_turn=None, b3_turn=None, buy_open=-3.66,
        foundation_pose="站线上",
    )
    assert near is True
    assert fail_fields == ["今开"]
    assert row is not None and row["no"] == "B2"
    assert "今开>-3.5且<0" in text
    assert "跌得太深不是洗盘" in text


def test_named_case_gates_include_losses_and_boundary_winners():
    cases = {(c["name"], c["date"]): c["expect"] for c in contracts.CASE_GATES}
    assert cases[("天津普林", "2024-10-24")] == "out_B2"
    assert cases[("赤天化", "2026-03-17")] == "out_B2"
    assert cases[("大晟文化", "2026-11-11")] == "out_B2"
    assert cases[("峰璟股份", "2020-02-25")] == "in_B2"
    assert cases[("东百集团", "2024-12-27")] == "in_B2"
