"""高位接力「情绪」:当日梯队(昨日≥2连板)竞价与全天结果的口径与 API。"""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from alphaagent.server.main import create_app
from alphaagent.server.services.high_relay import pool as pool_mod
from alphaagent.server.services.high_relay import sentiment, service

DAYS = pd.bdate_range("2024-01-02", periods=20)
PREV, TODAY = DAYS[-2], DAYS[-1]
AFTER = pd.bdate_range(TODAY + pd.Timedelta(days=1), periods=3)   # 买入日之后的日线(算 E3 用)
LIMIT = 1.10


@pytest.fixture(autouse=True)
def _clear_caches():
    sentiment._MONTH_CACHE.clear()
    sentiment._DAY_CACHE.clear()
    yield
    sentiment._MONTH_CACHE.clear()
    sentiment._DAY_CACHE.clear()


def _limit_closes(start: float, count: int) -> list[float]:
    """连续涨停收盘价(与 derive_daily 同一舍入:昨收×1.10 四舍五入到分)。"""
    out: list[float] = []
    price = start
    for _ in range(count):
        price = round(price * LIMIT + 1e-9, 2)
        out.append(price)
    return out


def _stock_rows(code: str, boards: int, warmup: int = 8, start: float = 10.0,
                today: dict | None = None) -> list[dict]:
    """warmup 根平盘 → boards 根涨停(末根=PREV) → 可选的当日K线。"""
    rows: list[dict] = []
    last = len(DAYS) - 1                              # TODAY 下标;末根涨停落在 PREV
    flat_days = DAYS[last - boards - warmup:last - boards]
    assert len(flat_days) == warmup
    for day in flat_days:
        rows.append(_bar(code, day, start))
    limit_days = DAYS[last - boards:last]
    closes = _limit_closes(start, boards)
    for day, close in zip(limit_days, closes, strict=True):
        rows.append(_bar(code, day, close, open_price=start, high=close, low=start))
    if today is not None:
        rows.append(_bar(code, TODAY, **today))
    return rows


def _bar(code: str, day: pd.Timestamp, close: float, open_price: float | None = None,
         high: float | None = None, low: float | None = None) -> dict:
    return {"vt_symbol": code, "trade_date": day, "open_price": open_price or close,
            "high_price": high or max(open_price or close, close),
            "low_price": low or min(open_price or close, close), "close_price": close,
            "volume": 1000.0, "turnover_rate": 2.5}


@pytest.fixture()
def window() -> pd.DataFrame:
    """A 二板今封板晋级 / B 三板今深低开断板 / C 二板今顶格开炸板 / D 四板今停牌 /
    E 上市不足5根日线的新股(两连板也不计)。"""
    rows = [
        # 2板:昨收 12.10,涨停价 13.31;今开 12.71(+5.04%)收在涨停价 → 封板晋级
        *_stock_rows("A", 2, today={"close": 13.31, "open_price": 12.71,
                                    "high": 13.31, "low": 12.30}),
        # 3板:昨收 13.31,涨停价 14.64;今开 12.51(-6.01%)全天离板很远 → 断板
        *_stock_rows("B", 3, today={"close": 12.40, "open_price": 12.51,
                                    "high": 12.80, "low": 12.20}),
        # 2板:顶格 13.31 开盘(+10.0%)后开板收 12.80 → 炸板
        *_stock_rows("C", 2, today={"close": 12.80, "open_price": 13.31,
                                    "high": 13.31, "low": 12.50}),
        *_stock_rows("D", 4),                 # 昨收 14.64,今日停牌
        *_stock_rows("E", 2, warmup=2),
    ]
    # 买入日之后的日线(收益 E3):A 封板次日再板、第三天断板收 14.00;C 炸板次日收 12.00
    rows += [
        _bar("A", AFTER[0], 14.64, open_price=13.5, high=14.64, low=13.4),
        _bar("A", AFTER[1], 14.0, open_price=14.2, high=14.5, low=13.9),
        _bar("C", AFTER[0], 12.0, open_price=12.5, high=12.8, low=12.2),
    ]
    frame = pd.DataFrame(rows)
    frame["volume"] = frame["volume"].astype(float)
    return frame


