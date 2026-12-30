"""板块资金流历史 date 查询：防未来函数（绝不回退到最新日期或在线实时源）。"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from alphaagent.server.api import market as api_mod
from alphaagent.server.services import market_dashboard


def test_historical_change_pct_uses_d_day_raw_not_current_sector_col():
    raw = {"今日涨跌幅": 1.2, "raw": {"f3": 9.99}}
    assert market_dashboard._historical_change_pct(raw) == 1.2
    raw2 = {"raw": {"f3": -2.69}}
    assert market_dashboard._historical_change_pct(raw2) == -2.69
    assert market_dashboard._historical_change_pct({}) is None


class _FakeResult:
    def __init__(self, value=None, rows=None):
        self._value = value
        self._rows = rows or []

    def scalar_one(self):
        return self._value

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    def __init__(self, total, rows):
        self.total = total
        self.rows = rows
        self.statements = []

    def execute(self, stmt):
        self.statements.append(stmt)
        if len(self.statements) == 1:
            return _FakeResult(value=self.total)
        return _FakeResult(rows=self.rows)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_load_historical_fund_flow_filters_target_date(monkeypatch):
    fake = _FakeSession(total=1, rows=[{
        "sector_id": "BK1340", "sector_name": "印制电路板", "main_net_inflow": 2239822080.0,
        "main_net_inflow_ratio": 4.37, "flow_raw": {"raw": {"f3": 1.2}},
    }])
    monkeypatch.setattr(market_dashboard, "is_database_configured", lambda: True)
    monkeypatch.setattr(market_dashboard, "session_scope", lambda: fake)

    out = market_dashboard.load_historical_fund_flow(sector_type="industry", top_n=5, trade_date=date(2026, 11, 20))
    assert out["trade_date"] == "2026-11-20" and out["status"] == "ready"
    assert out["items"][0]["change_pct"] == 1.2
    compiled = fake.statements[0].compile()
    params = list(compiled.params.values())
    assert "2026-11-20" in params and date(2026, 11, 20) not in params  # 字符串列按 ISO 字符串过滤


def test_load_historical_fund_flow_missing_never_falls_back(monkeypatch):
    fake = _FakeSession(total=0, rows=[])
    monkeypatch.setattr(market_dashboard, "is_database_configured", lambda: True)
    monkeypatch.setattr(market_dashboard, "session_scope", lambda: fake)
    out = market_dashboard.load_historical_fund_flow(sector_type="concept", top_n=5, trade_date=date(2026, 11, 20))
    assert out["status"] == "missing" and out["items"] == [] and "未回退" in out["note"]


def test_api_date_param_never_calls_latest_or_akshare(monkeypatch):
    app = FastAPI()
    app.include_router(api_mod.router)
    client = TestClient(app)
    calls = []

    monkeypatch.setattr(
        market_dashboard, "load_historical_fund_flow",
        lambda *, sector_type, top_n, trade_date: calls.append(("hist", trade_date.isoformat())) or {"trade_date": trade_date.isoformat(), "items": []},
    )
    monkeypatch.setattr(
        market_dashboard, "load_fund_flow_snapshot",
        lambda **kw: (_ for _ in ()).throw(AssertionError("不应读取最新资金流快照")),
    )
    monkeypatch.setattr(api_mod, "AkShareAdapter", lambda: (_ for _ in ()).throw(AssertionError("不应调用 AkShare 实时接口")))

    r = client.get("/market/fund-flow", params={"sector_type": "industry", "top_n": 20, "date": "2026-11-20"})
    assert r.status_code == 200 and r.json()["trade_date"] == "2026-11-20"
    assert calls == [("hist", "2026-11-20")]

    r_bad = client.get("/market/fund-flow", params={"date": "20261120"})
    assert r_bad.status_code == 400
