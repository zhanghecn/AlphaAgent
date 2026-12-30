"""历史交割单结算与 pi 轨迹解析单元测试（纯计算 + 临时文件，无需真实 DB）。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace

from alphaagent.server.services.ai_shortline import ledger, trace

D = date(2026, 12, 24)
T = date(2026, 12, 25)
T1 = date(2026, 12, 28)
T2 = date(2026, 12, 29)
CAL = [D, T, T1, T2]


def _trade(code="002491", limit_price=11.0, lo=10.05, hi=10.4, kind="主选 1"):
    return {
        "d_date": D, "vt_symbol": f"{code}.SZSE", "code": code, "name": "测试股",
        "kind": kind, "score": 82, "role": "换手龙", "limit_price": limit_price,
        "d_close": 10.0, "auction_low": lo, "auction_high": hi, "auction_text": f"{lo}～{hi} 元",
    }


def test_ledger_closed_win_and_summary():
    t = _trade()
    bars = {"002491.SZSE": {
        T: {"o": 10.2, "h": 11.0, "l": 10.15, "c": 11.0},
        T1: {"o": 11.44, "h": 11.8, "l": 11.1, "c": 11.5},
    }}
    items = ledger.evaluate_trades([t], bars, CAL, sell="open")
    it = items[0]
    assert it["status"] == "closed"
    assert it["entry_price"] == 11.0 and it["exit_price"] == 11.44
    assert it["ret_pct"] == 4.0
    assert it["t_sealed"] is True
    s = ledger.summarize_trades(items)
    assert s["closed_count"] == 1 and s["win_rate"] == 100.0 and s["avg_ret"] == 4.0


def test_ledger_not_filled_reasons():
    # 1) 竞价高开超原上沿也不卡（新规则不看竞价区间/涨幅，盘中回封封死即成交）
    it1 = ledger.evaluate_trades([_trade()], {"002491.SZSE": {
        T: {"o": 10.8, "h": 11.0, "l": 10.7, "c": 11.0}, T1: {"o": 11.5, "h": 11.5, "l": 11.0, "c": 11.2},
    }}, CAL, sell="open")[0]
    assert it1["status"] == "closed"

    # 2) 盘中未触板
    it2 = ledger.evaluate_trades([_trade()], {"002491.SZSE": {
        T: {"o": 10.2, "h": 10.8, "l": 10.1, "c": 10.5}, T1: {"o": 10.5, "h": 10.5, "l": 10.1, "c": 10.2},
    }}, CAL)[0]
    assert it2["status"] == "not_filled" and "未触及打板价" in it2["reason"]

    # 3) 涨停一字开
    it3 = ledger.evaluate_trades([_trade(lo=None, hi=None)], {"002491.SZSE": {
        T: {"o": 11.0, "h": 11.0, "l": 11.0, "c": 11.0}, T1: {"o": 11.5, "h": 11.5, "l": 11.0, "c": 11.2},
    }}, CAL)[0]
    assert it3["status"] == "not_filled" and "一字" in it3["reason"]


def test_ledger_pending_holding_and_limitdown_defer():
    # pending：T 日行情未到
    assert ledger.evaluate_trades([_trade()], {}, CAL)[0]["status"] == "pending"
    # holding：已成交但 T+1 未出
    hold = ledger.evaluate_trades([_trade()], {"002491.SZSE": {
        T: {"o": 10.2, "h": 11.0, "l": 10.1, "c": 11.0},
    }}, [D, T])[0]
    assert hold["status"] == "holding"
    # T+1 一字跌停顺延 T+2 开盘卖出
    def_price = ledger.limit_down_10pct(11.0)  # 11.0 涨停收 → 次日跌停价 9.90
    defer = ledger.evaluate_trades([_trade()], {"002491.SZSE": {
        T: {"o": 10.2, "h": 11.0, "l": 10.1, "c": 11.0},
        T1: {"o": def_price, "h": 10.2, "l": def_price, "c": def_price},
        T2: {"o": 10.45, "h": 10.8, "l": 10.4, "c": 10.7},
    }}, CAL, sell="open")[0]
    assert defer["status"] == "closed"
    assert defer["exit_date"] == T2.isoformat() and defer["exit_price"] == 10.45
    assert "顺延" in defer["reason"]


def test_parse_auction_bounds():
    assert ledger.parse_auction_bounds("13.68～14.08 元（+1%～+4%）") == (13.68, 14.08)
    assert ledger.parse_auction_bounds(None) == (None, None)


def test_trace_recorder_flush_partial_lines_and_pairing(tmp_path, monkeypatch):
    executed = []

    class FakeSession:
        def execute(self, stmt, params=None):
            executed.append(stmt)
            # insert().returning(id) 需要 scalar 返回新事件 id
            return SimpleNamespace(scalar=lambda: len(executed))

    @contextmanager
    def fake_scope():
        yield FakeSession()

    monkeypatch.setattr(trace, "session_scope", fake_scope)

    lines = [
        json.dumps({"type": "turn_start"}),
        json.dumps({"type": "tool_execution_start", "toolCallId": "tc1", "toolName": "limit_pools", "args": {}}),
        json.dumps({"type": "tool_execution_end", "toolCallId": "tc1", "toolName": "limit_pools", "result": {"content": [{"type": "text", "text": "{\"count\":60}"}]}, "isError": False, "durationMs": 123}),
        json.dumps({"type": "message_end", "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "先核对涨停池口径"}, {"type": "text", "text": "最终报告正文"}], "usage": {}}}),
    ]
    p = tmp_path / "pi.jsonl"
    first_part = lines[0] + "\n" + lines[1] + "\n" + lines[2][:30]
    p.write_text(first_part, encoding="utf-8")

    rec = trace.TraceRecorder(run_id=99)
    rec.flush_file(p, final=False)
    # 补齐第 2 条工具结束剩余字节并追加换行 + 第 3 条
    with p.open("a", encoding="utf-8") as f:
        f.write(lines[2][30:] + "\n" + lines[3] + "\n")
    rec.flush_file(p, final=True)

    # 工具开始与结束（补全后）在同一次 flush 合并为 1 条带耗时的完成事件，另有思考/正文插入
    inserts = [e for e in executed if "INSERT" in str(e).upper()]
    assert len(inserts) == 3  # tool + thinking + text 共 3 次 insert，无重复执行中行
    assert rec.tool_count == 1
    assert rec.thinking_count == 1


def test_trace_tool_pairing_same_batch_vs_cross_batch(monkeypatch):
    stats = {"inserts": [], "updates": []}
    counter = [0]

    class FakeSession:
        def execute(self, stmt, params=None):
            is_update = "UPDATE" in str(stmt).upper()
            counter[0] += 1
            if is_update:
                stats["updates"].append(stmt.compile().params)
            else:
                stats["inserts"].append(stmt.compile().params)
            return SimpleNamespace(scalar=lambda: counter[0])

    @contextmanager
    def fake_scope():
        yield FakeSession()

    monkeypatch.setattr(trace, "session_scope", fake_scope)
    rec = trace.TraceRecorder(run_id=5)

    s1 = json.dumps({"type": "tool_execution_start", "toolCallId": "a", "toolName": "limit_pools", "args": {}})
    e1 = json.dumps({"type": "tool_execution_end", "toolCallId": "a", "toolName": "limit_pools", "result": {"content": [{"type": "text", "text": "ok"}]}, "isError": False, "durationMs": 42})

    # 同批：只插 1 条，且已带 42ms 完成标题，没有遗留 pending
    rec.consume_lines([s1, e1])
    assert len(stats["inserts"]) == 1 and len(stats["updates"]) == 0
    assert "42 ms" in stats["inserts"][0]["title"] and rec._pending_tool_rows == {}

    # 跨批：先插 1 条 pending，下批 UPDATE 1 次，不再新增 insert
    s2 = json.dumps({"type": "tool_execution_start", "toolCallId": "b", "toolName": "stock_quotes", "args": {}})
    e2 = json.dumps({"type": "tool_execution_end", "toolCallId": "b", "toolName": "stock_quotes", "result": {"content": [{"type": "text", "text": "ok2"}]}, "isError": False, "durationMs": 55})
    rec.consume_lines([s2])
    assert len(stats["inserts"]) == 2 and len(stats["updates"]) == 0
    rec.consume_lines([e2])
    assert len(stats["inserts"]) == 2 and len(stats["updates"]) == 1
    assert rec._pending_tool_rows == {}



def test_ledger_no_lookahead_low_turnover_still_fills():
    # 盘中触板开过口但收盘换手仅 2.1%、收盘未封死：盘中已发生成交，绝不用收盘换手或收盘封死回推未成交
    it = ledger.evaluate_trades([_trade()], {"002491.SZSE": {
        T: {"o": 10.2, "h": 11.0, "l": 10.15, "c": 10.5, "to": 2.1},
        T1: {"o": 10.2, "h": 10.3, "l": 10.0, "c": 10.1},
    }}, CAL, sell="open")[0]
    assert it["status"] == "closed" and it["entry_price"] == 11.0
    assert it["ret_pct"] is not None and it["ret_pct"] < 0


def test_hard_rules_validation_catches_violations():
    from alphaagent.server.services.ai_shortline import parser

    base_parsed = {
        "summary": "谨慎开仓（第 3 档）",
        "picks": [{"kind": "主选 1", "name": "通鼎互联", "code": "002491", "vt_symbol": "002491.SZSE", "score": 85, "limit_price": 14.89}],
    }
    assert parser.validate_picks_hard_rules("", base_parsed, {"002491.SZSE": 13.54}) == []
    # 打板价算错
    bad_b = {**base_parsed, "picks": [{**base_parsed["picks"][0], "limit_price": 14.95}]}
    assert any("打板价" in e for e in parser.validate_picks_hard_rules("", bad_b, {"002491.SZSE": 13.54}))
    # 20cm 非主板
    bad_code = {**base_parsed, "picks": [{**base_parsed["picks"][0], "code": "300750", "vt_symbol": "300750.SZSE"}]}
    assert any("非沪深主板" in e for e in parser.validate_picks_hard_rules("", bad_code, {}))
    # 评分 <80
    bad_score = {**base_parsed, "picks": [{**base_parsed["picks"][0], "score": 73}]}
    assert any("低于 80" in e for e in parser.validate_picks_hard_rules("", bad_score, {}))
    # 空仓结论却给票
    bad_empty = {**base_parsed, "summary": "退潮档开关关闭，明日空仓观望"}
    assert any("空仓/开关关闭" in e for e in parser.validate_picks_hard_rules("", bad_empty, {}))


def test_parse_main_line_variants():
    from alphaagent.server.services.ai_shortline import parser
    md1 = "## 3. 主线判定\n- **绝对主线：信创 / 网络安全（大信创网安）**\n- **备选主线：无**\n\n## 4. 名单"
    assert parser.parse_main_line(md1) == "信创 / 网络安全"
    md2 = "## 3. 主线判定\n- **相对主线：汽车零部件/减速器链**\n\n## 4. 名单"
    assert parser.parse_main_line(md2) == "汽车零部件/减速器链"
    md3 = "## 3. 主线判定\n无明确主线，各板块一日游。\n\n## 4. 名单"
    assert parser.parse_main_line(md3) == "轮动/无明确达标主线"


def test_ledger_no_lookahead_ignores_eod_seal_pool_stats():
    # 收盘未封死、炸板>=4次、末封14:55均不能用来回推未成交；只有全天一字未开或未触B才不成交
    t2 = _trade()
    bars_unsealed = {"002491.SZSE": {
        T: {"o": 10.5, "h": 11.0, "l": 10.4, "c": 10.6},
        T1: {"o": 10.3, "h": 10.5, "l": 10.1, "c": 10.2},
    }}
    it1 = ledger.evaluate_trades([t2], bars_unsealed, CAL, pool_info={("002491.SZSE", T): {"last_limit_time": "14:55:00", "break_count": 12}}, sell="open")[0]
    assert it1["status"] == "closed" and it1["ret_pct"] < 0
    # 未触 B 与全天一字未开才是真未成交（盘中物理原因）
    bars_miss = {"002491.SZSE": {T: {"o": 10.2, "h": 10.8, "l": 10.1, "c": 10.5}, T1: {"o": 10.5, "h": 10.5, "l": 10.1, "c": 10.2}}}
    assert ledger.evaluate_trades([t2], bars_miss, CAL)[0]["status"] == "not_filled"
    bars_yizi = {"002491.SZSE": {T: {"o": 11.0, "h": 11.0, "l": 11.0, "c": 11.0}, T1: {"o": 11.5, "h": 11.5, "l": 11.0, "c": 11.2}}}
    assert ledger.evaluate_trades([t2], bars_yizi, CAL)[0]["status"] == "not_filled"


def test_ledger_strict_and_touch_same_no_lookahead_entry():
    t = _trade(lo=10.05, hi=10.4)
    bars = {"002491.SZSE": {
        T: {"o": 10.8, "h": 11.0, "l": 10.6, "c": 10.9, "to": 12.0},
        T1: {"o": 11.3, "h": 11.5, "l": 11.0, "c": 11.4},
    }}
    s = ledger.evaluate_trades([t], bars, CAL, rule="strict", sell="open")[0]
    m = ledger.evaluate_trades([t], bars, CAL, rule="touch", sell="open")[0]
    assert s["status"] == m["status"] == "closed"
    yizi_bars = {"002491.SZSE": {T: {"o": 11.0, "h": 11.0, "l": 11.0, "c": 11.0}, T1: {"o": 11.3, "h": 11.5, "l": 11.0, "c": 11.4}}}
    assert ledger.evaluate_trades([t], yizi_bars, CAL, rule="strict")[0]["status"] == "not_filled"


def test_ledger_rebreak_mode_fills_after_open_board():
    # D=12-09 收 7.55 → B=8.31 场景复刻：开 +9.93%、下探后回封、换手 12.99%、09:31 零炸封死
    t = {
        **_trade(code="000721", limit_price=8.31, lo=None, hi=None),
        "d_close": 7.55, "vt_symbol": "000721.SZSE", "name": "西安饮食", "entry_mode": "rebreak",
    }
    d_bar = {D: {"o": 7.55, "h": 7.55, "l": 7.55, "c": 7.55, "to": 2.4}}
    fill_bars = {"000721.SZSE": {**d_bar,
        T: {"o": 8.30, "h": 8.31, "l": 8.13, "c": 8.31, "to": 12.99},
        T1: {"o": 9.14, "h": 9.14, "l": 9.14, "c": 9.14},
    }}
    pinfo = {("000721.SZSE", T): {"break_count": 0, "last_limit_time": "09:31:12"}}
    it = ledger.evaluate_trades([t], fill_bars, CAL, pool_info=pinfo, rule="strict", sell="open")[0]
    assert it["status"] == "closed" and it["entry_mode"] == "rebreak"
    assert it["entry_price"] == 8.31 and it["exit_price"] == 9.14
    assert abs(it["ret_pct"] - 9.99) < 0.01

    # 全天一字未开板 → 回封买点未出现，不成交
    yizi_bars = {"000721.SZSE": {**d_bar,
        T: {"o": 8.31, "h": 8.31, "l": 8.31, "c": 8.31, "to": 2.0},
        T1: {"o": 9.14, "h": 9.14, "l": 9.14, "c": 9.14},
    }}
    yit = ledger.evaluate_trades([t], yizi_bars, CAL, rule="strict")[0]
    assert yit["status"] == "not_filled" and "全天一字封死未开板" in yit["reason"]


def test_parser_rebreak_auction_cell():
    from alphaagent.server.services.ai_shortline import parser
    md = """数据截至 2026-12-09 15:00（北京时间），收盘后数据。

