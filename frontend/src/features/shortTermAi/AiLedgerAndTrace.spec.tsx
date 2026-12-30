import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { AiFupanRun, AiFupanRunEvent, AiLedgerItem, AiLedgerPayload } from "@/api/shortTermAi";
import { AiFupanLedgerView, buildEquityCurve } from "./AiFupanLedgerView";
import { AiFupanTraceView } from "./AiFupanTraceView";

const BASE_ITEM: AiLedgerItem = {
  d_date: "2026-12-25", vt_symbol: "002439.SZSE", code: "002439", name: "启明星辰",
  kind: "主选 1", score: 87, role: "反包龙头", limit_price: 21.3, d_close: 19.36,
  auction_range: "19.36～20.13 元", auction_low: 19.36, auction_high: 20.13,
  t_date: "2026-12-28", t_open: 19.6, t_open_pct: 1.24, t_close_pct: 10.02,
  t_touched: true, t_sealed: true, entry_date: "2026-12-28", entry_price: 21.3,
  exit_date: "2026-12-29", exit_price: 22.5, ret_pct: 5.63,
  status: "closed", status_label: "已平仓", reason: "T+1 开盘价卖出",
};

const PAYLOAD: AiLedgerPayload = {
  rule_note: "模拟口径：测试说明",
  summary: { total: 2, closed_count: 1, not_filled_count: 1, holding_count: 0, pending_count: 0, win_rate: 100, avg_ret: 5.63, sum_ret: 5.63, max_ret: 5.63, min_ret: 5.63 },
  main_summary: { total: 1, closed_count: 1, not_filled_count: 0, holding_count: 0, pending_count: 0, win_rate: 100, avg_ret: 5.63, sum_ret: 5.63, max_ret: 5.63, min_ret: 5.63 },
  items: [
    BASE_ITEM,
    { ...BASE_ITEM, kind: "替代标的", code: "002491", name: "通鼎互联", vt_symbol: "002491.SZSE", status: "not_filled", status_label: "未成交", ret_pct: null, entry_price: null, exit_price: null, reason: "竞价高开高于区间上沿" },
  ],
};

describe("buildEquityCurve 累计收益曲线", () => {
  it("按平仓日归集并累计单利收益", () => {
    const items = [
      { ...BASE_ITEM, exit_date: "2026-12-26", ret_pct: 5 },
      { ...BASE_ITEM, code: "600001", exit_date: "2026-12-26", ret_pct: -2 },
      { ...BASE_ITEM, code: "600002", exit_date: "2026-12-29", ret_pct: 3 },
    ];
    const curve = buildEquityCurve(items);
    expect(curve).toEqual([
      { date: "2026-12-26", count: 2, day_sum: 3, cum_ret: 3 },
      { date: "2026-12-29", count: 1, day_sum: 3, cum_ret: 6 },
    ]);
  });
});

describe("AiFupanLedgerView 历史交割单", () => {
  it("展示统计卡片、买卖明细与未成交原因", () => {
    const html = renderToStaticMarkup(<MemoryRouter><AiFupanLedgerView payload={PAYLOAD} /></MemoryRouter>);
    expect(html).toContain("历史交割单");
    expect(html).toContain("启明星辰");
    expect(html).toContain("+5.63%");
    expect(html).toContain("已平仓");
    expect(html).toContain("未成交");
    expect(html).toContain("竞价高开高于区间上沿");
    expect(html).toContain("仅看主选");
  });

  it("空列表显示自动入单说明", () => {
    const empty = { ...PAYLOAD, items: [] };
    const html = renderToStaticMarkup(<MemoryRouter><AiFupanLedgerView payload={empty} /></MemoryRouter>);
    expect(html).toContain("暂无交割记录");
  });
});

const RUN: AiFupanRun = {
  id: 7, trade_date: "2026-12-29", status: "failed", source: "manual", model: "k3.2-flash",
  return_code: 1, duration_seconds: 42.3, usage: { input: 500, output: 120, cacheRead: 200, reasoning: 80, tool_calls: 2 },
  error: "复盘正文未通过完整性校验", work_dir: "/app/data/ai-fupan/runs/test", started_at: "2026-12-29T11:00:00Z", finished_at: "2026-12-29T11:00:42Z",
};

const EVENTS: AiFupanRunEvent[] = [
  { id: 1, kind: "status", title: "启动 pi 复盘", summary: "模型 k3.2-flash", detail: null, tool_name: null, args_json: null, duration_ms: null, is_error: false, created_at: null },
  { id: 2, kind: "thinking", title: "第 1 轮思考（12 字）", summary: "先看涨停池", detail: "先看涨停池数量再定主线", tool_name: null, args_json: null, duration_ms: null, is_error: false, created_at: null },
  { id: 3, kind: "tool", title: "工具调用 · limit_pools（失败）", summary: "fetch failed", detail: "{\"error\":\"数据缺失\"}", tool_name: "limit_pools", args_json: { date: "2026-12-29" }, duration_ms: 301, is_error: true, created_at: null },
  { id: 4, kind: "error", title: "pi 进程异常退出", summary: "退出码 1", detail: "stderr tail", tool_name: null, args_json: null, duration_ms: null, is_error: true, created_at: null },
];

describe("AiFupanTraceView 执行过程", () => {
  it("展示运行列表、token 统计、工具入参返回与错误详情", () => {
    const html = renderToStaticMarkup(
      <AiFupanTraceView runs={[RUN]} run={RUN} events={EVENTS} onSelectRun={() => undefined} />,
    );
    expect(html).toContain("pi 运行记录");
    expect(html).toContain("缓存命中");
    expect(html).toContain("limit_pools");
    expect(html).toContain("2026-12-29");
    expect(html).toContain("先看涨停池数量再定主线");
    expect(html).toContain("复盘正文未通过完整性校验");
    expect(html).toContain("stderr tail");
  });

  it("空运行时给出引导提示", () => {
    const html = renderToStaticMarkup(
      <AiFupanTraceView runs={[]} run={null} events={[]} onSelectRun={() => undefined} />,
    );
    expect(html).toContain("选择左侧任意一次运行");
  });
});