def test_open_bucket_thresholds_match_hpr_today_window() -> None:
    assert sentiment.open_bucket(10.03) == "cap"
    assert sentiment.open_bucket(9.5) == "cap"
    assert sentiment.open_bucket(9.49) == "high"
    assert sentiment.open_bucket(3.0) == "high"
    assert sentiment.open_bucket(2.99) == "flat"
    assert sentiment.open_bucket(0.0) == "flat"
    assert sentiment.open_bucket(-0.01) == "low"
    assert sentiment.open_bucket(-5.0) == "low"
    assert sentiment.open_bucket(-5.01) == "deep"


def test_candidate_symbols_only_exact_limit_closes_on_signal_day() -> None:
    short = pd.DataFrame([
        # 代码, 日期, 收盘
        ("A", DAYS[-3], 12.10), ("A", PREV, 13.31),      # 12.10×1.1=13.31 命中
        ("B", DAYS[-3], 10.00), ("B", PREV, 11.00),      # 命中
        ("C", DAYS[-3], 10.00), ("C", PREV, 10.99),      # 差一分不是涨停
        ("N", PREV, 11.00),                              # 信号日才上市,没有昨收
    ], columns=["vt_symbol", "trade_date", "close_price"])
    assert sentiment.candidate_symbols(short, PREV) == ["A", "B"]


def test_build_ladder_marks_sealed_broken_failed_and_suspended(window: pd.DataFrame) -> None:
    entries, stats = sentiment.build_ladder(window, PREV, TODAY, {"A": "甲"})
    by = {str(e["vt_symbol"]): e for e in entries}
    assert set(by) == {"A", "B", "C", "D"}      # E 上市不足 5 根日线,不计连板
    assert stats["mkt_lim_prev"] == 4           # 信号日涨停家数同资格口径(E 不计)
    assert by["A"]["name"] == "甲"
    assert by["A"]["n_board"] == 2 and by["A"]["sealed"] and by["A"]["streak_today"] == 3
    assert by["A"]["auction_pct"] == 5.04 and by["A"]["open_bucket"] == "high"
    assert by["A"]["prev_close"] == 12.10 and by["A"]["limit_price"] == 13.31
    assert by["B"]["n_board"] == 3 and by["B"]["touched"] is False and by["B"]["sealed"] is False
    assert by["B"]["open_bucket"] == "deep" and by["B"]["streak_today"] == 0
    assert by["C"]["cap_open"] and by["C"]["touched"] and by["C"]["sealed"] is False
    assert by["C"]["open_bucket"] == "cap" and by["C"]["auction_pct"] == 10.0
    assert by["D"]["suspended"] and by["D"]["auction_pct"] is None and by["D"]["n_board"] == 4
    # 高板位在前;同板位竞价强者在前
    assert [str(e["vt_symbol"]) for e in entries] == ["D", "B", "C", "A"]
    # 收益(E3)=今开<9.5%、触板且非全天一字才买:A 再板一天后断板卖(+6.14%)
    assert by["A"]["e3_ret_pct"] == 6.14 and by["A"]["e3_exit_reason"] == "break_close"
    assert by["A"]["e3_exit_date"] == AFTER[1].date().isoformat() and by["A"]["e3_unfinished"] is False
    # C 顶格开后虽然炸板,仍受「今开≥9.5%一律不买」硬规则约束,不能算收益
    assert by["C"]["e3_ret_pct"] is None and by["C"]["e3_exit_reason"] is None
    assert by["C"]["e3_unfinished"] is False
    # 未触板打不进、停牌无当日:不算收益,也不是持有中
    assert by["B"]["e3_ret_pct"] is None and by["B"]["e3_unfinished"] is False
    assert by["D"]["e3_ret_pct"] is None