## 4. 明日打板名单
| 类型与股票 | 龙头角色 | 当前结构 | 明日涨停价 B | 竞价区间 |
| --- | --- | --- | --- | --- |
| **主选 1：西安饮食（000721）** | 空间龙，得分（88 分） | 3 板一字 | **8.31 元** | 回封触发（竞价不买，盘中回封 B 8.31 元） |

## 5. 参数来源
"""
    parsed = parser.parse_report_summary(md)
    assert len(parsed["picks"]) == 1
    pk = parsed["picks"][0]
    assert pk["entry_mode"] == "rebreak" and pk["limit_price"] == 8.31
    assert ledger.parse_auction_bounds(pk["auction_range"]) == (None, None)


def test_ledger_e3_sell_matches_hpr_exit_rules():
    from alphaagent.server.services.high_relay.exit_rules import ExitDay, e3_exit
    # T 封涨停 11.0，T+1 再封涨停 12.1 不卖，T2 断板收 11.8 尾盘卖（E3 拿到断板日收盘）
    t = _trade(d_lbc=1) if False else {**_trade(), "d_lbc": 1}
    bars = {"002491.SZSE": {
        T: {"o": 10.2, "h": 11.0, "l": 10.15, "c": 11.0},
        T1: {"o": 11.44, "h": 12.1, "l": 11.4, "c": 12.1},
        T2: {"o": 12.2, "h": 12.3, "l": 11.5, "c": 11.8},
    }}
    it = ledger.evaluate_trades([t], bars, CAL, rule="touch", sell="e3")[0]
    assert it["status"] == "closed" and it["exit_date"] == T2.isoformat()
    assert it["exit_price"] == 11.8 and it["hold_days"] == 2
    assert abs(it["ret_pct"] - round((11.8 / 11.0 - 1) * 100, 2)) < 0.01

    # 与直接调用高位接力 e3_exit 结果完全一致
    ed = [
        ExitDay(open=11.44, low=11.4, close=12.1, prev_close=11.0, limit_up=True, limit_down=False, open_at_limit_down=False),
        ExitDay(open=12.2, low=11.5, close=11.8, prev_close=12.1, limit_up=False, limit_down=False, open_at_limit_down=False),
    ]
    ref = e3_exit(True, 1, ed)
    assert ref.offset == it["hold_days"] and abs(ref.price - it["exit_price"]) < 1e-9


def test_ledger_item_exposes_buy_date_and_sorts_by_it():
    t1 = {**_trade(code="000001"), "d_date": date(2026, 12, 21), "name": "太极股份"}
    t2 = {**_trade(code="000002"), "d_date": date(2026, 12, 18), "name": "较早复盘"}  # 下一交易日 12-21
    cal = [date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23)]
    bars = {
        "000001.SZSE": {date(2026, 12, 22): {"o": 17.33, "h": 17.33, "l": 16.0, "c": 16.5}},
        "000002.SZSE": {date(2026, 12, 21): {"o": 10.0, "h": 11.0, "l": 10.0, "c": 11.0}},
    }
    out = ledger.evaluate_trades([t1, t2], bars, cal, rule="touch", sell="open")
    assert [x["buy_date"] for x in out] == ["2026-12-22", "2026-12-21"]


def test_parser_new_buy_trigger_header():
    from alphaagent.server.services.ai_shortline import parser
    md = """数据截至 2026-11-27 15:00（北京时间），收盘后数据；D 日 = 11 月 27 日。

