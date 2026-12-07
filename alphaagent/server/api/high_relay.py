"""高位接力打板(二接三/三接四)API:实时推荐、回测报告、历史交割单、规则契约与同花顺条件。"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from alphaagent.server.core.responses import fail, ok
from alphaagent.server.services.high_relay import service

router = APIRouter(prefix="/high-relay", tags=["high-relay"])


@router.get("/live", response_model=None)
def live(trade_date: date | None = Query(default=None, alias="date")):
    """实时推荐:今日池(2/3连板全量 × 链式七方案)× 触发状态(盘中 30s 轮询;?date= 回看历史)。"""
    try:
        return ok(service.get_live(trade_date))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_LIVE_UNAVAILABLE", "高位接力实时推荐暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/live/dates", response_model=None)
def live_dates():
    """可回看交易日(有池的日期,最新在前)。"""
    try:
        return ok({"dates": service.get_live_dates()})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_LIVE_DATES_UNAVAILABLE", "高位接力日期列表暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/pool-alert", response_model=None)
def pool_alert():
    """次日池哨兵:19 点后仍无次日池时返回 alert+原因(页面顶红条)。"""
    try:
        return ok(service.get_pool_alert())
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_POOL_ALERT_UNAVAILABLE", "池哨兵暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/backtest", response_model=None)
def backtest():
    """回测报告(物化,CLI/调度写库,API 只读)。"""
    try:
        payload = service.get_backtest_report()
        rebuild = service.get_rebuild_status()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_BACKTEST_UNAVAILABLE", "高位接力回测报告暂时不可用",
            {"reason": exc.__class__.__name__}))
    if payload is None:
        return ok({"status": "unavailable", "message": "高位接力回测尚未运行",
                   "rebuild": rebuild})
    # 口诀逐笔明细单独走 /koujue/trades 懒加载,不塞进回测报告响应(体积)
    report = {k: v for k, v in payload.items()
              if k not in ("ledger_days", "koujue_trades")}
    return ok({"status": "ok", "is_backtest": True, "report": report,
               "rebuild": rebuild})


@router.post("/backtest/rebuild", response_model=None)
def backtest_rebuild():
    """手动触发回测全量重算(后台线程)。"""
    try:
        result = service.start_backtest_rebuild()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_BACKTEST_REBUILD_UNAVAILABLE", "高位接力回测重算暂时不可用",
            {"reason": exc.__class__.__name__}))
    if result.get("already_running"):
        return JSONResponse(status_code=409, content=fail(
            "HPR_BACKTEST_RUNNING", "高位接力回测正在重算", result))
    return JSONResponse(status_code=202, content=ok(result))


@router.get("/backtest/status", response_model=None)
def backtest_status():
    """回测重算状态(前端轮询)。"""
    try:
        return ok(service.get_rebuild_status())
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_BACKTEST_STATUS_UNAVAILABLE", "高位接力回测状态暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/ledger", response_model=None)
def ledger(trade_date: date | None = Query(default=None, alias="date"),
           month: str | None = Query(default=None)):
    """历史交割单:默认回测模拟(?month=YYYY-MM 切片,默认最新月);?date= 查前推实时成交。"""
    try:
        if trade_date is not None:
            return ok(service.get_forward_ledger(trade_date))
        return ok(service.get_ledger(month))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_LEDGER_UNAVAILABLE", "高位接力交割单暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/sentiment", response_model=None)
def sentiment(trade_date: date = Query(..., alias="date")):
    """情绪:该交易日二接三/三接四及以上(昨日≥2连板)票的竞价与全天结果(交割单/口诀历史票下钻)。"""
    try:
        return ok(service.get_sentiment(trade_date))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_SENTIMENT_UNAVAILABLE", "当日情绪暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/sentiment/month", response_model=None)
def sentiment_month(month: str = Query(..., pattern=r"^\d{4}-\d{2}$")):
    """月度情绪条:当月每个交易日的梯队摘要(最高板/晋级率等,不含逐票);交割单月份联动。"""
    try:
        return ok(service.get_sentiment_month(month))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_SENTIMENT_MONTH_UNAVAILABLE", "当月情绪暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/rules", response_model=None)
def rules():
    """规则契约:打板口诀卡九条(A1~E3,hpr-v4.0)规则 + 回避清单 + 留档 + 风险声明 + 同花顺条件。"""
    return ok(service.get_rules())


@router.get("/koujue/current", response_model=None)
def koujue_current():
    """获取最新口诀(v7.0 动态口诀组):近12个月弱市组/强市组各自平均收益,高的整组启用。"""
    try:
        return ok(service.get_current_koujue())
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_KOUJUE_UNAVAILABLE", "动态口诀组暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/koujue/trades", response_model=None)
def koujue_trades(
    point: str = Query(..., min_length=1, max_length=8),
    sub: str | None = Query(default=None, max_length=20),
):
    """规则页点口诀:该口诀历史命中逐笔(回测事件动态重算,支持子项过滤)。"""
    try:
        return ok(service.get_koujue_trades(point, sub))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_KOUJUE_TRADES_UNAVAILABLE", "口诀历史票暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/quiz/overview", response_model=None)
def quiz_overview():
    """答题训练题库:年→月题数分布(年份选择/月份格子用;题库未生成→unavailable)。"""
    try:
        return ok(service.get_quiz_overview())
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_QUIZ_UNAVAILABLE", "高位接力答题题库暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/quiz/questions", response_model=None)
def quiz_questions(month: str = Query(..., pattern=r"^\d{4}-\d{2}$")):
    """答题训练题目:该月全部题目一次下发(含截断K线/答案/讲解;前端本地判分)。"""
    try:
        return ok(service.get_quiz_questions(month))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_QUIZ_UNAVAILABLE", "高位接力答题题库暂时不可用",
            {"reason": exc.__class__.__name__}))


@router.get("/quiz/mixed", response_model=None)
def quiz_mixed(year: str | None = Query(None, pattern=r"^\d{4}(,\d{4})*$"),
               era: str | None = Query(None, pattern=r"^(weak|strong|current)$")):
    """综合挑战卷:六条口诀每条随机2道好票+21道陷阱差票(阴阳反串/形态接近/
    毒段三等分),每次调用重抽不重样,全卷乱序;year 指定=只在该年抽,
    逗号分隔=多选年份一起综合(v7.5);
    era(v7.2 时代抽题,优先于 year,按年份段):weak=2020-22,strong=2023 起;
    current(v7.33 当前口径卷):按当前动态口诀组抽题(组=strong 只抽强市月题/
    weak 只抽弱市月题),响应 era_group=本卷实际口径。"""
    try:
        return ok(service.get_quiz_mixed(year, era))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content=fail(
            "HPR_QUIZ_UNAVAILABLE", "高位接力答题题库暂时不可用",
            {"reason": exc.__class__.__name__}))