def test_e3_uses_rounded_cap_threshold_and_keeps_9_to_9_5(window: pd.DataFrame) -> None:
    """可买门槛与回测一致:9.09% 仍可买;竞价显示 9.50% 即顶格回避,即使盘中开板。"""
    for open_price, expected_pct, buyable in [(13.20, 9.09, True), (13.25, 9.50, False)]:
        changed = window.copy()
        mask = (changed["vt_symbol"] == "C") & (changed["trade_date"] == TODAY)
        changed.loc[mask, "open_price"] = open_price
        entries, _ = sentiment.build_ladder(changed, PREV, TODAY)
        c = next(e for e in entries if e["vt_symbol"] == "C")
        assert c["auction_pct"] == expected_pct and c["touched"] and not c["one_word"]
        if buyable:
            assert c["e3_ret_pct"] == -9.09 and c["e3_exit_reason"] == "break_day_close"
            assert c["e3_exit_date"] == AFTER[0].date().isoformat()
        else:
            assert c["open_bucket"] == "cap" and c["e3_ret_pct"] is None
            assert c["e3_exit_reason"] is None and c["e3_unfinished"] is False


def test_e3_marks_unfinished_at_data_tail_and_skips_one_word(window: pd.DataFrame) -> None:
    tail = window[window["trade_date"] <= TODAY]            # 砍掉买入日之后的日线 = 数据尾部
    entries, _ = sentiment.build_ladder(tail, PREV, TODAY)
    by = {str(e["vt_symbol"]): e for e in entries}
    assert by["A"]["e3_ret_pct"] is None and by["A"]["e3_unfinished"] is True   # 持有中
    assert by["A"]["e3_exit_reason"] is None
    # 全天一字买不进:不算收益,也不是持有中
    one_word = window.copy()
    mask = (one_word["vt_symbol"] == "A") & (one_word["trade_date"] == TODAY)
    one_word.loc[mask, ["open_price", "high_price", "low_price", "close_price"]] = 13.31
    entries, _ = sentiment.build_ladder(one_word, PREV, TODAY)
    a = next(e for e in entries if e["vt_symbol"] == "A")
    assert a["one_word"] and a["e3_ret_pct"] is None and a["e3_unfinished"] is False


def test_xiaxia_precision_has_e3_at_68_75_without_limit_touch() -> None:
    rows = _stock_rows("X", 2, start=52.13,
                       today={"close": 66.08, "open_price": 62.64, "high": 69.28, "low": 61.52})
    rows.append(_bar("X", AFTER[0], 66.13, open_price=66.08, high=68.20, low=63.70))
    entries, _ = sentiment.build_ladder(pd.DataFrame(rows), PREV, TODAY)
    x = entries[0]
    assert x["vt_symbol"] == "X" and x["prev_close"] == 63.07 and x["limit_price"] == 69.38
    assert x["touched"] is False and x["sealed"] is False
    # 严格突破+9%的首个可报价=68.75;次日收盘66.13退出,不再傻等69.38涨停价。
    assert x["e3_ret_pct"] == -3.81 and x["e3_exit_reason"] == "break_day_close"


def test_summarize_counts_buckets_and_promotion(window: pd.DataFrame) -> None:
    entries, _ = sentiment.build_ladder(window, PREV, TODAY)
    summary = sentiment.summarize(entries)
    assert summary["n"] == 4 and summary["n2"] == 2 and summary["n3"] == 1 and summary["n4p"] == 1
    assert summary["suspended"] == 1
    assert summary["open_buckets"] == {"cap": 1, "high": 1, "flat": 0, "low": 0, "deep": 1}
    assert summary["sealed"] == 1 and summary["broken"] == 1 and summary["failed"] == 1
    assert summary["max_board"] == 3
    assert summary["avg_auction_pct"] == round((5.04 - 6.01 + 10.0) / 3, 2)
    assert summary["median_auction_pct"] == 5.04
    assert summary["e3_n"] == 1 and summary["e3_win"] == 1 and summary["e3_unfinished"] == 0
    assert summary["e3_avg_pct"] == 6.14   # 顶格 C 不进可买收益样本
    assert sentiment.summarize([])["avg_auction_pct"] is None


