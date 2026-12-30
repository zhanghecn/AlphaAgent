"""AI 短线推荐（龙头接力复盘报告）API。"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Body, Query
from fastapi.responses import JSONResponse

from alphaagent.server.core.responses import fail, ok
from alphaagent.server.services.ai_shortline import ledger, service, trace

router = APIRouter(prefix="/short-term-ai", tags=["short-term-ai"])


@router.get("/reports")
def list_reports(limit: int = Query(default=60, ge=1, le=250)):
    try:
        return ok({
            "items": service.list_reports(limit=limit),
            "running": service.get_running_info(),
            "latest": service.get_latest_succeeded(),
        })
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "AI_REPORT_LIST_UNAVAILABLE", "AI 复盘报告列表暂时不可用",
            {"reason": str(exc)},
        ))


@router.get("/reports/latest")
def latest_report():
    try:
        return ok({
            "report": service.get_latest_succeeded(),
            "running": service.get_running_info(),
        })
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "AI_REPORT_LATEST_UNAVAILABLE", "最新 AI 复盘暂时不可用",
            {"reason": str(exc)},
        ))


@router.get("/reports/{trade_date}")
def report_detail(trade_date: str):
    try:
        day = date.fromisoformat(trade_date)
    except ValueError:
        return JSONResponse(status_code=400, content=fail(
            "INVALID_TRADE_DATE", "日期格式必须为 YYYY-MM-DD", {"trade_date": trade_date},
        ))
    try:
        return ok({"report": service.get_report(day)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "AI_REPORT_DETAIL_UNAVAILABLE", "AI 复盘报告查询暂时不可用",
            {"reason": str(exc)},
        ))


@router.post("/reports/generate")
def generate_report(payload: dict = Body(default_factory=dict)):
    raw_date = payload.get("trade_date")
    if raw_date is not None and not isinstance(raw_date, str):
        return JSONResponse(status_code=400, content=fail(
            "INVALID_TRADE_DATE", "trade_date 必须是 YYYY-MM-DD 字符串或 null",
        ))
    try:
        if raw_date and raw_date.strip():
            date.fromisoformat(raw_date.strip())
    except ValueError:
        return JSONResponse(status_code=400, content=fail(
            "INVALID_TRADE_DATE", "日期格式必须为 YYYY-MM-DD", {"trade_date": raw_date},
        ))

    force = bool(payload.get("force", False))
    err = service.preflight_error()
    if err:
        return JSONResponse(status_code=503, content=fail("AI_FUPAN_UNAVAILABLE", err))
    try:
        result = service.start_report_async(raw_date, source="manual", force=force)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "AI_FUPAN_TRIGGER_FAILED", f"AI 复盘启动失败：{exc}",
        ))
    return JSONResponse(status_code=202, content=ok(result))

@router.get("/ledger")
def ledger_view(limit_days: int = Query(default=120, ge=1, le=500), rule: str = Query(default="strict", pattern="^(strict|touch)$"), sell: str = Query(default="e3", pattern="^(e3|open)$")):
    try:
        return ok(ledger.get_ledger(limit_days=limit_days, rule=rule, sell=sell))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "AI_LEDGER_UNAVAILABLE", "历史交割单查询暂时不可用", {"reason": str(exc)},
        ))


@router.get("/runs")
def runs_list(limit: int = Query(default=30, ge=1, le=100), trade_date: str | None = None):
    day = None
    if trade_date:
        try:
            day = date.fromisoformat(trade_date)
        except ValueError:
            return JSONResponse(status_code=400, content=fail("INVALID_TRADE_DATE", "日期格式必须为 YYYY-MM-DD"))
    try:
        return ok({"items": trace.list_runs(limit=limit, trade_date=day)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "AI_RUNS_UNAVAILABLE", "执行记录查询暂时不可用", {"reason": str(exc)},
        ))


@router.get("/runs/{run_id}")
def run_detail(run_id: int):
    try:
        run = trace.get_run(run_id)
        if run is None:
            return JSONResponse(status_code=404, content=fail("RUN_NOT_FOUND", "执行记录不存在", {"run_id": run_id}))
        return ok({"run": run, "events": trace.get_run_events(run_id)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "AI_RUN_DETAIL_UNAVAILABLE", "执行轨迹查询暂时不可用", {"reason": str(exc)},
        ))

