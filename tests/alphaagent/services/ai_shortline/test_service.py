"""AI 短线推荐复盘服务单元测试（无外部网络/真实模型调用）。"""

from __future__ import annotations

from datetime import date
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from alphaagent.server.api import short_term_ai as api_mod
from alphaagent.server.services.ai_shortline import parser, service

SAMPLE_REPORT = (
    "数据截至 2026-12-29 18:02（北京时间），收盘后数据。\n\n"
    "## 1. 数据时点与一句话结论\n"
    "- **一句话结论**：打板开关**谨慎开启（第 3 档：分歧/轮动）**，看好**通鼎互联（002491）**。\n\n"
    "## 2. 市场情绪体检表\n封板率 80%\n\n"
    "## 3. 主线判定\n信创网安\n\n"
    "## 4. 明日打板名单\n"
    "| 类型与股票 | 龙头角色 + 综合得分 | 当前结构 | 明日涨停价 B（打板价） | 建议 9:25 竞价区间与放弃线 |\n"
    "|---|---|---|---|---|\n"
    "| **主选 1：通鼎互联（002491）** | 主线换手龙；**82 分**（19+21+17+13+12） | 严格 2 连板 | **14.89 元** | **13.68～14.08 元（+1%～+4%）**；高于不追 |\n"
    "| **替代标的：启明星辰（002439）** | 反包龙；**81 分** | 断板全反包 | **21.30 元** | **19.46～19.94 元（+0.5%～+3%）** |\n\n"
    + "\n".join(f"## {i}. 其它\n" + "正文内容。" * 300 for i in (5, 6, 7))
    + "\n以上是基于复盘数据的短线交易计划，非收益承诺，打板存在炸板与次日低开风险，严格执行仓位与止损纪律。\n"
)


def test_parser_extracts_summary_and_picks() -> None:
    assert parser.validate_report_md(SAMPLE_REPORT) is None
    parsed = parser.parse_report_summary(SAMPLE_REPORT)
    assert parsed["as_of"] == "2026-12-29 18:02"
    assert parsed["summary"].startswith("打板开关谨慎开启")
    assert parsed["sentiment_gate"] == "谨慎开启（第 3 档：分歧/轮动）"
    assert len(parsed["picks"]) == 2
    first = parsed["picks"][0]
    assert first["name"] == "通鼎互联"
    assert first["code"] == "002491"
    assert first["vt_symbol"] == "002491.SZSE"
    assert first["score"] == 82
    assert first["limit_price"] == 14.89
    assert first["auction_range"] == "13.68～14.08 元（+1%～+4%）"
    assert parsed["picks"][1]["vt_symbol"] == "002439.SZSE"


def test_validate_report_rejects_truncated() -> None:
    assert parser.validate_report_md("太短") is not None
    assert parser.validate_report_md(SAMPLE_REPORT[:1000]) is not None


def test_extract_jsonl_report_picks_last_complete_text() -> None:
    partial = "中间草稿一句话"
    lines = [
        {"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": partial}],
                                             "usage": {"input": 100, "output": 50, "reasoning": 20}, "stopReason": "toolUse"}},
        {"type": "tool_execution_start", "toolName": "limit_pools"},
        {"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": SAMPLE_REPORT}],
                                             "usage": {"input": 200, "output": 5000, "reasoning": 800}, "stopReason": "stop"}},
        {"type": "message_end", "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "..."}],
                                             "usage": {"input": 300, "output": 6000, "reasoning": 5900}, "stopReason": "stop"}},
    ]
    raw = "\n".join(json.dumps(x) for x in lines)
    md, usage, complete_count = service._extract_jsonl_report(raw)
    assert md == SAMPLE_REPORT.strip()
    assert complete_count == 1
    assert usage["input"] == 600
    assert usage["output"] == 11050
    assert usage["tool_calls"] == 1


def test_open9_moved_to_high_relay_unchanged() -> None:
    from alphaagent.server.services.high_relay.open9 import limit_10pct, open9_entry, trigger_9pct

    assert limit_10pct(10.0) == 11.0
    assert trigger_9pct(10.0) == 10.91  # 严格高于 +9% 的第一档报价
    assert open9_entry(10.5, 10.95, 10.0) == 10.91
    assert open9_entry(11.0, 11.0, 10.0) is None  # 开盘即涨停不买


def test_run_sync_job_skips_when_claim_rejected(monkeypatch) -> None:
    monkeypatch.setattr(service, "_claim_run", lambda *a, **k: False)
    monkeypatch.setattr(service, "get_report", lambda d: {"status": "succeeded"})
    monkeypatch.setattr(service, "execute_pi_report", lambda d: pytest.fail("不应重复执行 pi"))

    result = service.run_sync_job({"trade_date": "2026-12-29"})
    assert result["status"] == "skipped"
    assert result["rows_written"] == 0