def test_day_sentiment_unavailable_off_trading_day(monkeypatch) -> None:
    monkeypatch.setattr(sentiment, "get_engine", lambda: None)
    short = pd.DataFrame({"vt_symbol": ["A"], "trade_date": [PREV], "close_price": [11.0]})
    monkeypatch.setattr(sentiment, "_load_short_bars", lambda engine, start, end: short)
    out = sentiment.day_sentiment((TODAY + pd.Timedelta(days=1)).date())   # 合成日历里没有这天
    assert out["status"] == "unavailable"
    assert "交易日" in out["reason"]


def test_day_sentiment_assembles_payload(monkeypatch, window: pd.DataFrame) -> None:
    monkeypatch.setattr(sentiment, "get_engine", lambda: None)
    short = pd.DataFrame([
        ("A", DAYS[-3], 11.00), ("A", PREV, 12.10),
        ("B", DAYS[-3], 12.10), ("B", PREV, 13.31),
        ("C", DAYS[-3], 11.00), ("C", PREV, 12.10),
        ("D", DAYS[-3], 13.31), ("D", PREV, 14.64),
        ("E", DAYS[-3], 11.00), ("E", PREV, 12.10),
        ("X.SSE", TODAY, 10.0),                          # X 非主板/ST,宇宙外
    ], columns=["vt_symbol", "trade_date", "close_price"])
    seen: dict[str, object] = {}

    def fake_short(engine, start, end):
        seen["short"] = (start, end)
        return short

    monkeypatch.setattr(sentiment, "_load_short_bars", fake_short)
    universe = pd.DataFrame({"vt_symbol": ["A", "B", "C", "D", "E"],
                             "name": ["甲", "乙", "丙", "丁", "戊"]})
    monkeypatch.setattr(pool_mod, "load_universe", lambda engine: universe)

    def fake_window(engine, symbols, start, end):
        seen["symbols"], seen["start"], seen["end"] = symbols, start, end
        return window[window["vt_symbol"].isin(symbols)]

    monkeypatch.setattr(sentiment, "_load_window_bars", fake_window)
    out = sentiment.day_sentiment(TODAY.date())
    assert out["status"] == "ok"
    assert out["trade_date"] == TODAY.date().isoformat()
    assert out["prev_date"] == PREV.date().isoformat()
    assert out["summary"]["n"] == 4
    assert out["summary"]["mkt_lim_prev"] == 4      # 昨日主板非ST涨停 4 家(新股E不足5根日线不计)
    assert [e["vt_symbol"] for e in out["entries"]] == ["D", "B", "C", "A"]
    assert out["entries"][0]["name"] == "丁"
    assert seen["symbols"] == ["A", "B", "C", "D", "E"]
    assert seen["start"] == PREV - pd.Timedelta(days=pool_mod._LOOKBACK_CAL_DAYS)
    assert seen["end"] == TODAY + pd.Timedelta(days=sentiment._FORWARD_CAL_DAYS)   # 多带买入日之后的日线
    assert seen["short"] == (TODAY - pd.Timedelta(days=sentiment._SHORT_CAL_DAYS), TODAY)
    assert out["summary"]["e3_n"] == 1
    assert "竞价" in out["caliber"]


