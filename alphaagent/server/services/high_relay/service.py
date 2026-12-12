"""高位接力打板 API 门面:实时推荐 / 回测报告 / 交割单 / 规则契约。"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from alphaagent.server.services.high_relay import (
    backtest as backtest_mod,
    contracts,
    ladder_rule,
    pair_rule,
    pool as pool_mod,
    quiz as quiz_mod,
    repository,
    sentiment as sentiment_mod,
)
from alphaagent.server.services.rebuild_runtime import release_rebuild_memory

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")
_rebuild_lock = threading.Lock()
_rebuild_running = False


class BacktestAlreadyRunningError(RuntimeError):
    """高位接力回测重算已有任务在执行。"""


# ── 实时推荐 ──

def _common_strong_hit(row: dict[str, object]) -> bool:
    """实时行是否命中通用强市分支;有竞价后只认实际落入该分支窗。"""
    candidates = list(row.get("candidates") or [])
    return bool(contracts.common_scheme_candidates(candidates, row.get("auction_pct")))


def get_live(trade_date: date | None = None) -> dict[str, object]:
    """今日池 × 触发状态;指定日期可回看。盘前/盘后均可读(盘后为定版)。

    收盘后(stage=closed)若盘后主链已算出更新的池(次日盘前池),自动切备战视图
    ——主人 2026-09-30 拍板:收盘就能看到下一天的结果,不等 0 点日期翻篇;
    盘中不切(操作今日池);今日终态/持仓回看走日期下拉。"""
    now = datetime.now(SHANGHAI)
    target = trade_date or now.date()
    pool = repository.load_pool(target)
    stale = False
    stage = _session_stage(now)
    if trade_date is None:
        latest = repository.latest_pool_date()
        if latest is not None and latest > target and stage == "closed":
            pool = repository.load_pool(latest)
            target = latest
        elif not pool and latest is not None:
            pool = repository.load_pool(latest)
            target = latest
            stale = True
    signals = repository.load_signal_map(target)
    entries = []
    pool_vts = {str(e["vt_symbol"]) for e in pool}
    for entry in pool:
        entries.append(_live_row(entry, signals.get(str(entry["vt_symbol"]))))
    for vt, sig in signals.items():
        if vt not in pool_vts:
            entries.append(_live_row(None, sig))
    entries.sort(key=_live_sort_key)

    # 动态口诀组(v7.1):按当前启用组标注出手资格——强市组命中/弱市组命中,
    # 只有启用组的命中才是「出手」;另一组的候选保留展示但灰显(未启用)。
    # v7.17 K5常驻:常驻口诀不论当月组都算出手(不再「弱市组未启用」灰显)。
    dyn = current_dyn_group()
    grp = str(dyn["group"])
    active_count = 0
    for e in entries:
        if str(e.get("point")) in contracts.QIBING_POINT_KEYS:
            e["active"] = False
            continue
        strong_hit = bool(e.get("actionable"))
        weak_hit = str(e.get("weak_point") or "—") != "—"
        strong_common = strong_hit and _common_strong_hit(e)
        always_on = contracts.is_common_scheme(str(e.get("weak_point") or ""))
        e["strong_active"] = strong_hit and (grp in ("strong", "both") or strong_common)
        e["weak_active"] = weak_hit and (grp in ("weak", "both") or always_on)
        e["active"] = bool(e["strong_active"] or e["weak_active"])
        if e["active"] and e["weak_active"]:
            e["point"] = e.get("weak_point")
            e["level"] = "A"
        elif not e["active"] and strong_hit and not e["strong_active"]:
            e["paused_label"] = "强市组未启用"
        elif not e["active"] and weak_hit:
            e["paused_label"] = "弱市组未启用"
    # 同票原口诀与S1/S3都合格时只为归属保留原编号,不预设跨票优先级。
    for e in entries:
        if e.get("pair_candidate") and not e.get("active") and not e.get("avoid_static"):
            auction = e.get("auction_pct")
            e["action_hint"] = pair_rule.pair_action_hint(
                None if auction is None else float(auction))
            if auction is None or pair_rule.pair_open_ok(float(auction)):
                e["active"] = True
                e["point"] = pair_rule.PAIR_POINT
                e["level"] = "A"
                e["paused_label"] = None
            else:
                e["paused_label"] = "今开不在0~4"
        if e.get("triple_candidate") and not e.get("active") and not e.get("avoid_static"):
            auction = e.get("auction_pct")
            status = str(e.get("status") or "watching")
            # 二板均开在盘中/EOD共用门里计算；页面读回时已定版的信号结果，
            # 不用不完整的候选信号列表重算全二板分母。盘前无竞价则显示待复核。
            passed = auction is None or (
                str(e.get("point")) == ladder_rule.TRIPLE_POINT
                and status not in ("skipped_auction", "skipped_gap"))
            if passed:
                e["active"] = True
                e["point"] = ladder_rule.TRIPLE_POINT
                e["level"] = "A"
                e["paused_label"] = None
            else:
                e["paused_label"] = "今开不在3~4.5或未强过二板均开"
        active_count += int(bool(e.get("active")))

    status_counts: dict[str, int] = {}
    group_counts: dict[str, int] = {}
    point_counts: dict[str, int] = {}
    weak_point_counts: dict[str, int] = {}
    actionable_count = 0
    for e in entries:
        sk = str(e["status"])
        status_counts[sk] = status_counts.get(sk, 0) + 1
    for e in pool:
        gk = str(e["group4"])
        group_counts[gk] = group_counts.get(gk, 0) + 1
        pk = str(e.get("point") or "—")
        if pk != "—":
            point_counts[pk] = point_counts.get(pk, 0) + 1
        wk = str(e.get("weak_point") or "—")
        if wk != "—":
            weak_point_counts[wk] = weak_point_counts.get(wk, 0) + 1
        actionable_count += int(bool(e.get("actionable")))
    mkt_lim_tm1 = next((e.get("mkt_lim_tm1") for e in pool
                        if e.get("mkt_lim_tm1") is not None), None)
    last_scan = repository.latest_scan_run(target)
    return {
        "status": "ok",
        "trade_date": target.isoformat(),
        "stale": stale,
        "session_stage": stage,
        "rules_version": contracts.HPR_RULES_VERSION,
        "dyn_group": {
            "group": grp,
            "asof": dyn.get("asof"),
            "label": {"weak": "弱市组", "strong": "强市组", "both": "双开(样本不足)"}[grp],
            "always_on": contracts.common_scheme_labels(),   # v7.17 通用组(跨时代常开)
        },
        "counts": {
            "pool": len(pool),
            "actionable": actionable_count,
            "active": active_count,
            "signals": len(signals),
            "by_group": group_counts,
            "by_point": point_counts,
            "by_weak_point": weak_point_counts,
            "by_special_point": {
                pair_rule.PAIR_POINT: sum(1 for e in pool if e.get("pair_candidate")),
                ladder_rule.TRIPLE_POINT: sum(1 for e in pool if e.get("triple_candidate")),
            },
            "by_status": status_counts,
        },
        "mkt_lim_tm1": mkt_lim_tm1,
        "holdings": _live_holdings(),   # v7.36 在持仓位+盘中提示(8板弱开竞价卖/6板破-8%立马卖)
        "group4_labels": contracts.GROUP4_LABELS,
        "point_labels": contracts.POINT_LABELS,
        "point_levels": contracts.POINT_LEVELS,
        "last_scan": {
            "finished_at": _iso(last_scan.get("finished_at")),
            "status": last_scan.get("status"),
            "message": last_scan.get("message"),
        } if last_scan else None,
        "entries": entries,
    }


def get_live_dates() -> list[str]:
    return repository.list_pool_dates()


# 池哨兵:盘后批(18:00)正常 25~40 分钟出次日池,19 点后仍无次日池=异常,
# 页面顶红条报原因(11-04 事故:北交所缺口卡定版链,主人开页面才发现)。
POOL_ALERT_HOUR = 19


def get_pool_alert(now: datetime | None = None) -> dict[str, object]:
    """次日池哨兵:ok=无事;alert=今晚池未更新+原因(判定同源,前端只展示)。"""
    now = now or datetime.now(SHANGHAI)
    out: dict[str, object] = {"status": "ok", "checked_at": now.isoformat()}
    if now.weekday() >= 5:
        return out
    data = repository.pool_sentinel_data(now.date())
    if data["next_pool_date"]:
        out["next_pool_date"] = str(data["next_pool_date"])
        return out
    if now.hour < POOL_ALERT_HOUR:
        out["detail"] = "盘后批窗口内,池未出属正常"
        return out
    batch_status = str(data.get("batch_status") or "")
    batch_started = data.get("batch_started_at")
    batch_today = bool(batch_started) and batch_started.date() == now.date()  # type: ignore[union-attr]
    if batch_status == "running" and batch_today:
        out["detail"] = "盘后批仍在运行(慢),池稍后出"
        return out
    reasons: list[str] = []
    if not data["today_has_bars"]:
        reasons.append("今日日线未入库(盘后批未正常同步;若今日休市请忽略)")
    else:
        reasons.append("今日日线已入库但次日池未产出(定版被跳过或失败)")
    for job in data.get("failed_jobs") or []:
        msg = str(job.get("message") or "").strip()
        reasons.append(f"{job.get('job_id')}: {msg}" if msg else str(job.get("job_id")))
    out.update({
        "status": "alert",
        "message": "今晚次日池未更新",
        "batch_status": batch_status or "未运行",
        "reasons": reasons,
    })
    return out


def _live_row(entry: dict[str, object] | None,
              sig: dict[str, object] | None) -> dict[str, object]:
    row: dict[str, object] = {}
    if entry is not None:
        row.update({
            "vt_symbol": entry["vt_symbol"], "name": entry.get("name"),
            "group4": entry.get("group4"),
            "n_board": entry.get("n_board"),
            "point": entry.get("point"),
            "level": entry.get("level"),
            "actionable": bool(entry.get("actionable")),
            "avoid_static": entry.get("avoid_static"),
            "auction_gate": entry.get("auction_gate"),
            "action_hint": entry.get("action_hint"),
            "today_window": _parse_gate(entry.get("auction_gate")),
            "weak_point": entry.get("weak_point"),
            "weak_label": entry.get("weak_label"),
            "weak_hint": entry.get("weak_hint"),
            "weak_windows": _parse_gate(entry.get("weak_gate")),
            # 实时候选(主人2026-10-14):全部候选分支到子项级——
            # 方案点按竞价条件可能有多个(C2×A3·B3 链重叠/A1双档/K系跨组),
            # 每候选带各自 today 窗,竞价定型后前端按窗对照 ✓;运行时重算
            # (判定输入池条目全存)=永远当前 contracts 口径,首条=定型归属
            "candidates": pool_mod.entry_candidates(entry),
            "weak_candidates": pool_mod.entry_weak_candidates(entry),
            "b3_turn": entry.get("b3_turn"),
            "prev_close": entry.get("prev_close"),
            "limit_price": entry.get("limit_price"),
            "foundation_yang": entry.get("foundation_yang"),
            "foundation_chg": entry.get("foundation_chg"),
            "dist_h60": entry.get("dist_h60"),
            "ma_state": entry.get("ma_state"),
            "dist_ma10": entry.get("dist_ma10"),
            "prior_height": entry.get("prior_height"),
            "prev_wave60": entry.get("prev_wave60"),
            "prev_wave120": entry.get("prev_wave120"),
            "chain": entry.get("chain"),
            "b1_open": entry.get("b1_open"),
            "b2_open": entry.get("b2_open"),
            "b1_turn": entry.get("b1_turn"),
            "b2_turn": entry.get("b2_turn"),
            "turn_grad": entry.get("turn_grad"),
            "pair_candidate": bool(entry.get("pair_candidate")),
            "pair_gate": entry.get("pair_gate"),
            "pair_other_vt_symbol": entry.get("pair_other_vt_symbol"),
            "pair_other_b1_turn": entry.get("pair_other_b1_turn"),
            "pair_b1_turn": entry.get("pair_b1_turn"),
            "triple_candidate": bool(entry.get("triple_candidate")),
        })
    if sig:
        row.update({
            "vt_symbol": sig["vt_symbol"],
            "group4": sig.get("group4") or row.get("group4"),
            "point": sig.get("point") or row.get("point"),
            "level": sig.get("level") or row.get("level"),
            "name": row.get("name") or sig.get("name"),
            "prev_close": row.get("prev_close") or sig.get("prev_close"),
            "limit_price": row.get("limit_price") or sig.get("limit_price"),
            "status": sig.get("status"),
            "auction_pct": sig.get("auction_pct"),
            "opened": sig.get("opened"),
            "touched_at": _iso(sig.get("touched_at")),
            "entry_price": sig.get("entry_price"),
            "weight": sig.get("weight"),
            "entry_time": _iso(sig.get("entry_time")),
            "last_price": sig.get("last_price"),
            "change_pct": sig.get("change_pct"),
            "sealed": sig.get("sealed"),
            "streak_h": sig.get("streak_h"),
            "exit_date": _date_iso(sig.get("exit_date")),
            "exit_price": sig.get("exit_price"),
            "exit_reason": sig.get("exit_reason"),
            "ret_pct": sig.get("ret_pct"),
        })
    row.setdefault("status", "watching")
    row.setdefault("actionable", False)
    row.setdefault("point", "—")
    row.setdefault("level", "—")
    return row


def _parse_gate(gate: object) -> list[list[float]]:
    """auction_gate 多窗字符串(today/todayx_{lo}_{hi})解析成今开窗列表;
    无门→空列表;todayx 的严格下界由 action_hint 明示,实时判定在 live_scan。"""
    if not gate:
        return []
    out: list[list[float]] = []
    for part in str(gate).split(","):
        seg = part.split("_")
        if len(seg) != 3 or seg[0] not in ("today", "todayx"):
            continue
        try:
            out.append([float(seg[1]), float(seg[2])])
        except ValueError:
            continue
    return out


def _live_sort_key(row: dict[str, object]) -> tuple:
    order = {"holding": 0, "entered": 0, "sealed_watch": 1, "watching": 2,
             "pending_exit": 3, "closed": 4, "late_touch": 5, "no_trigger": 5,
             "skipped_auction": 6, "skipped_gap": 7, "skipped_priority": 8,
             "skipped_holding": 8, "skipped_later": 8, "skipped_timing": 8}
    point_order = {pk: i for i, pk in enumerate(contracts.POINT_KEYS)}
    return (0 if row.get("actionable") else 1,
            order.get(str(row.get("status")), 8),
            point_order.get(str(row.get("point")), 9),
            str(row.get("vt_symbol")))


def _session_stage(now: datetime) -> str:
    current = now.timetz().replace(tzinfo=None)
    if current < time(9, 25):
        return "preopen"
    if current < time(9, 30):
        return "auction"
    if current < time(9, 46):
        return "first_window"
    if current <= time(11, 30):
        return "morning"
    if current < time(13, 0):
        return "lunch"
    if current <= time(15, 0):
        return "afternoon"
    return "closed"


# ── 回测 ──

def get_backtest_report() -> dict[str, object] | None:
    return repository.load_backtest_report(contracts.HPR_RULES_VERSION)


def get_rebuild_status() -> dict[str, object]:
    run = repository.latest_rebuild_run()
    if run is None:
        return {"status": "idle", "rules_version": contracts.HPR_RULES_VERSION}
    return {
        "status": run.get("status"),
        "stage": run.get("stage"),
        "source": run.get("source"),
        "rules_version": run.get("rules_version"),
        "requested_at": _iso(run.get("requested_at")),
        "started_at": _iso(run.get("started_at")),
        "finished_at": _iso(run.get("finished_at")),
        "message": run.get("message"),
        "error": run.get("error"),
        "metrics": run.get("metrics") or {},
    }


def start_backtest_rebuild(source: str = "manual") -> dict[str, object]:
    """409 去重:已有 queued/running 任务则拒绝。"""
    global _rebuild_running
    with _rebuild_lock:
        if _rebuild_running:
            return {"already_running": True}
        _rebuild_running = True
    run_id = repository.create_rebuild_run(source, contracts.HPR_RULES_VERSION)
    thread = threading.Thread(
        target=_background_rebuild, args=(run_id,), daemon=True,
        name="hpr-backtest-rebuild",
    )
    thread.start()
    return {"run_id": run_id, "status": "queued"}


def run_backtest_sync(source: str = "scheduler") -> dict[str, object]:
    """调度链同步执行(内部也走重建轨道,供批次读取状态)。"""
    global _rebuild_running
    with _rebuild_lock:
        if _rebuild_running:
            raise BacktestAlreadyRunningError
        _rebuild_running = True
    run_id = repository.create_rebuild_run(source, contracts.HPR_RULES_VERSION)
    try:
        return _execute_rebuild(run_id)
    finally:
        with _rebuild_lock:
            _rebuild_running = False
        release_rebuild_memory()  # 全量日线峰值 7.4GiB,gc+trim 归还 OS,不留常驻


def _background_rebuild(run_id: int) -> None:
    global _rebuild_running
    try:
        _execute_rebuild(run_id)
    finally:
        with _rebuild_lock:
            _rebuild_running = False
        release_rebuild_memory()


def _execute_rebuild(run_id: int) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    repository.update_rebuild_run(run_id, status="running", stage="全量回放", started_at=now)
    try:
        E, bars = backtest_mod.build_events()
        payload = backtest_mod.assemble_report(E, bars)
        repository.update_rebuild_run(run_id, status="running", stage="题库构建")
        # v7.3 题库注入同一份物化月状态(单一事实源:回测/交割单/koujue 共用)
        questions = quiz_mod.build_questions(
            E, bars, payload.get("dyn_month_states") or None,
            payload.get("stat_rows") or None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("hpr backtest rebuild failed: %s", exc, exc_info=True)
        repository.update_rebuild_run(
            run_id, status="failed", stage="失败",
            finished_at=datetime.now(timezone.utc), error=f"{exc.__class__.__name__}: {exc}")
        raise
    repository.update_rebuild_run(run_id, status="running", stage="写库")
    repository.save_backtest_report(contracts.HPR_RULES_VERSION, payload)
    quiz_count = repository.save_quiz_questions(quiz_mod.quiz_rules_version(), questions)
    summary = payload.get("summary") or {}
    repository.update_rebuild_run(
        run_id, status="done", stage="完成",
        finished_at=datetime.now(timezone.utc),
        message="; ".join(f"{pk}: n={(summary.get(pk) or {}).get('n')}"
                          for pk in contracts.POINT_KEYS),
        metrics={"summary": summary,
                 "anchor_check": payload.get("anchor_check") or {},
                 "quiz": {"count": quiz_count}},
    )
    return payload


# ── 交割单 ──

def get_ledger(month: str | None = None) -> dict[str, object]:
    """回测模拟交割单(全历史物化;month=YYYY-MM 切片,默认最新月)。
    v7.3 起数据源=动态组口径(dyn_ledger_days:当月启用组才成交——2023-01~06
    八条命中按纪律不成交/2020 暖期双开两组都出手),旧物化兜底 ledger_days。"""
    payload = get_backtest_report()
    if payload is None:
        return {"status": "unavailable", "ledger_days": [], "months": []}
    days = list(payload.get("dyn_ledger_days") or payload.get("ledger_days") or [])
    months = _month_summaries(days)
    selected = month or (months[0]["month"] if months else None)
    if selected:
        days = [d for d in days if str(d.get("trade_date") or "").startswith(selected)]
    return {
        "status": "ok",
        "is_backtest": True,
        "coverage": payload.get("coverage"),
        "caliber": payload.get("caliber"),
        "month": selected,
        "months": months,
        "ledger_days": days,
    }


def get_sentiment(trade_date: date) -> dict[str, object]:
    """情绪(交割单/口诀历史票点日期下钻):当日二接三、三接四及以上票的竞价与全天结果。

    按需从日线现算(单日约 0.6s,历史不可变,不做物化);口径见 sentiment 模块。
    """
    return sentiment_mod.day_sentiment(trade_date)


def get_sentiment_month(month: str) -> dict[str, object]:
    """月度情绪条(交割单月份联动):当月每个交易日的梯队摘要,不含逐票;
    整月一次算约 3.5s,进程内按月缓存(往月不变,当月 TTL 10 分钟)。"""
    return sentiment_mod.month_sentiment(month)


def _live_holdings() -> list[dict[str, object]]:
    """在持仓位(已买入未了结)+盘中提示:v7.36 两条提前跑由 live_scan._scan_holdings 盘中
    写 sell_alert(weak_open_auction=8板以上偏弱开竞价卖 / intraday_break=6板以上非深开
    盘中破昨收-8%立马卖),这里只读;boards=持仓连板高度。"""
    from alphaagent.server.services.high_relay import live_scan

    out: list[dict[str, object]] = []
    for sig in repository.load_open_entry_signals():
        out.append({
            "vt_symbol": str(sig["vt_symbol"]),
            "name": sig.get("name"),
            "point": sig.get("point"),
            "entry_date": sig["trade_date"].isoformat(),
            "entry_price": sig.get("entry_price"),
            "streak_h": sig.get("streak_h"),
            "boards": live_scan.holding_boards(sig),
            "sealed": sig.get("sealed"),
            "last_price": sig.get("last_price"),
            "change_pct": sig.get("change_pct"),
            "sell_alert": sig.get("sell_alert"),
            "sell_alert_at": _iso(sig.get("sell_alert_at")),
        })
    return out


def _month_summaries(days: list[dict[str, object]]) -> list[dict[str, object]]:
    """按月汇总交割单(天/笔/胜率/日均/累计),最新在前。

    v7.43:日篮口径——每日入选1~2只票,收益=按权重的加权平均;胜率/日均/累计
    均以「天」为单位,笔数只作展示。同票持仓重叠行不进收益。
    """
    acc: dict[str, dict[str, float]] = {}
    for day in days:
        key = str(day.get("trade_date") or "")[:7]
        if not key:
            continue
        bucket = acc.setdefault(key, {"count": 0, "days": 0, "win": 0,
                                      "sum_ret": 0.0, "exe": 0})
        trades = day.get("trades") or []
        bucket["count"] += len(trades)
        weighted: list[tuple[float, float]] = []
        for t in trades:
            ret = t.get("ret_pct")
            if ret is None or t.get("overlap"):
                continue
            weight = float(t.get("weight") or 0.0)
            if weight <= 0:
                weight = 1.0
            weighted.append((weight, float(ret)))
        weight_sum = sum(w for w, _ in weighted)
        if weight_sum <= 0:
            continue
        day_ret = sum(w * r for w, r in weighted)  # 未触发名额留现金,不归一
        bucket["days"] += 1
        bucket["exe"] += 1
        bucket["sum_ret"] += day_ret
        if day_ret > 0:
            bucket["win"] += 1
    return [
        {"month": m, "count": int(v["count"]), "days": int(v["days"]),
         "win_rate": round(v["win"] / v["exe"] * 100, 1) if v["exe"] else None,
         "avg_ret_pct": round(v["sum_ret"] / v["exe"], 2) if v["exe"] else None,
         "total_ret_pct": round(v["sum_ret"], 2)}
        for m, v in sorted(acc.items(), reverse=True)
    ]


def get_forward_ledger(trade_date: date) -> dict[str, object]:
    """前推交割单(产品上线后的实时模拟成交)。"""
    entered = repository.load_entered_signals(trade_date)
    for row in entered:
        row["point_label"] = contracts.POINT_LABELS.get(str(row.get("point")), "")
    return {"status": "ok", "is_backtest": False,
            "trade_date": trade_date.isoformat(), "trades": entered}


# ── 答题训练题库 ──

def get_quiz_overview() -> dict[str, object]:
    """题库年→月分布(前端年份选择/月份格子);版本不符或空表 → unavailable。"""
    data = repository.load_quiz_overview()
    months = data.get("months") or []
    versions = data.get("rules_versions") or []
    expect = quiz_mod.quiz_rules_version()
    if not months or versions != [expect]:
        return {"status": "unavailable", "rules_version": expect,
                "stored_versions": versions}
    years: dict[str, list[dict[str, object]]] = {}
    year_states: dict[str, set[str]] = {}   # v7.3 年→出现过的月组状态(切组年标渐变)
    total = 0
    for row in months:
        y = str(row["year"])
        years.setdefault(y, []).append({
            "month": str(row["month"]),
            "total": int(row["total"]),
            "buy_count": int(row["buy_count"]),
            "reject_count": int(row["reject_count"]),
        })
        if row.get("dyn_state"):
            year_states.setdefault(y, set()).add(str(row["dyn_state"]))
        total += int(row["total"])
    return {
        "status": "ok",
        "rules_version": expect,
        "total": total,
        "years": [{"year": y, "months": ms,
                   "dyn_states": sorted(year_states.get(y, set()))}
                  for y, ms in sorted(years.items())],
    }


def get_quiz_questions(month: str) -> dict[str, object]:
    """该月全部题目(含K线窗口/答案/讲解,一次下发;前端本地判分)。"""
    questions = repository.load_quiz_questions(month)
    status = repository.quiz_bank_status()
    expect = quiz_mod.quiz_rules_version()
    if status.get("rules_versions") != [expect]:
        return {"status": "unavailable", "rules_version": expect}
    return {"status": "ok", "month": month, "rules_version": expect,
            "count": len(questions), "questions": questions}


def get_quiz_mixed(year: str | None = None,
                   era: str | None = None) -> dict[str, object]:
    """综合挑战卷(主人定 2026-09-28):每条口诀随机≥2道好票 + 陷阱差票
    (阴阳反串/形态接近/毒段三等分,差:好=1:1~3:1),每次调用重抽、全卷乱序。
    year 非空=只在该年抽,逗号分隔可多选年份一起综合(v7.5);
    era 优先于 year(v7.2 时代抽题,按年份段):weak=2020-22,strong=2023 起;
    era=current(v7.33 当前口径卷,主人2026-11-09拍板「根据当前动态口径自行判断
    强弱,做题只做最近的动态口径,适配当前行情」):读 current_dyn_group()(与
    实时推荐/盘中扫描/koujue 同一判定源,物化月状态取末月,缓存1h)——组=strong
    只抽强市月题/weak 只抽弱市月题(投影按题库物化 dyn_state 精确过滤,无未来
    函数);组只在月末切换,切组后本卷自动跟随,判分/讲解零改动(题目按当月组
    打好标)。响应 era_group=本卷实际口径(era=current 时下发,前端横幅用)。"""
    import random
    expect = quiz_mod.quiz_rules_version()
    status = repository.quiz_bank_status()
    if status.get("rules_versions") != [expect]:
        return {"status": "unavailable", "rules_version": expect}
    years = [y for y in (year or "").split(",") if y] or None
    era_group = None
    dyn_state = None
    if era == "current":
        era_group = str(current_dyn_group().get("group") or "both")
        # both=无物化兜底,理论不可达(题库本身是 rebuild 物化产物,题库在⇒
        # dyn_month_states 在⇒末月必有状态)——防御性回退全库,响应照实标注
        dyn_state = era_group if era_group in ("weak", "strong") else None
    projection = repository.load_quiz_mix_projection(years, era, dyn_state=dyn_state)
    keys = quiz_mod.mix_question_keys(projection)
    questions = repository.load_quiz_questions_by_keys(keys)
    random.shuffle(questions)
    return {"status": "ok", "rules_version": expect, "year": year, "era": era,
            "era_group": era_group, "count": len(questions), "questions": questions}


# ── 规则契约 ──

_dyn_group_cache: dict[str, object] = {"ts": 0.0, "data": None}
_DYN_GROUP_TTL = 3600.0  # 进程内缓存(盘中扫描每分钟读,不能每跳打库)


def _load_dyn_states() -> tuple[dict[str, str], str | None]:
    """读最新物化的月→组状态(v7.3 单一事实源=payload["dyn_month_states"],
    assemble_report 用 contracts.dyn_month_states 统一构建);无物化=空。
    返回 (states, asof月)。"""
    try:
        row = repository.load_backtest_report(contracts.HPR_RULES_VERSION)
    except Exception:  # noqa: BLE001
        return {}, None
    states = dict((row or {}).get("dyn_month_states") or {})
    months = sorted(states)
    return states, (months[-1] if months else None)


def current_dyn_group() -> dict[str, object]:
    """当前启用口诀组(v7.1 实时推荐/盘中扫描联动):物化月状态取最后一月;
    无物化/无数据 → both(双开兜底=两组都可出手,行为同机制上线前)。
    缓存 1h(组只在月末切换,读旧一档无风险);无物化的兜底不缓存——
    发版升版本后 reconcile 要跑几分钟,这期间读到的 both 只代表"物化还没好",
    钉 1h 会让物化就绪后实时页/盘中扫描仍双开(v2.7.81 发版实测)。"""
    import time as _time
    now = _time.time()
    cached = _dyn_group_cache["data"]
    if cached is not None and now - float(_dyn_group_cache["ts"]) < _DYN_GROUP_TTL:
        return dict(cached)  # type: ignore[arg-type]
    states, asof = _load_dyn_states()
    group = str(states[asof]) if asof and asof in states else "both"
    out = {"group": group, "asof": asof}
    if states:
        _dyn_group_cache.update(ts=now, data=out)
    return dict(out)


def get_current_koujue() -> dict[str, object]:
    """获取最新口诀(v7.0 动态口诀组:近一年哪组口诀赚得多就用哪组)。

    从最新物化报告的 dyn_trades 逐笔表滚动汇总近 DYN_GROUP_WINDOW 个月两组成绩,
    数字全部动态计算不写死;当前组=物化月状态最后一月(v7.15 判据=近9月剔3均值,
    详见 contracts.dyn_month_states)。
    同时下发当前组的速查表行(静态研究锚定+近窗动态成绩双列)与切换历史。"""
    row = repository.load_backtest_report(contracts.HPR_RULES_VERSION)
    trades = list((row or {}).get("dyn_trades") or [])
    # v7.3 单一事实源:月状态读物化 dyn_month_states(与题库/回测/交割单同一份)
    states = dict((row or {}).get("dyn_month_states") or {})
    if not trades or not states:
        return {"status": "unavailable", "rules_version": contracts.HPR_RULES_VERSION,
                "reason": "回测物化未生成动态口诀组数据,请等待 rebuild 完成"}
    win = contracts.DYN_GROUP_WINDOW
    state_months = sorted(states)
    recent = set(state_months[-win:])
    asof = state_months[-1]
    current = str(states[asof])

    def is_completed_before_asof(trade: dict[str, object]) -> bool:
        exit_month = str(trade.get("x") or "")
        return bool(exit_month) and exit_month < asof

    completed_trades = [trade for trade in trades if is_completed_before_asof(trade)]

    def agg(g: str, ms: set[str] | None = None) -> dict[str, object]:
        scope = recent if ms is None else ms
        rs = [float(t["r"]) for t in completed_trades
              if str(t["m"]) in scope and t["g"] == g]
        return {"n": len(rs),
                "avg": round(sum(rs) / len(rs), 2) if rs else None,
                "win": round(sum(1 for x in rs if x > 0) / len(rs), 3) if rs else None}

    wk, st = agg("weak"), agg("strong")
    # 组内口诀逐条近12月动态成绩
    def point_dyn(prefix_keys: list[str]) -> dict[str, dict[str, object]]:
        out: dict[str, dict[str, object]] = {}
        for no in prefix_keys:
            rs = [float(t["r"]) for t in completed_trades
                  if str(t["m"]) in recent and t["p"] == no]
            out[no] = {"n": len(rs),
                       "avg": round(sum(rs) / len(rs), 2) if rs else None,
                       "win": round(sum(1 for x in rs if x > 0) / len(rs), 3) if rs else None}
        return out

    def rows_with_dyn(rows: list[dict[str, str]]) -> list[dict[str, object]]:
        dyn = point_dyn([str(r["no"]) for r in rows])
        out = []
        seen: set[str] = set()
        for r in rows:
            no = str(r["no"])
            # 多分支口诀(A1/B1/B2/C3)按编号汇总,动态数只填首行——分支行重复显示会误读为双倍笔数
            if no in seen:
                out.append({**r, "dyn_stat": ""})
                continue
            seen.add(no)
            d = dyn.get(no) or {"n": 0}
            if no in contracts.COMMON_BRANCH_POINTS and r.get("sub"):
                sub = str(r["sub"])
                rs = [float(t["r"]) for t in completed_trades
                      if str(t["m"]) in recent and t["p"] == no
                      and str(t.get("s") or "") == sub]
                d = {"n": len(rs),
                     "avg": round(sum(rs) / len(rs), 2) if rs else None,
                     "win": round(sum(1 for x in rs if x > 0) / len(rs), 3) if rs else None}
            ds = (f"近{win}月 {d['n']}笔"
                  + (f"·胜{round(d['win'] * 100)}%·均{d['avg']:+.1f}" if d["n"] else "无出手"))
            out.append({**r, "dyn_stat": ds})
        return out

    # v7.17 通用组(第三组):跨时代口诀单列,不论当月组都出手;成绩计入所属时代组参与切换
    common_rows = rows_with_dyn([r for r in contracts.WEAK_CHEAT_ROWS + contracts.CHEAT_ROWS
                                 if contracts.is_common_scheme(r.get("no"), r.get("sub"))])
    # 奇兵不参加月组投票,近窗强弱组表没有它的流水;仍归入通用组当前可出手清单。
    common_rows += [{**r, "dyn_stat": "奇兵常开"} for r in contracts.SPECIAL_CHEAT_ROWS]
    weak_rows = rows_with_dyn([r for r in contracts.WEAK_CHEAT_ROWS
                               if str(r["no"]) not in contracts.COMMON_POINT_KEYS])
    strong_rows = rows_with_dyn([r for r in contracts.CHEAT_ROWS
                                 if not contracts.is_common_scheme(r.get("no"), r.get("sub"))])

    # 切换历史(v7.3):直接读物化月状态序列的变化点——每年真实判定口径
    # (v7.15 剔3/9月/门槛3:暖机期 both→2020-03 weak→2023-06 strong,上月末口径)
    history: list[dict[str, str]] = []
    state = "both"
    for m in sorted(states):
        s = str(states[m])
        if s != state:
            history.append({"month": m, "from": state, "to": s})
            state = s

    # 口诀近况(v7.13 主人「精简美观」): 13条红黄绿体检——红=近24月均值<全时段25%
    # 且近12月为负, 黄=近24月<全时段一半, 绿=其余; 无票=灰。数字与 koujue_monitor 同口径。
    m24, m12 = set(state_months[-24:]), set(state_months[-12:])
    point_names = {**{str(s["no"]): str(s["name"]) for s in contracts.SCHEMES},
                   **{str(s["no"]): str(s["name"]) for s in contracts.WEAK_SCHEMES}}
    health_scopes: list[tuple[str, str]] = []
    for no in (*contracts.POINT_KEYS, *contracts.WEAK_POINT_KEYS):
        if no in contracts.COMMON_BRANCH_POINTS:
            health_scopes.extend((no, str(s["sub"])) for s in contracts.SCHEMES
                                 if s["no"] == no and s.get("sub"))
        else:
            health_scopes.append((no, ""))
    health: list[dict[str, object]] = []
    for no, sub in health_scopes:
        scoped = [t for t in completed_trades if t["p"] == no
                  and (not sub or str(t.get("s") or "") == sub)]
        rs_all = [float(t["r"]) for t in scoped]
        rs24 = [float(t["r"]) for t in scoped if str(t["m"]) in m24]
        rs12 = [float(t["r"]) for t in scoped if str(t["m"]) in m12]
        a_all = sum(rs_all) / len(rs_all) if rs_all else None
        a24 = sum(rs24) / len(rs24) if rs24 else None
        a12 = sum(rs12) / len(rs12) if rs12 else None
        if not rs24:
            stt = "idle"
        elif a_all and a24 is not None and a24 < 0.25 * a_all and (a12 or 0) < 0:
            stt = "red"
        elif a_all and a24 is not None and a24 < 0.5 * a_all:
            stt = "amber"
        else:
            stt = "green"
        health.append({
            "no": no, "sub": sub or None, "name": point_names.get(no, no),
            "group": ("common" if contracts.is_common_scheme(no, sub)
                      else "weak" if no in contracts.WEAK_POINT_KEYS else "strong"),
            "n24": len(rs24), "win24": round(sum(1 for x in rs24 if x > 0) / len(rs24), 3) if rs24 else None,
            "avg24": round(a24, 2) if a24 is not None else None,
            "avg_all": round(a_all, 2) if a_all is not None else None,
            "status": stt,
        })

    return {
        "status": "ok",
        "rules_version": contracts.HPR_RULES_VERSION,
        "window_months": win,
        "asof": asof,
        "current_group": current,
        "always_on": contracts.common_scheme_labels(),   # v7.17 通用组(跨时代常开)
        "groups": {"common": {"label": "通用组", "rows": common_rows},
                   "weak": {**wk, "label": "弱市组", "rows": weak_rows},
                   "strong": {**st, "label": "强市组", "rows": strong_rows}},
        # 当前启用行=当月组+通用组(通用组永远在启用集里)
        "current_rows": (weak_rows if current == "weak" else
                         strong_rows if current == "strong" else weak_rows + strong_rows) + common_rows,
        "switch_history": history,
        "health": health,
        "caliber": "近9月两组剔掉最猛3笔后的每笔平均收益高者整组启用;月末滚动,样本不足双开;"
                   "通用组(K5+B1·转温+奇兵)跨时代常开,不论当月组都可出手;奇兵不参加月组投票",
    }


def get_koujue_trades(point: str, sub: str | None = None) -> dict[str, object]:
    """规则页点口诀下钻:该口诀的全部历史命中逐笔(股票/买卖/收益/条件)。

    数据源=回测物化 payload["koujue_trades"](每次重建回测由事件表动态重算,
    不是静态清单);旧物化无此键 → unavailable,提示重建。
    sub 为空=该编号全部分支;指定分支(B1·转温)=只取该子项。
    """
    row = repository.load_backtest_report(contracts.HPR_RULES_VERSION)
    trades = list((row or {}).get("koujue_trades") or [])
    if not trades:
        return {"status": "unavailable",
                "rules_version": contracts.HPR_RULES_VERSION,
                "point": point, "sub": sub,
                "reason": "回测物化未生成口诀逐笔明细,请在「回测」页点「重新计算」"}
    key = str(sub or "")
    scoped = [
        t for t in trades
        if str(t.get("p") or "") == point
        and (not key or str(t.get("s") or "") == key)
    ]
    return {"status": "ok", "rules_version": contracts.HPR_RULES_VERSION,
            "built_at": (row or {}).get("built_at"),
            "point": point, "sub": sub or None,
            "count": len(scoped), "trades": scoped}


def get_rules() -> dict[str, object]:
    # 姿态案例K线窗/成交成绩随物化 payload 出(v6.10 图解;v7.28 成绩单一来源);
    # 旧物化无 stat_rows 时回退 contracts 里的常量,不阻断规则页。
    pose_cases: list[dict[str, object]] = []
    stat_rows: dict[str, dict[str, object]] = {}
    try:
        row = repository.load_backtest_report(contracts.HPR_RULES_VERSION)
        if row:
            pose_cases = list(row.get("pose_cases") or [])
            stat_rows = dict(row.get("stat_rows") or {})
    except Exception:
        pose_cases = []
        stat_rows = {}

    def with_stat(r: dict[str, object]) -> dict[str, object]:
        """速查表成绩=物化 stat_rows(成交口径·全时段),不再手写。"""
        key = str(r.get("no")) + (f"|{r['sub']}" if r.get("sub") else "")
        text = contracts.stat_text(stat_rows.get(key))
        return {**r, "stat": text} if text else r

    point_stats = dict(contracts.POINT_STATS)
    for point in point_stats:
        text = contracts.stat_text(stat_rows.get(point))
        if text:
            point_stats[point] = text
    return {
        "rules_version": contracts.HPR_RULES_VERSION,
        "group4_labels": contracts.GROUP4_LABELS,
        "point_labels": contracts.POINT_LABELS,
        "point_levels": contracts.POINT_LEVELS,
        "point_desc": contracts.POINT_DESC,
        "point_names": {s["no"]: s["name"] for s in contracts.SCHEMES},
        "point_psycho": contracts.POINT_PSYCHO,
        "point_stats": point_stats,              # 成绩速览(成交口径·全时段,物化生成)
        "point_boards": contracts.POINT_BOARDS,   # 板位归属(打3板/打4板)
        "rules": contracts.RULES,
        "cheat_rows": [with_stat(r) for r in contracts.CHEAT_ROWS
                       if not contracts.is_common_scheme(r.get("no"), r.get("sub"))],
        # 弱市组速查表排除通用组行,通用组单列(v7.17第三组;答题讲解仍读WEAK_CHEAT_ROWS全表不受分区影响)
        "weak_cheat_rows": [with_stat(r) for r in contracts.WEAK_CHEAT_ROWS
                            if str(r.get("no")) not in contracts.COMMON_POINT_KEYS],
        "common_cheat_rows": [with_stat(r) for r in contracts.WEAK_CHEAT_ROWS + contracts.CHEAT_ROWS
                              if contracts.is_common_scheme(r.get("no"), r.get("sub"))],
        "special_cheat_rows": [with_stat(r) for r in contracts.SPECIAL_CHEAT_ROWS],
        "weak_point_boards": contracts.WEAK_POINT_BOARDS,
        "dyn_group_window": contracts.DYN_GROUP_WINDOW,
        "dyn_always_on": contracts.common_scheme_labels(),   # v7.17 通用组(速查表分区+徽章)
        "falsified_rules": contracts.FALSIFIED_RULES,
        "risk_notes": contracts.RISK_NOTES,
        "ths_pool_conditions": contracts.THS_POOL_CONDITIONS,
        "ths_pool_note": contracts.THS_POOL_NOTE,
        "intraday_playbook": contracts.INTRADAY_PLAYBOOK,
        "anchors": contracts.BACKTEST_ANCHORS,
        "anchor_tolerances": contracts.ANCHOR_TOLERANCES,
        "case_gates": contracts.CASE_GATES,
        "pose_cases": pose_cases,
    }


def _iso(value: object) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else (
        str(value) if value else None)


def _date_iso(value: object) -> str | None:
    return value.isoformat() if isinstance(value, date) else (
        str(value) if value else None)