def test_run_sync_job_records_success(monkeypatch) -> None:
    saved = {}
    monkeypatch.setattr(service, "_claim_run", lambda *a, **k: True)
    monkeypatch.setattr(service, "execute_pi_report", lambda d, source="manual": (SAMPLE_REPORT, {"tool_calls": 12}, 321.5, 77))
    monkeypatch.setattr(service.ledger, "sync_ledger_from_reports", lambda: 1)
    monkeypatch.setattr(service, "_finish_success", lambda t, md, parsed, elapsed, usage, run_id=None: saved.update(t=t, parsed=parsed, elapsed=elapsed, run_id=run_id))

    result = service.run_sync_job({"trade_date": "2026-12-29"})
    assert result["status"] == "ok"
    assert saved["t"] == date(2026, 12, 29)
    assert saved["parsed"]["picks"][0]["code"] == "002491"


def test_run_sync_job_records_failure_and_reraises(monkeypatch) -> None:
    errors = {}
    monkeypatch.setattr(service, "_claim_run", lambda *a, **k: True)
    monkeypatch.setattr(service, "execute_pi_report", lambda d, source="manual": (_ for _ in ()).throw(RuntimeError("pi boom")))
    monkeypatch.setattr(service, "_finish_failure", lambda t, err, elapsed: errors.update(t=t, err=err))

    with pytest.raises(RuntimeError, match="pi boom"):
        service.run_sync_job({"trade_date": "2026-12-29"})
    assert errors["err"] == "pi boom"


def test_api_generate_and_detail(monkeypatch) -> None:
    app = FastAPI()
    app.include_router(api_mod.router)
    client = TestClient(app)

    monkeypatch.setattr(service, "preflight_error", lambda: None)
    monkeypatch.setattr(service, "start_report_async", lambda raw, source, force: {
        "trade_date": "2026-12-29", "status": "running", "already_running": False, "triggered": True,
    })
    resp = client.post("/short-term-ai/reports/generate", json={"trade_date": "2026-12-29", "force": True})
    assert resp.status_code == 202
    assert resp.json()["data"]["status"] == "running"

    bad = client.post("/short-term-ai/reports/generate", json={"trade_date": "not-a-date"})
    assert bad.status_code == 400

    monkeypatch.setattr(service, "get_report", lambda d: {"trade_date": d.isoformat(), "report_md": SAMPLE_REPORT})
    detail = client.get("/short-term-ai/reports/2026-12-29")
    assert detail.status_code == 200
    assert detail.json()["data"]["report"]["report_md"] == SAMPLE_REPORT


def test_api_generate_reports_missing_key(monkeypatch) -> None:
    app = FastAPI()
    app.include_router(api_mod.router)
    client = TestClient(app)
    monkeypatch.setattr(service, "preflight_error", lambda: "未配置 SUB2API_API_KEY")
    resp = client.post("/short-term-ai/reports/generate", json={})
    assert resp.status_code == 503



def test_api_ledger_and_runs_endpoints(monkeypatch) -> None:
    app = FastAPI()
    app.include_router(api_mod.router)
    client = TestClient(app)

    monkeypatch.setattr(service.ledger, "get_ledger", lambda limit_days=120, rule="strict", sell="e3": {"summary": {"total": 0}, "items": [], "rule": rule})
    r = client.get("/short-term-ai/ledger")
    assert r.status_code == 200 and r.json()["data"]["summary"]["total"] == 0

    monkeypatch.setattr(service.trace, "list_runs", lambda limit=30, trade_date=None: [{"id": 1, "status": "running"}])
    r2 = client.get("/short-term-ai/runs?limit=5")
    assert r2.status_code == 200 and r2.json()["data"]["items"][0]["id"] == 1

    monkeypatch.setattr(service.trace, "get_run", lambda run_id: {"id": run_id, "status": "succeeded"} if run_id == 1 else None)
    monkeypatch.setattr(service.trace, "get_run_events", lambda run_id: [{"id": 9, "kind": "tool", "title": "limit_pools"}])
    ok_resp = client.get("/short-term-ai/runs/1")
    assert ok_resp.status_code == 200 and ok_resp.json()["data"]["events"][0]["kind"] == "tool"
    assert client.get("/short-term-ai/runs/999").status_code == 404


def test_trace_list_runs_builds_valid_sql(monkeypatch) -> None:
    """防止 Table 误写 t.id（非 t.c.id）这类只在运行时炸的 SQL 错误。"""
    captured = {}

    class _Result:
        def all(self):
            return []

    class _Session:
        def execute(self, stmt):
            captured["sql"] = str(stmt.compile())
            return _Result()

    from contextlib import contextmanager

    @contextmanager
    def fake_scope():
        yield _Session()

    monkeypatch.setattr(service.trace, "session_scope", fake_scope)
    monkeypatch.setattr(service.trace, "_ensure_db" if hasattr(service.trace, "_ensure_db") else "create_run", lambda *a, **k: 1)
    # 直接 patch ensure_schema_once 避免真实连库
    monkeypatch.setattr("alphaagent.server.db.schema.ensure_schema_once", lambda *a, **k: None)
    monkeypatch.setattr(service.trace, "get_engine", lambda: None)
    out = service.trace.list_runs(limit=10)
    assert out == []
    assert "ORDER BY ai_shortline_runs.id DESC" in captured["sql"]