## 1. 数据时点与一句话结论
- **一句话结论**：谨慎开仓，主选测试股。

## 3. 主线判定
- **主线：测试板块**

## 4. 明日打板名单
| 类型与股票 | 龙头角色 | 当前结构 | 明日涨停价 B | 买入触发 |
| --- | --- | --- | --- | --- |
| **主选 1：测试股（000001）** | 换手核心，得分（86 分） | 2 板，换手 12% | **11.00 元** | 换手回封 B（累计换手≥8%后回封封死才买） |

## 5. 参数来源速查
"""
    parsed = parser.parse_report_summary(md)
    assert len(parsed["picks"]) == 1
    pk = parsed["picks"][0]
    assert pk["name"] == "测试股" and pk["limit_price"] == 11.0 and pk["score"] == 86
    assert ledger.parse_auction_bounds(pk["auction_range"]) == (None, None)


def test_ledger_strict_ignores_report_self_made_turnover_gate():
    t = {**_trade(), "auction_text": "换手回封 B（累计换手≥12%后回封封死才买）"}
    bars_low = {"002491.SZSE": {T: {"o": 10.2, "h": 11.0, "l": 10.1, "c": 11.0, "to": 4.93},
                                T1: {"o": 11.4, "h": 11.5, "l": 11.2, "c": 11.3}}}
    assert ledger.evaluate_trades([t], bars_low, CAL, rule="strict", sell="open")[0]["status"] == "closed"



def test_classify_board_type_rules():
    # 2 连板及以上为连板（即便带反包词也优先按严格连板）
    assert ledger.classify_board_type(3, True, True) == ("lianban", "3连板")
    assert ledger.classify_board_type(2, True, False) == ("lianban", "2连板")
    # 首板 + 昨日未板 + 近 10 日有其它板 = 反包
    assert ledger.classify_board_type(1, False, True) == ("fanbao", "反包")
    # 首板 + 近 10 日无其它板 = 纯首板
    assert ledger.classify_board_type(1, False, False) == ("first", "首板")
