import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { AiFupanReport, AiFupanReportMeta } from "@/api/shortTermAi";
import { AiFupanView, extractGateBadge } from "./AiFupanPage";

const META: AiFupanReportMeta = {
  trade_date: "2026-12-29",
  status: "succeeded",
  source: "job",
  model: "k3.2-flash",
  as_of: "2026-12-29 18:02",
  summary: "打板开关谨慎开启（第 3 档：分歧/轮动），单票 ≤1 成。",
  picks: [
    {
      kind: "主选 1",
      name: "通鼎互联",
      code: "002491",
      vt_symbol: "002491.SZSE",
      role: "主线换手连板龙 / 2 进 3 卡位",
      score: 82,
      limit_price: 14.89,
      auction_range: "13.68～14.08 元（+1%～+4%）",
    },
  ],
  duration_seconds: 391.2,
  usage: null,
  error: null,
  started_at: null,
  finished_at: null,
};

const REPORT: AiFupanReport = {
  ...META,
  report_md:
    "数据截至 2026-12-29 18:02（北京时间）\n\n## 1. 数据时点与一句话结论\n- 结论\n\n| 指标 | 数值 |\n|---|---|\n| 封板率 | 80% |\n\n以上是基于复盘数据的短线交易计划，非收益承诺，打板存在炸板与次日低开风险，严格执行仓位与止损纪律。",
};

function renderView(props: Partial<React.ComponentProps<typeof AiFupanView>> = {}) {
  return renderToStaticMarkup(
    <MemoryRouter>
      <AiFupanView
        items={[META]}
        selectedDate="2026-12-29"
        report={REPORT}
        running={null}
        onSelectDate={() => undefined}
        onGenerateLatest={() => undefined}
        onRegenerateDate={() => undefined}
        {...props}
      />
    </MemoryRouter>,
  );
}

describe("AiFupanView AI 短线推荐展示", () => {
  it("提取情绪档位标签", () => {
    expect(extractGateBadge(META.summary)).toBe("第 3 档：分歧/轮动");
    expect(extractGateBadge(null)).toBeNull();
  });

  it("渲染推荐卡片、打板价、竞价区间与完整 Markdown 表格报告", () => {
    const html = renderView({ report: { ...REPORT, main_line: "信创/网络安全" } });
    expect(html).toContain("主线：信创/网络安全");
    expect(html).toContain("通鼎互联");
    expect(html).toContain("002491.SZSE");
    expect(html).toContain("82 分");
    expect(html).toContain("14.89 元");
    expect(html).toContain("13.68～14.08 元（+1%～+4%）");
    expect(html).toContain("每日交易日报告全文");
    expect(html).toContain("<table");
    expect(html).toContain("80%");
    expect(html).toContain("第 3 档：分歧/轮动");
  });

  it("生成中展示轮询横幅并禁用手动按钮", () => {
    const html = renderView({ running: { ...META, status: "running", trade_date: "2026-12-30" } });
    expect(html).toContain('data-testid="ai-fupan-running-banner"');
    expect(html).toContain("2026-12-30");
    expect(html).toContain("disabled");
    const generatingHtml = renderView({
      report: null,
      running: { ...META, status: "running", trade_date: "2026-12-30" },
    });
    expect(generatingHtml).toContain('data-testid="ai-fupan-generating-placeholder"');
    expect(generatingHtml).not.toContain("尚未生成任何 AI 复盘报告");
  });

  it("无报告与失败状态分别给出提示和重试入口", () => {
    const emptyHtml = renderView({ report: null, items: [], selectedDate: null });
    expect(emptyHtml).toContain("尚未生成任何 AI 复盘报告");
    const failedHtml = renderView({
      report: { ...REPORT, status: "failed", report_md: "", error: "输出被截断" },
    });
    expect(failedHtml).toContain("复盘生成失败");
    expect(failedHtml).toContain("输出被截断");
    expect(failedHtml).toContain("重试生成此日");
  });
});
