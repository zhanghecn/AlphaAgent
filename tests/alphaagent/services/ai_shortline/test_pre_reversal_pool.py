"""预反包候选池纯函数测试：排除当日涨停/ST/近窗口无板股，严格只用 D 截面数据。"""

from __future__ import annotations

from datetime import date, timedelta

from alphaagent.server.api.lianban import _build_pre_reversal_items

D = date(2026, 11, 20)


def _bars(base: float, n: int = 6):
    out = []
    for i in range(n):
        d = D - timedelta(days=(n - 1 - i))
        out.append((d, base, base + 0.1, base - 0.1, base + i * 0.05, 5.0, 2e8))
    return out


def test_pre_reversal_pure_function_filters_and_ma5():
    lu_rows = [
        # 000001: 窗口内涨停过，D 未涨停 → 入选（反包候选）
        ("000001.SZSE", D - timedelta(days=2), True), ("000001.SZSE", D, False),
        # 000002: D 日已涨停 → 排除（属入口 A）
        ("000002.SZSE", D - timedelta(days=2), True), ("000002.SZSE", D, True),
        # 000003: D 未涨停但窗口内无涨停 → 排除
        ("000003.SZSE", D, False),
        # 000004: ST 名称 → 排除
        ("000004.SZSE", D - timedelta(days=2), True), ("000004.SZSE", D, False),
    ]
    bars = {
        "000001.SZSE": _bars(10.0), "000002.SZSE": _bars(10.0),
        "000003.SZSE": _bars(10.0), "000004.SZSE": _bars(10.0),
    }
    info = {
        "000001.SZSE": ("测试股份", "软件"), "000002.SZSE": ("二连板股", "软件"),
        "000003.SZSE": ("无板股", "软件"), "000004.SZSE": ("ST测试", "软件"),
    }
    items = _build_pre_reversal_items(lu_rows, bars, info, set(), recent_days=10, limit=40)
    assert [x["code"] for x in items] == ["000001"]
    it = items[0]
    assert it["lu_count_in_window"] == 1 and it["last_lu_date"] == (D - timedelta(days=2)).isoformat()
    assert it["ma5"] is not None and it["d_close"] is not None