def test_month_sentiment_lists_every_trading_day_and_caches(monkeypatch, window: pd.DataFrame) -> None:
    """月度条:当月每个交易日一行(无梯队也占位),摘要与单日口径一致,进程内缓存只算一次。"""
    monkeypatch.setattr(sentiment, "get_engine", lambda: None)
    pre = pd.to_datetime(["2023-12-27", "2023-12-28", "2023-12-29"])   # 月前交易日,保证首日有「昨日」
    # 短窗=整月日历:A 在月前与月初都是 10.0 平盘(与 window 夹具里 A 的平盘段相接)
    short = pd.concat([
        window.loc[window["trade_date"] <= TODAY, ["vt_symbol", "trade_date", "close_price"]],
        pd.DataFrame({"vt_symbol": "A", "trade_date": pre.append(DAYS[:9]), "close_price": 10.0}),
    ], ignore_index=True)
    calls: dict[str, int] = {"short": 0, "window": 0}

    def fake_short(engine, start, end):
        calls["short"] += 1
        return short[(short["trade_date"] >= start) & (short["trade_date"] <= end)]

    def fake_window(engine, symbols, start, end):
        calls["window"] += 1
        seen = (symbols, start, end)
        calls["args"] = seen
        return window[window["vt_symbol"].isin(symbols)]

    monkeypatch.setattr(sentiment, "_load_short_bars", fake_short)
    monkeypatch.setattr(sentiment, "_load_window_bars", fake_window)
    universe = pd.DataFrame({"vt_symbol": ["A", "B", "C", "D", "E"],
                             "name": ["甲", "乙", "丙", "丁", "戊"]})
    monkeypatch.setattr(pool_mod, "load_universe", lambda engine: universe)

    out = sentiment.month_sentiment("2024-01")
    assert out["status"] == "ok" and out["month"] == "2024-01"
    days = out["days"]
    assert [d["trade_date"] for d in days] == [d.date().isoformat() for d in DAYS]   # 20 个交易日全占位
    assert days[0]["prev_date"] == pre[-1].date().isoformat()
    assert days[0]["summary"]["n"] == 0 and days[0]["summary"]["max_board"] == 0
    assert days[0]["summary"]["prev_top_board"] == 0
    # 倒数第三日:前一日 D 已 2 连板 → 梯队 1 只;倒数第二日:前一日 D 3 板、B 2 板 → 2 只
    assert days[-3]["summary"]["n"] == 1 and days[-2]["summary"]["n"] == 2
    last = days[-1]
    assert last["trade_date"] == TODAY.date().isoformat()
    assert last["prev_date"] == PREV.date().isoformat()
    assert last["summary"]["n"] == 4 and last["summary"]["max_board"] == 3
    assert last["summary"]["prev_top_board"] == 4 and last["summary"]["mkt_lim_prev"] == 4
    assert calls["short"] == 1 and calls["window"] == 1
    assert calls["args"][0] == ["A", "B", "C", "D", "E"]     # 全月粗筛并集,一次拉回(E 的资格在窗口里被剔回)
    assert calls["args"][1] == pre[-1] - pd.Timedelta(days=sentiment._LOOKBACK_CAL_DAYS)
    # 窗口拉到自然月底再多带 45 天(月末几天的收益 E3 要走到退出)
    assert calls["args"][2] == TODAY + pd.offsets.MonthEnd(0) + pd.Timedelta(days=sentiment._FORWARD_CAL_DAYS)

    again = sentiment.month_sentiment("2024-01")
    assert again == out and calls["short"] == 1 and calls["window"] == 1   # 命中缓存不重算


