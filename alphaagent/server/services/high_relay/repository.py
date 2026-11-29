"""高位接力打板持久层:池/信号/扫描轨道/回测报告的读写。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timezone

from sqlalchemy import delete, desc, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from alphaagent.server.db import schema
from alphaagent.server.db.session import get_engine, session_scope

_SIGNAL_PK = ("trade_date", "vt_symbol")


# ── 首触板时间(复用 w2s_touch_times 全市场通用心跳表;只读+同口径增量写) ──

def load_touch_map() -> dict[tuple[str, date], str]:
    """全表 → {(vt_symbol, D0日): 'HH:MM'}(15mK周期末刻); 行数~数千,直接全读。"""
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        rows = session.execute(select(
            schema.w2s_touch_times.c.vt_symbol,
            schema.w2s_touch_times.c.trade_date,
            schema.w2s_touch_times.c.touch,
        )).all()
    return {(str(v), d): str(t) for v, d, t in rows}


def load_exact_touch_map() -> dict[tuple[str, date], str]:
    """涨停池归档的秒级首封时间;zt/zbgc同键取最早,只作历史顺序复核。"""
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        rows = session.execute(select(
            schema.limit_up_pool_snapshots.c.vt_symbol,
            schema.limit_up_pool_snapshots.c.trade_date,
            schema.limit_up_pool_snapshots.c.first_limit_time,
        ).where(schema.limit_up_pool_snapshots.c.pool_type.in_(["zt", "zbgc"]))
         .where(schema.limit_up_pool_snapshots.c.first_limit_time.is_not(None))).all()
    out: dict[tuple[str, date], str] = {}
    for vt, day, touch in rows:
        key = (str(vt), day)
        text = str(touch)
        if key not in out or text < out[key]:
            out[key] = text
    return out


def upsert_touch_times(rows: list[Mapping[str, object]]) -> int:
    """幂等批量写入 {(vt_symbol, trade_date, touch, source)}; 同键 zt_pool 覆盖 pytdx(更新鲜)。"""
    if not rows:
        return 0
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        for r in rows:
            stmt = pg_insert(schema.w2s_touch_times).values(
                vt_symbol=str(r["vt_symbol"]), trade_date=r["trade_date"],
                touch=str(r["touch"]), source=str(r.get("source", "zt_pool")))
            stmt = stmt.on_conflict_do_update(
                index_elements=["vt_symbol", "trade_date"],
                set_={"touch": stmt.excluded.touch, "source": stmt.excluded.source})
            session.execute(stmt)
    return len(rows)


# ── 盘前池 ──

def save_pool(exec_date: date, entries: list[Mapping[str, object]], rules_version: str) -> int:
    """整覆写某执行日的池(先删后插,幂等)。"""
    schema.ensure_schema_once(get_engine())
    now = datetime.now(timezone.utc)
    with session_scope() as session:
        session.execute(
            delete(schema.hpr_pool_entries)
            .where(schema.hpr_pool_entries.c.trade_date == exec_date)
        )
        for e in entries:
            session.execute(
                pg_insert(schema.hpr_pool_entries).values(
                    trade_date=exec_date,
                    vt_symbol=str(e["vt_symbol"]),
                    name=str(e.get("name") or ""),
                    group4=str(e["group4"]),
                    n_board=int(e["n_board"]),
                    point=str(e.get("point") or "—"),
                    level=str(e.get("level") or "—"),
                    actionable=bool(e.get("actionable")),
                    avoid_static=e.get("avoid_static"),
                    auction_gate=e.get("auction_gate"),
                    action_hint=e.get("action_hint"),
                    prev_close=e.get("prev_close"),
                    limit_price=e.get("limit_price"),
                    foundation_yang=e.get("foundation_yang"),
                    foundation_chg=e.get("foundation_chg"),
                    dist_h60=e.get("dist_h60"),
                    ma_state=e.get("ma_state"),
                    dist_ma10=e.get("dist_ma10"),
                    prior_height=e.get("prior_height"),
                    prior_gap=e.get("prior_gap"),
                    prev_wave60=e.get("prev_wave60"),
                    prev_wave120=e.get("prev_wave120"),
                    chain=e.get("chain"),
                    b1_type=e.get("b1_type"),
                    b2_type=e.get("b2_type"),
                    b3_type=e.get("b3_type"),
                    b1_open=e.get("b1_open"),
                    b2_open=e.get("b2_open"),
                    b3_open=e.get("b3_open"),
                    b1_turn=e.get("b1_turn"),
                    b2_turn=e.get("b2_turn"),
                    b3_turn=e.get("b3_turn"),
                    turn_grad=e.get("turn_grad"),
                    b1_f_turn_ratio=e.get("b1_f_turn_ratio"),
                    pre10_pct=e.get("pre10_pct"),
                    foundation_pose=e.get("foundation_pose"),
                    anchor_pos=e.get("anchor_pos"),
                    anchor_dist=e.get("anchor_dist"),
                    weak_point=str(e.get("weak_point") or "—"),
                    weak_label=e.get("weak_label"),
                    weak_gate=e.get("weak_gate"),
                    weak_hint=e.get("weak_hint"),
                    pair_candidate=bool(e.get("pair_candidate")),
                    pair_gate=e.get("pair_gate"),
                    pair_other_vt_symbol=e.get("pair_other_vt_symbol"),
                    pair_other_b1_turn=e.get("pair_other_b1_turn"),
                    pair_b1_turn=e.get("pair_b1_turn"),
                    triple_candidate=bool(e.get("triple_candidate")),
                    mkt_lim_tm1=e.get("mkt_lim_tm1"),
                    rules_version=rules_version,
                    updated_at=now,
                )
            )
    return len(entries)


def load_pool(trade_date: date) -> list[dict[str, object]]:
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        rows = session.execute(
            select(schema.hpr_pool_entries)
            .where(schema.hpr_pool_entries.c.trade_date == trade_date)
            .order_by(schema.hpr_pool_entries.c.group4,
                      schema.hpr_pool_entries.c.point,
                      schema.hpr_pool_entries.c.vt_symbol)
        ).mappings().all()
    return [dict(r) for r in rows]


def latest_pool_date() -> date | None:
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        value = session.execute(
            select(func.max(schema.hpr_pool_entries.c.trade_date))
        ).scalar_one_or_none()
    return value if isinstance(value, date) else None


def list_pool_dates(limit: int = 250) -> list[str]:
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        rows = session.execute(
            select(schema.hpr_pool_entries.c.trade_date)
            .distinct()
            .order_by(desc(schema.hpr_pool_entries.c.trade_date))
            .limit(limit)
        ).scalars().all()
    return [r.isoformat() for r in rows if isinstance(r, date)]


def pool_sentinel_data(today: date) -> dict[str, object]:
    """池哨兵一次取数:次日池/今日日线/盘后批状态/批内失败任务(get_pool_alert 判定同源)。"""
    from alphaagent.server.services.data_sync import CURRENT_EOD_SCHEDULE_ID  # lazy 防循环

    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        next_pool = session.execute(
            select(schema.hpr_pool_entries.c.trade_date)
            .where(schema.hpr_pool_entries.c.trade_date > today)
            .order_by(desc(schema.hpr_pool_entries.c.trade_date))
            .limit(1)
        ).scalar_one_or_none()
        today_has_bars = session.execute(
            select(schema.stock_daily_bars.c.vt_symbol)
            .where(schema.stock_daily_bars.c.trade_date == today)
            .limit(1)
        ).first() is not None
        batch_row = session.execute(
            select(
                schema.sync_batch_schedules.c.last_status,
                schema.sync_batch_schedules.c.last_started_at,
            )
            .where(schema.sync_batch_schedules.c.id == CURRENT_EOD_SCHEDULE_ID)
        ).first()
        failed_jobs: list[dict[str, object]] = []
        if batch_row is not None and batch_row[1] is not None:
            failed_jobs = [
                {"job_id": str(r[0]), "message": str(r[1] or "")}
                for r in session.execute(
                    select(
                        schema.sync_job_runs.c.job_id,
                        schema.sync_job_runs.c.message,
                    )
                    .where(schema.sync_job_runs.c.finished_at >= batch_row[1])
                    .where(schema.sync_job_runs.c.status == "failed")
                    .order_by(schema.sync_job_runs.c.finished_at)
                    .limit(5)
                ).all()
            ]
    return {
        "next_pool_date": next_pool if isinstance(next_pool, date) else None,
        "today_has_bars": bool(today_has_bars),
        "batch_status": str(batch_row[0]) if batch_row else None,
        "batch_started_at": batch_row[1] if batch_row else None,
        "failed_jobs": failed_jobs,
    }


# ── 信号 ──

def upsert_signal(trade_date: date, vt_symbol: str, **fields: object) -> None:
    """按主键 upsert 一行信号(只写传入字段)。"""
    schema.ensure_schema_once(get_engine())
    now = datetime.now(timezone.utc)
    base = {"trade_date": trade_date, "vt_symbol": vt_symbol,
            "name": str(fields.pop("name", "") or ""),
            "group4": str(fields.pop("group4", "") or ""),
            "point": str(fields.pop("point", "—") or "—"),
            "prev_close": fields.pop("prev_close", None),
            "limit_price": fields.pop("limit_price", None),
            "rules_version": str(fields.pop("rules_version", ""))}
    values = {**{k: v for k, v in base.items() if v is not None}, **fields, "updated_at": now}
    stmt = pg_insert(schema.hpr_signals).values(**values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[schema.hpr_signals.c.trade_date,
                        schema.hpr_signals.c.vt_symbol],
        set_={k: getattr(stmt.excluded, k) for k in values if k not in _SIGNAL_PK},
    )
    with session_scope() as session:
        session.execute(stmt)


def load_signals(trade_date: date) -> list[dict[str, object]]:
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        rows = session.execute(
            select(schema.hpr_signals)
            .where(schema.hpr_signals.c.trade_date == trade_date)
        ).mappings().all()
    return [dict(r) for r in rows]


def load_signal_map(trade_date: date) -> dict[str, dict[str, object]]:
    """vt_symbol → 信号行。"""
    return {str(r["vt_symbol"]): r for r in load_signals(trade_date)}


def load_open_entry_signals() -> list[dict[str, object]]:
    """已买入但未了结(entered/holding/pending_exit)的信号,EOD 逐日推进退出。"""
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        rows = session.execute(
            select(schema.hpr_signals)
            .where(schema.hpr_signals.c.entry_price.is_not(None))
            .where(schema.hpr_signals.c.exit_date.is_(None))
            .where(schema.hpr_signals.c.status.in_(["entered", "holding", "pending_exit"]))
        ).mappings().all()
    return [dict(r) for r in rows]


def load_entered_signals(trade_date: date) -> list[dict[str, object]]:
    return [r for r in load_signals(trade_date) if r.get("entry_price") is not None]


# ── 扫描轨道 ──

def save_scan_run(**fields: object) -> None:
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        session.execute(pg_insert(schema.hpr_live_scan_runs).values(**fields))


def latest_scan_run(trade_date: date) -> dict[str, object] | None:
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        row = session.execute(
            select(schema.hpr_live_scan_runs)
            .where(schema.hpr_live_scan_runs.c.trade_date == trade_date)
            .order_by(desc(schema.hpr_live_scan_runs.c.id))
            .limit(1)
        ).mappings().one_or_none()
    return dict(row) if row else None


# ── 回测报告 ──

def save_backtest_report(rules_version: str, payload: Mapping[str, object]) -> None:
    schema.ensure_schema_once(get_engine())
    now = datetime.now(timezone.utc)
    stmt = pg_insert(schema.hpr_backtest_runs).values(
        id=1, rules_version=rules_version, payload=dict(payload),
        built_at=now, updated_at=now,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[schema.hpr_backtest_runs.c.id],
        set_={"rules_version": rules_version, "payload": dict(payload),
              "built_at": now, "updated_at": now},
    )
    with session_scope() as session:
        session.execute(stmt)


def load_backtest_report(rules_version: str) -> dict[str, object] | None:
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        row = session.execute(
            select(schema.hpr_backtest_runs.c.rules_version,
                   schema.hpr_backtest_runs.c.built_at,
                   schema.hpr_backtest_runs.c.payload)
            .where(schema.hpr_backtest_runs.c.id == 1)
        ).mappings().one_or_none()
    if row is None or str(row["rules_version"]) != rules_version:
        return None
    payload = row["payload"]
    if not isinstance(payload, Mapping):
        return None
    result = dict(payload)
    result["built_at"] = row["built_at"].isoformat() if row["built_at"] else None
    return result


def create_rebuild_run(source: str, rules_version: str) -> int:
    schema.ensure_schema_once(get_engine())
    now = datetime.now(timezone.utc)
    with session_scope() as session:
        run_id = session.execute(
            pg_insert(schema.hpr_backtest_rebuild_runs).values(
                source=source, status="queued", stage="排队中",
                rules_version=rules_version, requested_at=now,
            ).returning(schema.hpr_backtest_rebuild_runs.c.id)
        ).scalar_one()
    return int(run_id)


def update_rebuild_run(run_id: int, **fields: object) -> None:
    fields.setdefault("updated_at", datetime.now(timezone.utc))
    with session_scope() as session:
        session.execute(
            update(schema.hpr_backtest_rebuild_runs)
            .where(schema.hpr_backtest_rebuild_runs.c.id == run_id)
            .values(**fields)
        )


def latest_rebuild_run() -> dict[str, object] | None:
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        row = session.execute(
            select(schema.hpr_backtest_rebuild_runs)
            .order_by(desc(schema.hpr_backtest_rebuild_runs.c.id))
            .limit(1)
        ).mappings().one_or_none()
    return dict(row) if row else None


def latest_successful_rebuild_run() -> dict[str, object] | None:
    """最近一次成功重算(worker 新鲜度自检用:成功日落后于最新完整日线即补算)。"""
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        row = session.execute(
            select(schema.hpr_backtest_rebuild_runs)
            .where(schema.hpr_backtest_rebuild_runs.c.status == "done")
            .order_by(desc(schema.hpr_backtest_rebuild_runs.c.id))
            .limit(1)
        ).mappings().one_or_none()
    return dict(row) if row else None


# ── 答题训练题库(随回测重建整表替换;API 只读) ──

def save_quiz_questions(rules_version: str, rows: list[Mapping[str, object]]) -> int:
    """整表替换题库(单事务 delete-all + 逐行写入;幂等)。"""
    schema.ensure_schema_once(get_engine())
    with session_scope() as session:
        session.execute(delete(schema.hpr_quiz_questions))
        for row in rows:
            session.execute(
                pg_insert(schema.hpr_quiz_questions).values(
                    decision_date=row["decision_date"],
                    vt_symbol=row["vt_symbol"],
                    year=row["year"],
                    month=row["month"],
                    seq=row["seq"],
                    name=row["name"],
                    group4=row["group4"],
                    point=row["point"],
                    ret_pct=row.get("ret_pct"),
                    payload=row["payload"],
                    rules_version=rules_version,
                )
            )
    return len(rows)


def load_quiz_overview() -> dict[str, object]:
    """题库标量聚合:year→month→{total,buy_count,reject_count,dyn_state}+版本。
    dyn_state=v7.3 该月动态组状态(月内唯一,从 payload 抽)——前端年份 chip 分色用。
    v7.8c 暖机月(dyn_state=both,2020-01~07)整月不返回——主人「这种不用出题了,
    月份选择处直接不显示」:历史数据不足判不出哪组好,做题入口全关。"""
    schema.ensure_schema_once(get_engine())
    t = schema.hpr_quiz_questions
    with session_scope() as session:
        # JSON 路径表达式必须复用同一 clause 对象:select 与 group_by 各写一份会
        # 生成不同绑定参数,PG 视为两列 → GroupingError(容器内实测)
        dyn_col = t.c.payload["dyn_state"].astext
        rows = session.execute(
            select(
                t.c.year, t.c.month,
                func.count().label("total"),
                func.count().filter(t.c.point != "—").label("buy_count"),
                func.count().filter(t.c.point == "—").label("reject_count"),
                dyn_col.label("dyn_state"),
            ).group_by(t.c.year, t.c.month, dyn_col
            ).where(dyn_col != 'both').order_by(t.c.year, t.c.month)
        ).mappings().all()
        versions = session.execute(
            select(t.c.rules_version).distinct()
        ).scalars().all()
    return {"months": [dict(r) for r in rows],
            "rules_versions": [str(v) for v in versions]}


def load_quiz_questions(month: str) -> list[dict[str, object]]:
    """该月全部题目 payload,按 seq 升序。v7.8c 暖机月(dyn_state=both)不出题。"""
    schema.ensure_schema_once(get_engine())
    t = schema.hpr_quiz_questions
    with session_scope() as session:
        rows = session.execute(
            select(t.c.payload).where(
                t.c.month == month,
                t.c.payload["dyn_state"].astext != "both",
            ).order_by(t.c.seq)
        ).scalars().all()
    return [dict(r) for r in rows if isinstance(r, Mapping)]


def quiz_bank_status() -> dict[str, object]:
    """{rules_version, count}(reconcile 自检:版本漂移/空表→触发重建)。"""
    schema.ensure_schema_once(get_engine())
    t = schema.hpr_quiz_questions
    with session_scope() as session:
        versions = session.execute(select(t.c.rules_version).distinct()).scalars().all()
        count = session.execute(select(func.count()).select_from(t)).scalar_one()
    return {"rules_versions": [str(v) for v in versions], "count": int(count)}


def load_quiz_mix_projection(years: list[str] | None = None,
                             era: str | None = None,
                             dyn_state: str | None = None) -> list[dict[str, object]]:
    """综合挑战卷抽题投影:[{decision_date, vt_symbol, point, trap_kind}](轻量,
    trap_kind 从 payload.explain JSON 抽取,命中题为 NULL→None;不读K线大字段)。
    years 非空时只抽这些年(主人定:按年份练市场环境,2023熊尾/2024牛市/2025-26
    结构牛;v7.5 起支持多选年份一起综合答题);
    era 优先于 years,按年份段过滤(与抽题范围 chip 文案一致;v7.2 旧实现按月状态
    in_(strong,both) 会把 2020-01~06 暖机双开段混进「强市时代 23 起」——主人做题
    撞 2020-02 双开题报障):weak=2020-22,strong=2023 起(该段内的弱市组题照抽,
    题上组别 chip 会如实标注);
    dyn_state(v7.33 当前口径卷,主人2026-11-09拍板「按当前动态口径抽题」)优先于
    era/years:按题库物化的月组状态精确过滤(weak|strong),比 era 年份段更纯——
    2023-01~08 的题月状态=weak,不会再混进强市口径卷(判分/讲解本就按当月组
    打好标,抽题层过滤即可);暖机 both 排除逻辑不变。"""
    schema.ensure_schema_once(get_engine())
    t = schema.hpr_quiz_questions
    stmt = select(t.c.decision_date, t.c.vt_symbol, t.c.point,
                  t.c.payload["explain"]["trap_kind"].astext.label("trap_kind"))
    # v7.8c 暖机月(dyn_state=both,2020-01~07)全部题不出卷——主人「这种不用出题了:
    # 历史数据不够判不出哪组好,两组都开失败率陡升(八条16笔38%/-3.88,K系虽有73%但
    # 暖机月判定本身不可靠);未来12月窗口永远满不会再双开,练这些题没有价值」。
    # 月度题/overview 同步过滤(月度入口整月不显示)
    stmt = stmt.where(t.c.payload["dyn_state"].astext != "both")
    if dyn_state:
        stmt = stmt.where(t.c.payload["dyn_state"].astext == dyn_state)
    elif era == "weak":
        stmt = stmt.where(t.c.year.in_(("2020", "2021", "2022")))
    elif era == "strong":
        stmt = stmt.where(t.c.year >= "2023")
    elif years:
        stmt = stmt.where(t.c.year.in_(years))
    with session_scope() as session:
        rows = session.execute(stmt).mappings().all()
    return [dict(r) for r in rows]


def load_quiz_questions_by_keys(keys: list[tuple]) -> list[dict[str, object]]:
    """按 (decision_date, vt_symbol) 主键批量拉完整 payload(综合挑战卷用)。"""
    if not keys:
        return []
    schema.ensure_schema_once(get_engine())
    t = schema.hpr_quiz_questions
    with session_scope() as session:
        rows = session.execute(
            select(t.c.payload).where(
                tuple_(t.c.decision_date, t.c.vt_symbol).in_(keys))
        ).scalars().all()
    return [dict(r) for r in rows if isinstance(r, Mapping)]
