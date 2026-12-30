"""连板复盘 API: 复盘页单页 payload + 盘中实时五池 live 分流 + 进程缓存。

- GET /api/lianban/review?date=YYYY-MM-DD —— 显式 date: 中国时区当日且无当日
  zt 归档行 → live 分流(实时池空/疑似昨日快照 → 404, 源不可用 → 503,
  不回落 —— 用户明确点了日期就该看到"没数据"); 否则 final/rebuild。
  date 缺省 = 「打开复盘页=今日」语义: 今日是周一~周五 → 先试今日(已归档
  → final; 未归档 → live 窗口内试 live, 实时池 zt 非空且通过指纹闸 →
  live 返回); 今日无数据(窗口外/实时池空/疑似快照/源不可用) → 回落最近
  有数据日 final/rebuild, 并在 payload data_quality 加 "fallback_from":
  今日日期 标注隐含请求日无数据; 今日是周末 → 直接最近有数据日(不标
  fallback_from; 法定节假日无法判别, 由指纹闸兜底识别昨日快照后回落)。
- live 数据诚实性两道闸(东财涨停池在非交易时段返回最近交易日快照, 且
  payload 无日期自标注字段, 不能冒充"今日盘中数据"):
  1. 时间闸: live 在北京时间 >= 09:25 启用(集合竞价结束涨停池开始有
     数据; 无右端——stock_ztb_em 按日期查询, 交易日收盘后任意时刻查
     今日都返回当日完整名单, eod 归档落库后 final 自动接管, 归档失败
     的深夜仍可看今日 live)。09:25 前: 缺省路径直接回落(不试 live),
     显式 ?date=今日 → 404。
  2. 指纹闸(兜节假日/边缘): 实时 zt 池 vt_symbol 集合与最近归档日的 zt
     名单完全一致 → 判定为最近交易日快照 → 缺省回落 / 显式 404。盘中真实
     滚动名单必然与昨日归档不同, 收盘后整理窗口是今日完整数据 vs 昨日
     归档也不同, 两场景自然过闸。
- live 分流: AkShareAdapter().limit_up_pools(per_pool_limit=None 全量,
  适配器 TTL 缓存保护, 前端 30s 轮询不会打爆东财), 经 archive.pool_row
  映射成归档行形状后 build_review(pool_rows_override=...) 走 final 同路径
  聚合, payload mode="live" + data_quality.live=True。核心池(zt/zbgc/dtgc)
  不可用或实时源异常 → 显式请求 503(缺任一核心池家数/封板率必然失真);
  zt_previous/strong 不可用 → 降级空池 + data_quality.missing 标
  "pool:<type>"。live payload 的 indices 指数条用 get_indices() 实时行情
  填补(当日日线收盘后才落库, 盘中库里全 null), 实时接口异常则保留
  null 降级不阻塞 live。
- GET /api/lianban/dates —— 可复盘交易日(归档 ∪ 重建, 降序, 限 400)。
- GET /api/lianban/projection?date=YYYY-MM-DD —— 明日推演(同景统计): 与
  当日同情绪阶段+同上证年线位置的历史日的次日表现(上涨概率/均值/次日
  阶段分布/温度变化/同景日期清单); date 缺省 = 最新有 sentiment point 的
  日期; 无历史 → ok 骨架 status=insufficient_data; 60s 进程缓存(盘后数据
  一天一变)。
- GET /api/lianban/ladder-history?days=60 —— 连板天梯历史(研究型): 近 N
  个有涨停交易日的梯队 matrix / 窗口晋级率 promotion_matrix / 每日龙头
  leaders; days 合法区间 [5, 250] 由 FastAPI 校验(越界 422); 无数据返回
  ok 空结构(dates=[], matrix=[]); 窗口数据量小(两次索引查询 + Python
  聚合), as_of=今日时当日晚间 rebuild 后会变, 不引入缓存。
- 进程缓存: final/rebuild 且 trade_date < 今日的 payload 不可变 →
  review_payload_cache 长 TTL 兜底 P95; live 与"今日 final"不缓存。
  缓存 key 带该日两表 max(updated_at) 版本戳(每次请求两条索引轻查询,
  含命中路径), 任何进程落库后版本变 → 自然 miss 回源, 正确性不依赖
  跨进程的 invalidate 调用; invalidate_lianban_cache() 仍在
  data_sync.py runner 接线作同进程防御。
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from alphaagent.data_sources.akshare_adapter import AkShareAdapter
from alphaagent.market.cache import TTLCache
from alphaagent.server.core.responses import fail, ok
from alphaagent.server.db import schema as db_schema
from alphaagent.server.db.session import is_database_configured, session_scope
from alphaagent.server.services.lianban import archive as archive_module
from alphaagent.server.services.lianban.ladder_history import ladder_history
from alphaagent.server.services.lianban.projection import (
    empty_projection_payload,
    latest_sentiment_point_date,
    same_scene_projection,
)
from alphaagent.server.services.lianban.review import ReviewNotFound, build_review
from alphaagent.server.services.lianban.review_cache import (
    REVIEW_CACHE_TTL_SECONDS,
    review_cache_key,
    review_payload_cache,
    version_stamp,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/lianban", tags=["lianban"])

SHANGHAI = ZoneInfo("Asia/Shanghai")

_DATES_LIMIT = 400
# 明日推演: 盘后数据一天一变(sentiment 重建 + 指数日线同步后内容才变),
# 60s 短 TTL 进程缓存兜底刷新抖动; 缓存 key 带解析后的目标日期。
_PROJECTION_CACHE_TTL_SECONDS = 60
projection_cache: TTLCache = TTLCache(max_items=200)
# live 分流核心池: 缺任一整页家数/封板率失真 → 显式请求 503 / 缺省请求回落。
_LIVE_CORE_POOLS = ("zt", "zbgc", "dtgc")
# live 时间闸(北京时间): 仅左端 09:25——集合竞价结束涨停池开始填充, 之前
# 东财无今日数据(试也是空)。**无右端**: stock_ztb_em 是按日期查询接口
# (backfill 回补 14 日历史实证), 交易日收盘后任意时刻查今日都返回当日
# 完整名单, eod 归档失败/延迟的深夜也能看今日; 节假日/盘前东财空池
# → None → 回落最近日, 昨日快照冒充由指纹闸兜底。
# (2026-08-14 线上事故: 15:30 右端 + eod 19:00 才归档 → 盘后空窗回落
# 前一日; 先扩 20:00 仍留 eod 失败缺口, 故彻底去右端。)
_LIVE_WINDOW_START = time(9, 25)


def _in_live_window(now: datetime) -> bool:
    """live 时间闸: 北京时间 >= 09:25(集合竞价结束, 今日池开始有数据)。"""
    return now.time() >= _LIVE_WINDOW_START


class _LivePoolsUnavailable(Exception):
    """实时五池不可用: 源异常或核心池缺失; detail 透给显式路径的 503。"""

    def __init__(self, detail: dict[str, Any]) -> None:
        super().__init__(str(detail))
        self.detail = detail


def _now_china() -> datetime:
    return datetime.now(SHANGHAI)


def _pool_unavailable(pool: Any) -> bool:
    """池缺失(非 dict)视同不可用, 与归档口径一致。"""
    return not isinstance(pool, dict) or pool.get("status") == "unavailable"


def _has_archived_zt(session, trade_date: date) -> bool:
    """当日是否已有 zt 池归档行(live 分流的判定条件)。"""
    table = db_schema.limit_up_pool_snapshots
    stmt = (
        select(table.c.vt_symbol)
        .where(table.c.trade_date == trade_date, table.c.pool_type == "zt")
        .limit(1)
    )
    return session.execute(stmt).first() is not None


def _latest_review_date(session) -> date | None:
    """最近有数据的交易日: 归档 ∪ 重建两表最大日期取大(与 /dates 口径一致)。"""
    snapshots = db_schema.limit_up_pool_snapshots
    daily = db_schema.stock_limit_up_daily
    pool_max = session.execute(select(func.max(snapshots.c.trade_date))).scalar()
    daily_max = session.execute(select(func.max(daily.c.trade_date))).scalar()
    candidates = [d for d in (pool_max, daily_max) if d is not None]
    return max(candidates) if candidates else None


def _latest_archived_zt_symbols(session, before: date) -> tuple[date | None, set[str]]:
    """最近归档日(< before)的 zt 名单 vt_symbol 集合(指纹闸比对基准)。

    无归档 → (None, 空集)。一次 max 索引查询 + 一次名单索引查询。
    """
    table = db_schema.limit_up_pool_snapshots
    latest = session.execute(
        select(func.max(table.c.trade_date)).where(table.c.pool_type == "zt")
    ).scalar()
    if latest is None or latest >= before:
        # live 只在该日无归档时触发, 正常 latest < before; 防御: 归档日 >=
        # 目标日时指纹比对无意义(同日复写场景上游已拦截), 直接放行。
        return None, set()
    symbols = session.execute(
        select(table.c.vt_symbol).where(
            table.c.trade_date == latest, table.c.pool_type == "zt"
        )
    ).scalars().all()
    return latest, {str(symbol) for symbol in symbols}


def _map_live_pool_rows(
    target: date, pools_payload: dict[str, Any], source: str
) -> tuple[dict[str, list[dict]], list[str]]:
    """实时五池 items → 归档行形状 override; 返回 (override, 降级池清单)。

    与归档同口径: 按 vt_symbol 去重、空符号剔除; 不可用/缺失的池不进
    override(聚合侧 pools.get(type, []) 自然拿空)并记入降级清单。
    """
    override: dict[str, list[dict]] = {}
    degraded: list[str] = []
    for pool_type in archive_module.POOL_TYPES:
        pool = pools_payload.get(pool_type)
        if _pool_unavailable(pool):
            degraded.append(pool_type)
            continue
        rows: list[dict] = []
        seen: set[str] = set()
        for item in pool.get("items") or []:
            vt_symbol = str(item.get("vt_symbol") or "").strip()
            if not vt_symbol or vt_symbol in seen:
                continue
            seen.add(vt_symbol)
            rows.append(archive_module.pool_row(target, pool_type, item, source))
        override[pool_type] = rows
    return override, degraded


def _live_pool_rows(target: date) -> tuple[dict[str, list[dict]], list[str]]:
    """拉实时五池并映射为归档行 override; 失败抛 _LivePoolsUnavailable。"""
    try:
        payload = AkShareAdapter().limit_up_pools(
            target.strftime("%Y%m%d"), per_pool_limit=None
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("lianban live pools fetch failed: %s", exc, exc_info=True)
        raise _LivePoolsUnavailable({"reason": exc.__class__.__name__}) from exc
    pools_payload = payload.get("pools") or {}
    core_down = [
        pool_type
        for pool_type in _LIVE_CORE_POOLS
        if _pool_unavailable(pools_payload.get(pool_type))
    ]
    if core_down:
        raise _LivePoolsUnavailable({"pools": core_down})
    source = str(payload.get("source") or archive_module.DEFAULT_SOURCE)
    return _map_live_pool_rows(target, pools_payload, source)


def _fill_live_indices(payload: dict) -> None:
    """live 盘中指数条实时化: 当日日线收盘后才落库, review 的 indices 盘中
    六格全 null, 这里用适配器实时指数行情(get_indices 覆盖 INDEX_SYMBOLS
    全 9 个, 自带 TTL 缓存)按 vt_symbol 映射填补 change_pct。

    实时接口异常 → 保留 null 降级(不阻塞 live); 某指数实时行情缺失/涨幅
    为 None → 该格保持原样。填补成功的格同步摘掉 missing 里的
    "indices:<key>" 标注, 避免前端把有数据的格渲染成缺失。
    """
    indices = payload.get("indices")
    if not isinstance(indices, list):
        return
    try:
        quotes = AkShareAdapter().get_indices()
    except Exception as exc:  # noqa: BLE001
        logger.warning("lianban live indices fetch failed: %s", exc, exc_info=True)
        return
    by_vt_symbol = {
        str(getattr(quote, "vt_symbol", "")): quote for quote in quotes
    }
    filled_keys: set[str] = set()
    for entry in indices:
        if not isinstance(entry, dict):
            continue
        quote = by_vt_symbol.get(str(entry.get("vt_symbol") or ""))
        change_pct = getattr(quote, "change_pct", None) if quote else None
        if change_pct is None:
            continue
        entry["change_pct"] = change_pct
        key = entry.get("key")
        if key:
            filled_keys.add(str(key))
    if filled_keys:
        missing = payload.get("data_quality", {}).get("missing")
        if isinstance(missing, list):
            missing[:] = [
                item for item in missing
                if not (isinstance(item, str) and item.startswith("indices:")
                        and item.removeprefix("indices:") in filled_keys)
            ]


def _live_payload(session, target: date) -> dict | None:
    """live 全路径聚合; 实时 zt 池为空或未过指纹闸 → None(调用方决定
    404 或回落)。

    Raises:
        _LivePoolsUnavailable: 实时源异常或核心池不可用。
    """
    override, degraded = _live_pool_rows(target)
    zt_symbols = {str(row["vt_symbol"]) for row in override.get("zt", [])}
    if zt_symbols:
        # 指纹闸: 与最近归档日 zt 名单完全一致 → 东财返回的是最近交易日
        # 快照(非交易时段/节假日), 不能冒充今日盘中数据。
        archived_date, archived_symbols = _latest_archived_zt_symbols(
            session, target
        )
        if archived_symbols and zt_symbols == archived_symbols:
            logger.info(
                "lianban live zt pool matches %s archived snapshot (%d symbols); "
                "treat as stale snapshot for %s",
                archived_date,
                len(zt_symbols),
                target,
            )
            return None
    try:
        payload = build_review(session, target, pool_rows_override=override)
    except ReviewNotFound:
        return None
    _fill_live_indices(payload)
    if degraded:
        missing = payload["data_quality"]["missing"]
        missing.extend(f"pool:{pool_type}" for pool_type in degraded)
    return payload


def _data_version(session, target: date) -> tuple[str, str]:
    """该日 归档/重建 两表 max(updated_at) 版本戳(跨进程缓存失效的核心:
    任何进程落库 → 版本变 → key 变 → 自然 miss 回源)。两条走主键/索引的
    轻查询(~1ms), 缓存命中路径也跑; 无数据 → "none"。"""
    snapshots = db_schema.limit_up_pool_snapshots
    daily = db_schema.stock_limit_up_daily
    pool_version = session.execute(
        select(func.max(snapshots.c.updated_at)).where(
            snapshots.c.trade_date == target
        )
    ).scalar()
    daily_version = session.execute(
        select(func.max(daily.c.updated_at)).where(
            daily.c.trade_date == target
        )
    ).scalar()
    return version_stamp(pool_version), version_stamp(daily_version)


def _build_or_cached(session, target: date, today: date) -> dict:
    """历史日期走进程缓存(key 带数据版本戳; get_or_set 命中返回深拷贝,
    调用方加 fallback_from 标注不污染缓存); 今日 final 不缓存(盘后可能
    补偿重归档/重建)。"""
    if target < today:
        version_pool, version_daily = _data_version(session, target)
        return review_payload_cache.get_or_set(
            review_cache_key(target, version_pool, version_daily),
            REVIEW_CACHE_TTL_SECONDS,
            lambda: build_review(session, target),
        )
    return build_review(session, target)


def _explicit_review(session, target: date, now: datetime):
    """显式 ?date= 路径: 今日无归档 → live(时间闸外/空池/疑似快照 → 404,
    源不可用 → 503, 不回落)。"""
    today = now.date()
    if target == today and not _has_archived_zt(session, target):
        if not _in_live_window(now):
            raise ReviewNotFound(
                f"复盘数据不存在: {target.isoformat()}"
                "(今日实时数据仅在 09:25 之后提供)"
            )
        try:
            payload = _live_payload(session, target)
        except _LivePoolsUnavailable as exc:
            return JSONResponse(
                status_code=503,
                content=fail(
                    "LIANBAN_LIVE_UNAVAILABLE",
                    "连板实时涨停池暂时不可用，请稍后刷新。",
                    exc.detail,
                ),
            )
        if payload is None:
            raise ReviewNotFound(
                f"复盘数据不存在: {target.isoformat()}(实时涨停池为空或为最近交易日快照)"
            )
        return ok(payload)
    return ok(_build_or_cached(session, target, today))


def _default_review(session, now: datetime):
    """缺省日期路径: 「打开复盘页=今日」。工作日先试今日(归档 final →
    时间闸内试 live), 今日无数据(窗外/空池/疑似快照/源不可用)回落最近
    有数据日并标 fallback_from; 周末直接最近日(不标 fallback_from)。"""
    today = now.date()
    fallback_from: date | None = None
    if today.weekday() < 5:
        if _has_archived_zt(session, today):
            return ok(build_review(session, today))  # 今日 final 不缓存
        fallback_from = today  # 工作日且无今日归档: 隐含请求的是今日
        if _in_live_window(now):
            try:
                payload = _live_payload(session, today)
            except _LivePoolsUnavailable:
                payload = None
            if payload is not None:
                return ok(payload)
    target = _latest_review_date(session)
    if target is None:
        raise ReviewNotFound("复盘数据不存在: 无任何涨停池归档或日线重建")
    payload = _build_or_cached(session, target, today)
    if fallback_from is not None and target != today:
        payload["data_quality"]["fallback_from"] = today.isoformat()
    return ok(payload)


@router.get("/review", response_model=None)
def lianban_review(trade_date: date | None = Query(default=None, alias="date")):
    """复盘页单页 payload; date 非法格式由 FastAPI 校验转 422。"""
    if not is_database_configured():
        return JSONResponse(
            status_code=503,
            content=fail("LIANBAN_DB_UNAVAILABLE", "数据库未配置，连板复盘不可用。"),
        )
    now = _now_china()
    try:
        with session_scope() as session:
            if trade_date is not None:
                return _explicit_review(session, trade_date, now)
            return _default_review(session, now)
    except ReviewNotFound as exc:
        return JSONResponse(
            status_code=404,
            content=fail("REVIEW_NOT_FOUND", str(exc)),
        )


@router.get("/pool-archive", response_model=None)
def lianban_pool_archive(trade_date: date = Query(alias="date")):
    """读取本地五池归档并映射成东财 push2ex 原生字段（供历史复盘超在线窗口兜底）。"""
    kind_to_pool = {"ZTPool": "zt", "ZBPool": "zbgc", "DTPool": "dtgc", "zt": "zt", "zbgc": "zbgc", "dtgc": "dtgc"}

    def _clock_int(s: str | None) -> int | None:
        if not s:
            return None
        digits = "".join(ch for ch in str(s) if ch.isdigit())
        return int(digits[:6]) if len(digits) >= 4 else None

    out: dict[str, list[dict[str, Any]]] = {"ZTPool": [], "ZBPool": [], "DTPool": []}
    if not is_database_configured():
        return ok({"date": trade_date.isoformat(), "pools": out})
    with session_scope() as session:
        rows = session.execute(
            select(db_schema.limit_up_pool_snapshots).where(
                db_schema.limit_up_pool_snapshots.c.trade_date == trade_date,
                db_schema.limit_up_pool_snapshots.c.pool_type.in_(["zt", "zbgc", "dtgc"]),
            )
        ).all()
    pool_to_kind = {v: k for k, v in kind_to_pool.items() if k in ("ZTPool", "ZBPool", "DTPool")}
    for r in rows:
        pt = r.pool_type
        code = str(r.vt_symbol).split(".")[0]
        close = float(r.close_price or 0)
        pct = float(r.change_pct or 0)
        prev_close = close / (1.0 + pct / 100.0) if pct != -100 else close
        ztp = round(prev_close * 1.1 + 1e-9, 2)
        item = {
            "c": code,
            "n": r.name or code,
            "lbc": int(r.limit_up_count or 1) if pt == "zt" else 0,
            "p": int(round(close * 1000)),
            "zdp": pct,
            "ztp": int(round(ztp * 1000)),
            "fbt": _clock_int(r.first_limit_time),
            "lbt": _clock_int(r.last_limit_time),
            "zbc": int(r.break_count or 0),
            "fund": r.limit_amount,
            "hs": r.turnover_rate,
            "amount": r.amount,
            "ltsz": (r.raw or {}).get("流通市值") if isinstance(r.raw, dict) else None,
            "zttj": {"days": r.limit_stat_days or 1, "ct": r.limit_stat_boards or 1} if pt != "dtgc" else None,
            "days": r.limit_stat_days if pt == "dtgc" else None,
            "oc": r.break_count if pt == "dtgc" else None,
            "hybk": r.industry,
        }
        key = pool_to_kind.get(pt)
        if key:
            out[key].append(item)
    return ok({"date": trade_date.isoformat(), "pools": out})


def _build_pre_reversal_items(
    lu_rows: list[tuple],
    bars_by_sym: dict[str, list[tuple]],
    info_by_sym: dict[str, tuple[str, str]],
    strong_codes: set[str],
    recent_days: int,
    limit: int,
) -> list[dict[str, Any]]:
    """纯函数：从近 recent_days 日涨停但 D 日未涨停的股票中筛预反包候选并计算企稳/换手特征。

    lu_rows: (vt_symbol, trade_date, is_limit_up) 按日期无序可，内部自行排序（已截断到 <= D）。
    bars_by_sym: vt_symbol -> [(trade_date, o, h, l, c, turnover_rate, amount), ...] 严格 <= D。
    """
    by_sym_lu: dict[str, dict[date, bool]] = {}
    all_dates: set[date] = set()
    for vt, td, is_lu in lu_rows:
        by_sym_lu.setdefault(vt, {})[td] = bool(is_lu)
        all_dates.add(td)
    days_sorted = sorted(all_dates)
    if not days_sorted:
        return []
    d_eff = days_sorted[-1]
    prior_window = [d for d in days_sorted if d < d_eff][-recent_days:]
    if not prior_window:
        return []

    out: list[dict[str, Any]] = []
    for vt, lu_map in by_sym_lu.items():
        if lu_map.get(d_eff, False):
            continue  # D 日已涨停的归入口 A，不进预反包池
        win_lu = [d for d in prior_window if lu_map.get(d, False)]
        if not win_lu:
            continue  # 近窗口内无涨停记录，无辨识度
        info = info_by_sym.get(vt)
        if not info:
            continue
        name, industry = info
        if "ST" in name or "退" in name:
            continue
        code = vt.split(".")[0]
        if not (code.startswith("60") or code.startswith("00")):
            continue
        bars = [b for b in bars_by_sym.get(vt, []) if b[0] <= d_eff]
        if len(bars) < 6:
            continue
        bars.sort(key=lambda x: x[0])
        last_bar = bars[-1]
        if last_bar[0] != d_eff:
            continue
        prev_c = bars[-2][4]
        closes = [b[4] for b in bars[-5:]]
        ma5 = sum(closes) / len(closes)
        c5_ref = bars[-6][4]
        pct_d = (last_bar[4] / prev_c - 1) * 100 if prev_c else 0.0
        ret5 = (last_bar[4] / c5_ref - 1) * 100 if c5_ref else 0.0
        is_strong = code in strong_codes or vt in strong_codes
        above_ma5 = last_bar[4] >= ma5
        item = {
            "code": code, "vt_symbol": vt, "name": name, "industry": industry or "",
            "d_close": round(last_bar[4], 2), "d_pct_chg": round(pct_d, 2),
            "turnover_pct": round(last_bar[5], 2) if last_bar[5] is not None else None,
            "amount_yi": round(last_bar[6] / 1e8, 2) if last_bar[6] is not None else None,
            "ma5": round(ma5, 2), "above_ma5": above_ma5, "ret_5d_pct": round(ret5, 2),
            "lu_count_in_window": len(win_lu), "last_lu_date": max(win_lu).isoformat(),
            "in_strong_pool": is_strong,
        }
        # 简单企稳评分排序键：强势池/站上MA5/近期涨停次数/成交额（只用于排序输出，供模型自行判断）
        score = (2 if is_strong else 0) + (1 if above_ma5 else 0) + min(len(win_lu), 3) + (1 if pct_d > 0 else 0)
        item["_rank"] = (score, item["amount_yi"] or 0)
        out.append(item)
    out.sort(key=lambda x: x["_rank"], reverse=True)
    for x in out:
        x.pop("_rank", None)
    return out[:limit]


@router.get("/pre-reversal-pool", response_model=None)
def lianban_pre_reversal_pool(
    trade_date: date = Query(alias="date"),
    limit: int = Query(default=40, ge=10, le=120),
    recent_days: int = Query(default=10, ge=3, le=20),
):
    """预反包/预启动候选池（入口 B 数据源）：近 N 日有涨停但 D 日未涨停的主板非 ST 股及 D 日企稳特征。

    严格只用 <= 指定 date 的数据；若 date 非交易日则回退至 <= date 最近交易日，绝不取未来日期。
    """
    if not is_database_configured():
        return JSONResponse(status_code=503, content=fail("DB_UNAVAILABLE", "数据库未配置", {}))
    lu_t = db_schema.stock_limit_up_daily
    bt = db_schema.stock_daily_bars
    st_t = db_schema.stocks
    pt = db_schema.limit_up_pool_snapshots
    d_start = trade_date - timedelta(days=45)
    with session_scope() as session:
        lrows = session.execute(
            select(lu_t.c.vt_symbol, lu_t.c.trade_date, lu_t.c.is_limit_up)
            .where(lu_t.c.trade_date >= d_start, lu_t.c.trade_date <= trade_date)
        ).all()
        valid_dates = sorted({r.trade_date for r in lrows})
        if not valid_dates:
            return ok({"date": trade_date.isoformat(), "resolved_date": None, "items": [], "note": "指定日期前无本地行情数据"})
        d_eff = valid_dates[-1]
        # 用全部交易日历（不只涨停表，涨停表包含全市场所以交易日完整）算窗口
        d_start_win = d_eff - timedelta(days=max(45, recent_days * 4))
        lrows = session.execute(
            select(lu_t.c.vt_symbol, lu_t.c.trade_date, lu_t.c.is_limit_up)
            .where(lu_t.c.trade_date >= d_start_win, lu_t.c.trade_date <= d_eff)
        ).all()
        days_sorted = sorted({r.trade_date for r in lrows if r.trade_date <= d_eff})
        prior_days = [d for d in days_sorted if d < d_eff][-recent_days:]
        first_prior = prior_days[0] if prior_days else d_eff
        by_sym_lu: dict[str, set[date]] = {}
        d_day_has_lu: set[str] = set()
        for vt, td, is_lu in lrows:
            if not is_lu:
                continue
            by_sym_lu.setdefault(vt, set()).add(td)
            if td == d_eff:
                d_day_has_lu.add(vt)
        cand_vts = [
            vt for vt, sset in by_sym_lu.items()
            if any(first_prior <= td < d_eff for td in sset) and vt not in d_day_has_lu
        ]
        # 主板代码过滤（vt_symbol 前缀 60/00）
        cand_vts = [v for v in cand_vts if v.split(".")[0].startswith(("60", "00"))]
        if not cand_vts:
            return ok({"date": trade_date.isoformat(), "resolved_date": d_eff.isoformat(), "items": []})

        # 股票名称行业（stocks 表部分 vt_symbol 后缀为 .SSE/.SZSE 与 lu 表一致）
        srows = session.execute(select(st_t.c.vt_symbol, st_t.c.name, st_t.c.industry).where(st_t.c.vt_symbol.in_(cand_vts))).all()
        # stocks.industry 常为空，用本地池快照最近一条非空行业兜底（<= d_eff 无未来数据）
        pool_ind_rows = session.execute(
            select(pt.c.vt_symbol, pt.c.industry, pt.c.trade_date)
            .where(pt.c.trade_date <= d_eff, pt.c.trade_date >= d_eff - timedelta(days=40), pt.c.vt_symbol.in_(cand_vts))
            .order_by(pt.c.trade_date.desc())
        ).all()
        pool_ind_map: dict[str, str] = {}
        for r in pool_ind_rows:
            if r.industry and r.vt_symbol not in pool_ind_map:
                pool_ind_map[r.vt_symbol] = str(r.industry)
        info_by_sym = {
            r.vt_symbol: (str(r.name or ""), (str(r.industry) if r.industry else pool_ind_map.get(r.vt_symbol, "")) or "")
            for r in srows
        }
        cand_vts = [v for v in cand_vts if v in info_by_sym]

        # 每只票取最近 65 根日线用于 MA5/上市天数判断与最近 6 根计算
        brows = session.execute(
            select(bt.c.vt_symbol, bt.c.trade_date, bt.c.open_price, bt.c.high_price, bt.c.low_price, bt.c.close_price, bt.c.turnover_rate, bt.c.turnover)
            .where(bt.c.trade_date >= d_eff - timedelta(days=110), bt.c.trade_date <= d_eff, bt.c.vt_symbol.in_(cand_vts))
            .order_by(bt.c.trade_date)
        ).all()
        bars_by_sym: dict[str, list[tuple]] = {}
        for r in brows:
            bars_by_sym.setdefault(r.vt_symbol, []).append((
                r.trade_date, float(r.open_price), float(r.high_price), float(r.low_price), float(r.close_price),
                float(r.turnover_rate) if r.turnover_rate is not None else None,
                float(r.turnover) if r.turnover is not None else None,
            ))
        # 上市 >60 交易日过滤：窗口内有 >65 根 bars 才保留（宽松防次新，极端停牌影响极小）
        cand_vts = [v for v in cand_vts if len(bars_by_sym.get(v, [])) >= 65]

        strong_rows = session.execute(
            select(pt.c.vt_symbol).where(pt.c.trade_date == d_eff, pt.c.pool_type == "strong")
        ).all()
        strong_set = {r.vt_symbol for r in strong_rows} | {r.vt_symbol.split(".")[0] for r in strong_rows}

        lu_tuples = []
        for v in cand_vts:
            sset = by_sym_lu.get(v, set())
            for td in days_sorted:
                lu_tuples.append((v, td, td in sset))
        items = _build_pre_reversal_items(lu_tuples, bars_by_sym, info_by_sym, strong_set, recent_days, limit)
    return ok({
        "date": trade_date.isoformat(),
        "resolved_date": d_eff.isoformat(),
        "recent_days": recent_days,
        "total_candidates_before_limit": None,
        "count": len(items),
        "note": "预反包候选：D 日未涨停、近窗口内有涨停记录的主板非 ST 股；指标均取 D 日收盘截面（MA5/换手/成交额/近5日涨幅），无 D 之后数据。入口 B 明日打板价 B 仍须按 D收×1.10 计算（该股明日涨停价）。",
        "items": items,
    })


@router.get("/dates", response_model=None)
def lianban_dates():
    """可复盘交易日列表(归档 ∪ 重建, 降序, 限 400)。"""
    if not is_database_configured():
        return JSONResponse(
            status_code=503,
            content=fail("LIANBAN_DB_UNAVAILABLE", "数据库未配置，连板复盘不可用。"),
        )
    snapshots = db_schema.limit_up_pool_snapshots
    daily = db_schema.stock_limit_up_daily
    with session_scope() as session:
        pool_dates = (
            session.execute(select(snapshots.c.trade_date).distinct()).scalars().all()
        )
        daily_dates = (
            session.execute(select(daily.c.trade_date).distinct()).scalars().all()
        )
    merged = sorted({*pool_dates, *daily_dates}, reverse=True)[:_DATES_LIMIT]
    return ok(
        {
            "dates": [d.isoformat() for d in merged],
            "latest": merged[0].isoformat() if merged else None,
        }
    )


@router.get("/projection", response_model=None)
def lianban_projection(trade_date: date | None = Query(default=None, alias="date")):
    """明日推演(同景统计): 与当日同情绪阶段+同指数年线位置的历史日的次日表现。

    date 缺省 = 最新有 sentiment point 的日期; 非法格式由 FastAPI 校验转 422。
    无任何情绪历史 → ok 骨架 status=insufficient_data(trade_date None)。
    盘后数据一天一变, 60s 进程缓存兜底; get_or_set 命中返回深拷贝。
    """
    if not is_database_configured():
        return JSONResponse(
            status_code=503,
            content=fail(
                "LIANBAN_DB_UNAVAILABLE", "数据库未配置，明日推演不可用。"
            ),
        )
    with session_scope() as session:
        target = trade_date or latest_sentiment_point_date(session)
        if target is None:
            return ok(empty_projection_payload(None))
        return ok(
            projection_cache.get_or_set(
                f"lianban:projection:{target.isoformat()}",
                _PROJECTION_CACHE_TTL_SECONDS,
                lambda: same_scene_projection(session, target),
            )
        )


@router.get("/ladder-history", response_model=None)
def lianban_ladder_history(
    days: int = Query(default=60, ge=5, le=250),
    include_st: bool = Query(default=False),
):
    """连板天梯历史: 近 N 个有涨停交易日的梯队/晋级率/龙头序列。

    days 越界/非整数由 FastAPI 校验转 422; 无数据返回 ok 空结构。
    数据量小(两次索引查询 + Python 聚合), 不引入进程缓存。
    """
    if not is_database_configured():
        return JSONResponse(
            status_code=503,
            content=fail(
                "LIANBAN_DB_UNAVAILABLE", "数据库未配置，连板天梯历史不可用。"
            ),
        )
    with session_scope() as session:
        return ok(ladder_history(session, days=days, include_st=include_st))