def test_month_summary_warms_day_cache_for_stepping_through_days(monkeypatch, window: pd.DataFrame) -> None:
    """月度条算完 → 当月每天的逐票梯队进单日缓存,逐日翻看不再打库;且与单日接口逐项一致。"""
    monkeypatch.setattr(sentiment, "get_engine", lambda: None)
    pre = pd.to_datetime(["2023-12-27", "2023-12-28", "2023-12-29"])
    short = pd.concat([
        window.loc[window["trade_date"] <= TODAY, ["vt_symbol", "trade_date", "close_price"]],
        pd.DataFrame({"vt_symbol": "A", "trade_date": pre.append(DAYS[:9]), "close_price": 10.0}),
    ], ignore_index=True)
    calls: dict[str, int] = {"short": 0, "window": 0}

    def fake_short(engine, start, end):
        calls["short"] += 1
        return short[(short["trade_date"] >= start) & (short["trade_date"] <= end)]

    def fake_window(engine, symbols, start, end):
        calls["window"] += 1
        return window[window["vt_symbol"].isin(symbols)]

    monkeypatch.setattr(sentiment, "_load_short_bars", fake_short)
    monkeypatch.setattr(sentiment, "_load_window_bars", fake_window)
    universe = pd.DataFrame({"vt_symbol": ["A", "B", "C", "D", "E"],
                             "name": ["甲", "乙", "丙", "丁", "戊"]})
    monkeypatch.setattr(pool_mod, "load_universe", lambda engine: universe)

    direct = sentiment.day_sentiment(TODAY.date())            # 先单独算一次,留作对照
    assert calls == {"short": 1, "window": 1}
    sentiment._DAY_CACHE.clear()
    calls.update(short=0, window=0)

    sentiment.month_sentiment("2024-01")
    assert calls == {"short": 1, "window": 1}
    calls.update(short=0, window=0)
    for day in DAYS:
        assert sentiment.day_sentiment(day.date())["status"] == "ok"
    assert calls == {"short": 0, "window": 0}                 # 整月翻看零打库
    assert sentiment.day_sentiment(TODAY.date()) == direct    # 与单日接口逐项一致(含逐票 E3)

    # 缓存时长:当月 10 分钟、往月 6 小时;非交易日的 unavailable 不进缓存
    assert sentiment._ttl("2024-01") == sentiment._TTL_PAST_MONTH
    assert sentiment._ttl(datetime.now(sentiment.SHANGHAI).strftime("%Y-%m")) == sentiment._TTL_CURRENT_MONTH
    before = dict(sentiment._DAY_CACHE)
    assert sentiment.day_sentiment((TODAY + pd.Timedelta(days=1)).date())["status"] == "unavailable"
    assert dict(sentiment._DAY_CACHE) == before


def test_month_sentiment_unavailable_without_bars(monkeypatch) -> None:
    monkeypatch.setattr(sentiment, "get_engine", lambda: None)
    monkeypatch.setattr(sentiment, "_load_short_bars",
                        lambda engine, start, end: pd.DataFrame(
                            columns=["vt_symbol", "trade_date", "close_price"]))
    out = sentiment.month_sentiment("2030-01")
    assert out["status"] == "unavailable"
    assert "日线" in out["reason"]


def test_sentiment_api_wraps_payload_and_maps_failures(monkeypatch) -> None:
    payload = {"status": "ok", "trade_date": "2024-01-29", "entries": [], "summary": {"n": 0}}
    monkeypatch.setattr(service, "get_sentiment", lambda trade_date: payload)
    with TestClient(create_app()) as client:
        res = client.get("/api/high-relay/sentiment", params={"date": "2024-01-29"})
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True and body["data"] == payload

    def boom(_trade_date: date) -> dict:
        raise RuntimeError("db down")

    monkeypatch.setattr(service, "get_sentiment", boom)
    with TestClient(create_app()) as client:
        res = client.get("/api/high-relay/sentiment", params={"date": "2024-01-29"})
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "HPR_SENTIMENT_UNAVAILABLE"


def test_sentiment_month_api_validates_month_and_maps_failures(monkeypatch) -> None:
    month_payload = {"status": "ok", "month": "2024-01",
                     "days": [{"trade_date": "2024-01-02", "prev_date": "2023-12-29",
                               "summary": {"n": 0}}]}
    monkeypatch.setattr(service, "get_sentiment_month", lambda month: month_payload)
    with TestClient(create_app()) as client:
        res = client.get("/api/high-relay/sentiment/month", params={"month": "2024-01"})
        assert res.status_code == 200
        assert res.json()["data"] == month_payload
        assert client.get("/api/high-relay/sentiment/month", params={"month": "2024-1"}).status_code == 422

    def boom(_month: str) -> dict:
        raise RuntimeError("db down")

    monkeypatch.setattr(service, "get_sentiment_month", boom)
    with TestClient(create_app()) as client:
        res = client.get("/api/high-relay/sentiment/month", params={"month": "2024-01"})
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "HPR_SENTIMENT_MONTH_UNAVAILABLE"
