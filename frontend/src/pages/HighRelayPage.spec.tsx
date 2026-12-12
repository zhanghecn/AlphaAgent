import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { ThemeProvider } from "@/theme/ThemeProvider";
import { ShortTermResearchPage } from "./ShortTermResearchPage";
import { HPR_LIVE_REFRESH_INTERVAL_MS } from "./HighRelayPage";
import { apiClient } from "@/api/client";
import type {
  HprKoujueTrade,
  HprLedgerTrade,
  HprLivePayload,
  HprQuizQuestion,
  HprSentimentDay,
  HprSentimentMonthPayload,
  HprSentimentPayload,
  HprSentimentSummary,
} from "@/api/highRelay";
import { fetchHprQuizMixed, fetchHprSentiment, fetchHprSentimentMonth } from "@/api/highRelay";
import {
  filterKoujueTrades,
  HprKoujueTradesPanel,
  koujueTradeMode,
  summarizeKoujueTrades,
} from "@/features/highRelay/HprKoujueTradesPanel";
import { basketReturn, HprLedgerView } from "@/features/highRelay/HprLedgerView";
import {
  boardGroupLabel,
  boardHeight,
  bucketLabel,
  dayNavigation,
  e3Label,
  groupLadder,
  heightTrend,
  HprSentimentModal,
  outcomeLabel,
  promotionRate,
  weekdayLabel,
} from "@/features/highRelay/HprSentimentModal";
import {
  heatClass,
  HprSentimentMonthStrip,
  monthGrid,
  topBoardText,
} from "@/features/highRelay/HprSentimentMonthStrip";
import { HprLiveView } from "@/features/highRelay/HprLiveView";
import * as HighRelayGuide from "@/features/highRelay/HprGuideView";
import { QuizRunner } from "@/features/highRelay/quiz/QuizRunner";
import { visibleBarsForWidth } from "@/features/highRelay/quiz/QuizKlineChart";
import { isWrongAnswer, judge, simulateMonth, summarize, quizQuestionId } from "@/features/highRelay/quiz/quizScore";
import { overwriteAnswer, saveAnswer } from "@/features/highRelay/quiz/quizProgress";

function withProviders(node: React.ReactElement, routerEntries: string[] = ["/"]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <ThemeProvider>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={routerEntries}>{node}</MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
}

const LIVE_PAYLOAD: HprLivePayload = {
  status: "ok",
  trade_date: "2026-09-04",
  stale: false,
  session_stage: "first_window",
  rules_version: "hpr-v2.0",
  dyn_group: { group: "strong", asof: "2026-09", label: "强市组" },
  counts: {
    pool: 3,
    actionable: 1,
    active: 1,
    signals: 1,
    by_group: { 二接三阴: 1, 三接四阳: 2 },
    by_point: { B1: 1 },
    by_weak_point: { K5: 1 },
    by_status: { watching: 2, holding: 1 },
  },
  mkt_lim_tm1: 38,
  group4_labels: {
    二接三阴: "二接三 · 阴地基",
    二接三阳: "二接三·阳地基",
    三接四阴: "三接四·阴地基",
    三接四阳: "三接四·阳地基",
  },
  point_labels: {
    A1: "A1 双平贴零",
    A2: "A2 一字转强",
    B1: "B1 强开系",
    B2: "B2 捡尸",
    C1: "C1 冒泡转弱",
    A3: "A3 高开低吸",
    B3: "B3 贴零温开",
    C2: "C2 四板换手",
    C3: "C3 一字换手",
  },
  point_levels: { A1: "A", A2: "A", B1: "A", B2: "A", C1: "A", A3: "A", B3: "A", C2: "A" },
  last_scan: null,
  entries: [
    {
      vt_symbol: "002403.SZSE",
      name: "爱仕达",
      group4: "二接三阴",
      n_board: 2,
      point: "B1",
      level: "B",
      actionable: true,
      avoid_static: null,
      auction_gate: null,
      action_hint: "今天开3~5,盘中触涨停价打",
      today_window: [[3.0, 5.0]],
      candidates: [
        { no: "B1", sub: "转温", name: "强开系", today: [3.0, 5.0], buy: "触板打" },
        { no: "B1", sub: "续强", name: "强开系", today: [6.0, 9.0], buy: "触板打" },
      ],
      weak_point: "—",
      weak_label: null,
      weak_hint: null,
      weak_windows: [],
      weak_candidates: [],
      b3_turn: null,
      strong_active: true,
      weak_active: false,
      active: true,
      prev_close: 15.0,
      limit_price: 16.5,
      foundation_yang: false,
      foundation_chg: -1.2,
      dist_h60: -20.9,
      ma_state: "++-",
      dist_ma10: -3.1,
      prior_height: null,
      prev_wave60: 0,
      prev_wave120: 0,
      chain: "下影→实体",
      b1_open: 1.1,
      b2_open: 7.2,
      b1_turn: 5.0,
      b2_turn: 6.5,
      turn_grad: 1.5,
      status: "holding",
      auction_pct: 2.1,
      opened: null,
      touched_at: "2026-09-04T09:41:00+08:00",
      entry_price: 16.5,
      entry_time: "2026-09-04T09:41:00+08:00",
      last_price: 16.5,
      change_pct: 10.0,
      sealed: true,
      streak_h: 1,
      exit_date: null,
      exit_price: null,
      exit_reason: null,
      ret_pct: null,
    },
    {
      vt_symbol: "605398.SSE",
      name: "新炬网络",
      group4: "三接四阳",
      n_board: 3,
      point: "—",
      level: "—",
      actionable: false,
      avoid_static: null,
      auction_gate: null,
      action_hint: null,
      today_window: [],
      candidates: [],
      weak_point: "K5",
      weak_label: "K5 二板贴零强开",
      weak_hint: "今天开6~9.5,盘中触涨停价打",
      weak_windows: [[6.0, 9.5]],
      weak_candidates: [
        { no: "K5", sub: null, name: "二板贴零强开", today: [6.0, 9.5], buy: "触板打" },
      ],
      b3_turn: null,
      strong_active: false,
      weak_active: false,
      active: false,
      paused_label: "弱市组未启用",
      prev_close: 20.0,
      limit_price: 22.0,
      foundation_yang: true,
      foundation_chg: 2.2,
      dist_h60: -16.1,
      ma_state: "+++",
      dist_ma10: 6.5,
      prior_height: null,
      prev_wave60: 0,
      prev_wave120: 0,
      chain: "实体→实体→下影",
      b1_open: 0.5,
      b2_open: 1.2,
      b1_turn: 4.0,
      b2_turn: 5.4,
      turn_grad: 1.4,
      status: "watching",
      auction_pct: 0.8,
      opened: null,
      touched_at: null,
      entry_price: null,
      entry_time: null,
      last_price: 20.4,
      change_pct: 2.0,
      sealed: null,
      streak_h: null,
      exit_date: null,
      exit_price: null,
      exit_reason: null,
      ret_pct: null,
    },
    {
      // 纯雷达票(两组都不命中):只看不做
      vt_symbol: "600196.SSE",
      name: "复星医药",
      group4: "三接四阳",
      n_board: 3,
      point: "—",
      level: "—",
      actionable: false,
      avoid_static: null,
      auction_gate: null,
      action_hint: null,
      today_window: [],
      candidates: [],
      weak_point: "—",
      weak_label: null,
      weak_hint: null,
      weak_windows: [],
      weak_candidates: [],
      b3_turn: null,
      strong_active: false,
      weak_active: false,
      active: false,
      prev_close: 20.0,
      limit_price: 22.0,
      foundation_yang: true,
      foundation_chg: 2.2,
      dist_h60: -16.1,
      ma_state: "+++",
      dist_ma10: 6.5,
      prior_height: null,
      prev_wave60: 0,
      prev_wave120: 0,
      chain: "实体→实体→下影",
      b1_open: 0.5,
      b2_open: 1.2,
      b1_turn: 4.0,
      b2_turn: 5.4,
      turn_grad: 1.4,
      status: "watching",
      auction_pct: 0.8,
      opened: null,
      touched_at: null,
      entry_price: null,
      entry_time: null,
      last_price: 20.4,
      change_pct: 2.0,
      sealed: null,
      streak_h: null,
      exit_date: null,
      exit_price: null,
      exit_reason: null,
      ret_pct: null,
    },
  ],
};

describe("HighRelayPage live refresh cadence", () => {
  it("polls the persisted pool snapshot every 30s during the session", () => {
    expect(HPR_LIVE_REFRESH_INTERVAL_MS).toBe(30 * 1000);
  });
});

describe("HprLiveView", () => {
  it("renders point badges, level marks and relay-specific status labels", () => {
    const html = renderToStaticMarkup(
      withProviders(
        <HprLiveView
          payload={LIVE_PAYLOAD}
          availableDates={["2026-09-04"]}
          selectedDate={null}
          onDateChange={() => undefined}
        />,
      ),
    );
    expect(html).toContain("高位接力 · 实时推荐");
    expect(html).toContain("早盘(09:30~09:45)");
    expect(html).toContain("B1 强开系");
    expect(html).toContain("🔵候选");
    expect(html).toContain("雷达");
    expect(html).toContain("打3板");
    expect(html).toContain("打4板");
    expect(html).toContain("持有中");
    expect(html).toContain("爱仕达");
    expect(html).toContain("下影→实体");
    // 方案点候选列表(主人定2026-10-14:方案点显示到子项级,可能不止一个):
    // B1 双子档并列;今开+2.1 落空两窗(降透明,无 ✓);title=分支完整出手条件
    expect(html).toContain("B1·转温 3~5");
    expect(html).toContain("B1·续强 6~9");
    expect(html).toContain("今天开3~5 · 盘中触涨停价打");  // title 悬浮完整条件
    expect(html).toContain("opacity-45");               // 竞价定型落空候选降透明
    // v7.1 动态口诀组:当前组横幅 + 弱市组命中票灰显(未启用)+K 候选徽章(紫系)
    expect(html).toContain("当前口诀组:强市组");
    expect(html).toContain("近一年哪组口诀赚得多就用哪组");
    expect(html).toContain("弱市组未启用");
    expect(html).toContain("K5 6~9.5");                 // K系候选徽章带窗(紫系)
    expect(html).toContain("出手 1");                    // active 口径(未启用组不计出手)
  });

  it("renders S3 counts and the triple-high candidate condition", () => {
    const entry = {
      ...LIVE_PAYLOAD.entries[0],
      vt_symbol: "600000.SSE",
      name: "三高位样本",
      group4: "3",
      n_board: 4,
      point: "S3" as const,
      candidates: [],
      triple_candidate: true,
      auction_pct: 3.8,
    };
    const html = renderToStaticMarkup(
      withProviders(
        <HprLiveView
          payload={{
            ...LIVE_PAYLOAD,
            counts: {
              ...LIVE_PAYLOAD.counts,
              by_special_point: { S1: 1, S3: 2 },
            },
            entries: [entry],
          }}
          availableDates={[]}
          selectedDate={null}
          onDateChange={() => undefined}
        />,
      ),
    );
    expect(html).toContain("S1 1");
    expect(html).toContain("S3 2");
    expect(html).toContain("S3 奇兵·三高低换手");
    expect(html).toContain("三高位一板换手最低,今开3~4.5且高于二板均开");
  });

  it("shows S1 auction pending and qualified explanations beside the badge", () => {
    const base = {
      ...LIVE_PAYLOAD.entries[0],
      point: "S1" as const,
      candidates: [],
      pair_candidate: true,
    };
    const pending = {
      ...base,
      vt_symbol: "002197.SZSE",
      auction_pct: null,
      action_hint: "9:25复核今开0~4;涨幅>9%买（当前竞价未出）",
    };
    const qualified = {
      ...base,
      vt_symbol: "600280.SSE",
      auction_pct: 2.34,
      action_hint: "今开+2.34%，在0~4竞价窗，等涨幅>9%买",
    };
    const html = renderToStaticMarkup(
      withProviders(
        <HprLiveView
          payload={{ ...LIVE_PAYLOAD, entries: [pending, qualified] }}
          availableDates={[]}
          selectedDate={null}
          onDateChange={() => undefined}
        />,
      ),
    );
    expect(html).toContain("当前竞价未出");
    expect(html).toContain("今开+2.34%，在0~4竞价窗，等涨幅&gt;9%买");
  });

  it("shows intraday sell alerts for open holdings (v7.36 两条提前跑)", () => {
    const html = renderToStaticMarkup(
      withProviders(
        <HprLiveView
          payload={{
            ...LIVE_PAYLOAD,
            holdings: [
              {
                vt_symbol: "002199.SZSE", name: "东晶电子", point: "B1", entry_date: "2026-11-24",
                entry_price: 11.44, streak_h: 4, boards: 7, sealed: true, last_price: 9.5,
                change_pct: -8.6, sell_alert: "intraday_break", sell_alert_at: "2026-11-28T10:12:00+08:00",
              },
              {
                vt_symbol: "000001.SZSE", name: "平安银行", point: "K5", entry_date: "2026-11-27",
                entry_price: 10, streak_h: 1, boards: 4, sealed: true, last_price: 10.2,
                change_pct: 2, sell_alert: null, sell_alert_at: null,
              },
            ],
          }}
          availableDates={[]}
          selectedDate={null}
          onDateChange={() => undefined}
        />,
      ),
    );
    expect(html).toContain("立马跑");
    expect(html).toContain("不是深开、盘中跌破昨收 -8% → 市价卖");
    expect(html).toContain("7 板");
    expect(html).toContain("在持：");
    expect(html).toContain("平安银行 4板");
  });
});

describe("HprLedgerView", () => {
  it("renders E3 exit reason labels and single E3 return column", () => {
    const html = renderToStaticMarkup(
      withProviders(
        <HprLedgerView
          caliber="测试口径"
          months={[{ month: "2026-09", count: 1, win_rate: 100, avg_ret_pct: 12.6, total_ret_pct: 12.6 }]}
          month="2026-09"
          onMonthChange={() => undefined}
          ledgerDays={[
            {
              trade_date: "2026-09-03",
              count: 1,
              win: 1,
              avg_ret_pct: 12.6,
              trades: [
                {
                  vt_symbol: "002403.SZSE",
                  name: "爱仕达",
                  point: "B1",
                  level: "B",
                  group4: "二接三阴",
                  entry_price: 16.5,
                  auction_pct: 2.1,
                  sealed: true,
                  streak_h: 2,
                  exit_date: "2026-09-05",
                  exit_price: 18.58,
                  exit_reason: "break_close",
                  ret_pct: 12.6,
                  touch: "09:45",
                },
              ],
            },
          ]}
        />,
      ),
    );
    expect(html).toContain("断板日卖");
    expect(html).toContain("2板");
    expect(html).toContain("B1");
    expect(html).not.toContain("对照E0");
    // v7.35 卖出纪律:买入次日起每天只看尾盘(涨停继续拿/封死跌停顺延次日尾盘/其余尾盘卖)
    expect(html).toContain("封死跌停卖不出去顺延次日尾盘");
    expect(html).not.toContain("炸板次日走(T+1)");
  });

  it("labels limit-down deferral exits (v7.35 跌停卖不出去顺延次日尾盘)", () => {
    const html = renderToStaticMarkup(
      withProviders(
        <HprLedgerView
          caliber="测试口径"
          months={[{ month: "2026-11", count: 1, win_rate: 0, avg_ret_pct: -5, total_ret_pct: -5 }]}
          month="2026-11"
          onMonthChange={() => undefined}
          ledgerDays={[
            {
              trade_date: "2026-11-20",
              count: 1,
              win: 0,
              avg_ret_pct: -5,
              trades: [
                {
                  vt_symbol: "000001.SZSE",
                  name: "平安银行",
                  point: "K5",
                  level: "A",
                  group4: "三接四阴",
                  entry_price: 10,
                  auction_pct: 3,
                  sealed: false,
                  streak_h: 1,
                  exit_date: "2026-11-24",
                  exit_price: 9.5,
                  exit_reason: "limit_down_defer",
                  ret_pct: -5,
                  touch: null,
                },
              ],
            },
          ]}
        />,
      ),
    );
    expect(html).toContain("跌停顺延·尾盘卖");
    expect(html).toContain("炸板");
  });

  it("marks overlap trades 持仓中 and excludes them from point summary", () => {
    const html = renderToStaticMarkup(
      withProviders(
        <HprLedgerView
          caliber="测试口径"
          months={[{ month: "2026-07", count: 2, win_rate: 100, avg_ret_pct: 5.0, total_ret_pct: 5.0 }]}
          month="2026-07"
          onMonthChange={() => undefined}
          ledgerDays={[
            {
              trade_date: "2026-07-15",
              count: 2,
              win: 1,
              avg_ret_pct: 5.0,
              trades: [
                {
                  vt_symbol: "600664.SSE",
                  name: "哈药股份",
                  point: "C2",
                  level: "B",
                  group4: "三接四阴",
                  entry_price: 7.67,
                  auction_pct: 8.0,
                  sealed: true,
                  streak_h: 1,
                  exit_date: "2026-07-16",
                  exit_price: 8.05,
                  exit_reason: "break_close",
                  ret_pct: 5.0,
                  touch: "09:45",
                  overlap: false,
                },
                {
                  vt_symbol: "600664.SSE",
                  name: "哈药股份",
                  point: "C2",
                  level: "B",
                  group4: "三接四阴",
                  entry_price: 7.67,
                  auction_pct: 8.0,
                  sealed: true,
                  streak_h: 1,
                  exit_date: "2026-07-16",
                  exit_price: 9.1,
                  exit_reason: "break_close",
                  ret_pct: 18.7,
                  touch: "09:45",
                  overlap: true,  // 同票持仓中,真实买不进
                },
              ],
            },
          ]}
        />,
      ),
    );
    expect(html).toContain("仓位占用");
    expect(html).toContain("opacity-50");
    expect(html).toContain("</span> 1笔 · 胜100% · 均+5.00%");  // 点汇总跳过 overlap 笔
  });
});

describe("ShortTermResearchPage", () => {
  it("registers 高位接力 as a research tab", () => {
    const html = renderToStaticMarkup(
      withProviders(<ShortTermResearchPage />, ["/short-term?research=high-relay"]),
    );
    expect(html).toContain("高位接力");
    expect(html).not.toContain("N型补涨打板"); // 2026-10-02 终版下线
    expect(html).not.toContain("潜龙首板"); // 2026-10-02 全下线
    expect(html).not.toContain("低吸");
  });
});

// ── 池哨兵横幅(11-04 事故产物):alert 时红条报原因,ok 时完全隐藏 ──
describe("PoolAlertBanner", () => {
  it("alert 时渲染红条与原因", () => {
    // setQueryData 需要拿到同一个 client:复用 withProviders 的默认缓存键约定
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["hprPoolAlert"], {
      status: "alert",
      message: "今晚次日池未更新",
      batch_status: "partial",
      reasons: ["sync_stock_daily_bars: 日线覆盖未完成：5 只"],
    });
    const html = renderToStaticMarkup(
      <ThemeProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/short-term?research=high-relay"]}>
            <ShortTermResearchPage />
          </MemoryRouter>
        </QueryClientProvider>
      </ThemeProvider>,
    );
    expect(html).toContain("hpr-pool-alert");
    expect(html).toContain("今晚次日池未更新");
    expect(html).toContain("批状态 partial");
    expect(html).toContain("日线覆盖未完成：5 只");
  });

  it("ok 时不渲染横幅", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["hprPoolAlert"], { status: "ok", next_pool_date: "2026-11-05" });
    const html = renderToStaticMarkup(
      <ThemeProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/short-term?research=high-relay"]}>
            <ShortTermResearchPage />
          </MemoryRouter>
        </QueryClientProvider>
      </ThemeProvider>,
    );
    expect(html).not.toContain("hpr-pool-alert");
  });
});

// ── 答题训练 · 判分四档矩阵(主人定稿) ──
// 符合口诀×结果配合=+10 / 符合×不配合=+3 / 违背×配合=+2 / 违背×不配合=-5

describe("quizScore.judge 四档矩阵", () => {
  const cases: Array<[boolean, number, "buy" | "reject", number, string]> = [
    // [shouldBuy, retPct, choice, 期望分, 期望文案]
    [true, 12.6, "buy", 10, "口诀对,行情也对"],         // 该买买对赚钱
    [true, -4.2, "buy", 3, "口诀对,这次行情不配合"],     // 该买买对但亏
    [true, 12.6, "reject", -10, "没按口诀,这次判断错了"], // 该买不买踏空大涨(v6对称-10)
    [true, -4.2, "reject", 5, "没按口诀,但你判断对了"],  // 该买不买却躲过(v5去侥幸化+5)
    [false, -7.5, "reject", 10, "口诀对,行情也对"],      // 该拒拒对躲过
    [false, 8.8, "reject", 3, "口诀对,这次行情不配合"],  // 该拒拒对但踏空
    [false, 8.8, "buy", 5, "没按口诀,但你判断对了"],     // 不该买但自己分析判断对(v5+5)
    [false, -7.5, "buy", -10, "没按口诀,这次判断错了"],  // 不该买买了亏(v6对称-10)
    [true, 0, "buy", 10, "口诀对,行情也对"],             // 恰平算配合买(好票口径)
    [false, 0, "reject", 3, "口诀对,这次行情不配合"],    // 恰平对拒=不配合
  ];
  it.each(cases)(
    "shouldBuy=%s ret=%s choice=%s → %s分",
    (shouldBuy, retPct, choice, score, text) => {
      const v = judge(shouldBuy, retPct, choice);
      expect(v.score).toBe(score);
      expect(v.text).toBe(text);
    },
  );
});

describe("quizScore.summarize 月度统计", () => {
  it("汇总四档计数与按口诀分组对错", () => {
    const questions = [
      {
        seq: 1, vt_symbol: "000001.SZSE", name: "平安银行", decision_date: "2024-11-01",
        n_board: 2, group4: "二接三阳" as const,
        display: {} as never, bars_before: [], bars_after: [],
        answer: { point: "A1" as const, should_buy: true, ret_pct: 10, buy_price: 10,
                  sealed: true, hold_days: 2, exit_date: "2024-11-05", exit_price: 11,
                  exit_reason: "break_close" },
        explain: { kind: "hit" as const, scheme_no: "A1", scheme_name: "A1 双平贴零·低开等强开",
                   scheme_row: null, matched_line: "" },
      },
      {
        seq: 2, vt_symbol: "000002.SZSE", name: "万科A", decision_date: "2024-11-04",
        n_board: 2, group4: "二接三阳" as const,
        display: {} as never, bars_before: [], bars_after: [],
        answer: { point: "—" as const, should_buy: false, ret_pct: -5, buy_price: 10,
                  sealed: false, hold_days: null, exit_date: "2024-11-04", exit_price: 9.5,
                  exit_reason: "break_day_close" },
        explain: { kind: "miss" as const, reasons: ["顶格"] },
      },
    ];
    const answers = {
      [quizQuestionId(questions[0])]: { choice: "buy" as const, score: 10 },
      [quizQuestionId(questions[1])]: { choice: "reject" as const, score: 10 },
    };
    const s = summarize(questions, answers);
    expect(s.answered).toBe(2);
    expect(s.score).toBe(20);
    expect(s.maxScore).toBe(20);     // 满分参照=已答2题×10
    expect(s.great).toBe(2);
    expect(s.ruleMatched).toBe(2);   // 双维:两题都与口诀一致
    expect(s.marketRight).toBe(2);   // 双维:两题方向都判断正确
    expect(s.byPoint).toEqual([{ point: "A1", n: 1, correct: 1 }]);
  });

  it("simulateMonth 本月收益测算:你的操作 vs 口诀标准操作", () => {
    const questions = [
      {  // 命中题 ret=+10,用户买了
        seq: 1, vt_symbol: "000001.SZSE", name: "平安银行", decision_date: "2024-11-01",
        n_board: 2, group4: "二接三阳" as const,
        display: {} as never, bars_before: [], bars_after: [],
        answer: { point: "A1" as const, should_buy: true, ret_pct: 10, buy_price: 10,
                  sealed: true, hold_days: 2, exit_date: "2024-11-05", exit_price: 11,
                  exit_reason: "break_close" },
        explain: { kind: "hit" as const, scheme_no: "A1", scheme_name: "A1 双平贴零·低开等强开",
                   scheme_row: null, matched_line: "" },
      },
      {  // 未命中题 ret=-5,用户也买了(口诀不会买)
        seq: 2, vt_symbol: "000002.SZSE", name: "万科A", decision_date: "2024-11-04",
        n_board: 2, group4: "二接三阳" as const,
        display: {} as never, bars_before: [], bars_after: [],
        answer: { point: "—" as const, should_buy: false, ret_pct: -5, buy_price: 10,
                  sealed: false, hold_days: 1, exit_date: "2024-11-05", exit_price: 9.5,
                  exit_reason: "break_day_close" },
        explain: { kind: "miss" as const, reasons: ["顶格"] },
      },
      {  // 未命中题 ret=+8,用户拒了(踏空;口诀也不买)
        seq: 3, vt_symbol: "000003.SZSE", name: "测试C", decision_date: "2024-11-05",
        n_board: 2, group4: "二接三阳" as const,
        display: {} as never, bars_before: [], bars_after: [],
        answer: { point: "—" as const, should_buy: false, ret_pct: 8, buy_price: 10,
                  sealed: true, hold_days: 3, exit_date: "2024-11-08", exit_price: 10.8,
                  exit_reason: "break_close" },
        explain: { kind: "miss" as const, reasons: ["x"] },
      },
    ];
    const answers = {
      [quizQuestionId(questions[0])]: { choice: "buy" as const, score: 10 },
      [quizQuestionId(questions[1])]: { choice: "buy" as const, score: -10 },
      [quizQuestionId(questions[2])]: { choice: "reject" as const, score: 3 },
    };
    const pnl = simulateMonth(questions, answers);
    expect(pnl.mine).toEqual({ trades: 2, win: 50, ret: 5 });   // 10 + (-5)
    expect(pnl.rule).toEqual({ trades: 1, win: 100, ret: 10 }); // 口诀只买命中题
  });
});

// ── 答题训练 · QuizRunner(SSR 静态断言;图表在 useEffect 不执行) ──

const QUIZ_HIT_Q: HprQuizQuestion = {
  seq: 1, vt_symbol: "000797.SZSE", name: "粤桂股份", decision_date: "2024-11-13",
  dyn_state: "strong",
  n_board: 2, group4: "二接三阴",
  display: {
    board_label: "打3板", b1_open: 8.4, b2_open: 10.0, b3_open: null,
    b2_turn: 28.8, b3_turn: null, pre20_pct: 20.0, pre10_pct: null,
    foundation_chg: 2.6, foundation_pose: "站线上" as const, foundation_ma20: 8.6, anchor_pos: 2.1, auction_pct: 4.16,
    prev_close: 15.0, limit_price: 16.5, decision_open: 15.62, day_high_pct: 9.98,
    chain: "实体→一字",
  },
  bars_before: [
    { d: "2024-11-08", o: 13.2, h: 13.5, l: 12.9, c: 13.0, v: 800 },  // 地基日 阴(c<o)
    { d: "2024-11-11", o: 13.0, h: 14.3, l: 12.9, c: 14.3, v: 1500 },  // 一板
    { d: "2024-11-12", o: 14, h: 15, l: 13.5, c: 15, v: 1000 },        // 二板
  ],
  bars_after: [{ d: "2024-11-13", o: 15.62, h: 16.5, l: 15.3, c: 16.5, v: 3000 }],
  answer: {
    point: "B1", should_buy: true, ret_pct: 93.07, buy_price: 16.5,
    sealed: true, hold_days: 6, exit_date: "2024-11-21", exit_price: 31.9,
    exit_reason: "break_close",
  },
  explain: {
    kind: "hit", scheme_no: "B1", scheme_name: "B1 强开系·转温",
    scheme_row: {
      no: "B1", sub: "转温", name: "B1 强开系·转温",
      yang: "阴·打3板", b1: "≥7", b2: "≥7·换手≥5", b3: "—",
      today: "温开3~5", ground: "—", stat: "9笔·胜100%·均+23.2",
    },
    matched_line: "一板开+8.4 × 二板开+10.0(换手28.8) → 今开+4.2 落在窗3~5",
  },
};

const QUIZ_MISS_Q: HprQuizQuestion = {
  seq: 2, vt_symbol: "600398.SH", name: "齐心集团", decision_date: "2024-11-29",
  dyn_state: "strong",
  n_board: 3, group4: "三接四阳",
  display: {
    board_label: "打4板", b1_open: 1.3, b2_open: -3.1, b3_open: 10.0,
    b2_turn: 10.1, b3_turn: 1.1, pre20_pct: 4.4, pre10_pct: null,
    foundation_chg: 3.7, foundation_pose: "骑线" as const, foundation_ma20: 6.2, anchor_pos: null, auction_pct: 9.98,
    prev_close: 20.0, limit_price: 22.0, decision_open: 22.0, day_high_pct: 10.0,
    chain: "实体→一字→一字",
  },
  bars_before: [
    { d: "2024-11-25", o: 16.0, h: 16.8, l: 15.9, c: 16.6, v: 900 },   // 地基日 阳(c>o)
    { d: "2024-11-26", o: 16.6, h: 18.3, l: 16.5, c: 18.3, v: 1400 },  // 一板
    { d: "2024-11-27", o: 18.0, h: 20.0, l: 17.8, c: 20.0, v: 1800 },  // 二板
    { d: "2024-11-28", o: 18, h: 20, l: 17.5, c: 20, v: 2000 },        // 三板
  ],
  bars_after: [{ d: "2024-11-29", o: 22.0, h: 22.0, l: 21.5, c: 21.13, v: 5000 }],
  answer: {
    point: "—", should_buy: false, ret_pct: -5.64, buy_price: 22.0,
    sealed: false, hold_days: null, exit_date: "2024-11-29", exit_price: 20.76,
    exit_reason: "break_day_close",
  },
  explain: { kind: "miss", reasons: ["今开+10.0顶格:排队也买不到,口诀一律不打(硬规则)"],
             fail_fields: ["今开"], scheme_row: null, row_fails: ["today"] },
};

// v7.2 弱市组题 fixture:2021-xx 弱市时代 K5 命中(该买=K系),讲解=弱市速查表行
const QUIZ_WEAK_HIT_Q: HprQuizQuestion = {
  seq: 3, vt_symbol: "301011.SZSE", name: "华骐环保", decision_date: "2021-11-08",
  dyn_state: "weak",
  n_board: 3, group4: "三接四阴",
  display: {
    board_label: "打4板", b1_open: 1.0, b2_open: 2.0, b3_open: 8.0,
    b2_turn: 4.0, b3_turn: null, pre20_pct: 6.0, pre10_pct: null,
    b1_turn: 6.2, prev_wave60: 0, dist_h60: -3.5,
    foundation_chg: -1.8, foundation_pose: null, foundation_ma20: null, anchor_pos: null, auction_pct: 7.2,
    prev_close: 12.0, limit_price: 13.2, decision_open: 12.86, day_high_pct: 10.0,
    chain: "实体→实体→实体",
  },
  bars_before: [
    { d: "2021-11-03", o: 10.5, h: 10.6, l: 10.0, c: 10.2, v: 700 },   // 地基日 阴
    { d: "2021-11-04", o: 10.2, h: 11.2, l: 10.1, c: 11.2, v: 1300 },  // 一板
    { d: "2021-11-05", o: 11.2, h: 12.3, l: 11.1, c: 12.3, v: 1100 },  // 二板
    { d: "2021-11-08", o: 12.0, h: 13.2, l: 11.8, c: 13.2, v: 1600 },  // 三板
  ],
  bars_after: [{ d: "2021-11-09", o: 13.5, h: 14.5, l: 13.2, c: 14.5, v: 2600 }],
  answer: {
    point: "K5", should_buy: true, ret_pct: 18.6, buy_price: 13.2,
    sealed: true, hold_days: 4, exit_date: "2021-11-15", exit_price: 15.66,
    exit_reason: "break_close",
  },
  explain: {
    kind: "hit", scheme_no: "K5", scheme_name: "K5 二板贴零强开",
    scheme_row: {
      no: "K5", name: "K5 二板贴零强开",
      yang: "阴·打4板", b1: "不看", b2: "平开0~3", b3: "不看",
      today: "强开6~9.5", ground: "前波=0(60日没炒过)", stat: "25笔·胜84%·均+7.8",
    },
    matched_line: "阴地基 × 二板开+2.0 贴零 × 今开+7.2 强开 × 前波=0",
  },
};

function renderRunner(props?: {
  showName?: boolean;
  dynGroup?: string | null;
  eraGroup?: string | null;
  variant?: "month" | "mixed";
  answers?: Record<string, { choice: "buy" | "reject"; score: number }>;
  questions?: HprQuizQuestion[];
}) {
  return renderToStaticMarkup(
    withProviders(
      <QuizRunner
        month="2024-11"
        variant={props?.variant ?? "month"}
        questions={props?.questions ?? [QUIZ_HIT_Q, QUIZ_MISS_Q]}
        rulesVersion="hpr-v4.0·q1"
        showName={props?.showName ?? false}
        dynGroup={props?.dynGroup}
        eraGroup={props?.eraGroup}
        answers={props?.answers ?? {}}
        onAnswersChange={() => undefined}
        onBack={() => undefined}
      />,
    ),
  );
}

describe("QuizRunner 答题流", () => {
  it("默认匿名题干(不带题号)+信息面板+买/不买按钮", () => {
    const html = renderRunner();
    // 乱序后题干只显示「x年x月 · 打N板」,不显示题号(防背答案)
    expect(html).toContain("2024年11月 · 打3板");
    expect(html).not.toContain("粤桂股份");
    expect(html).toContain("打3板");
    expect(html).toContain("一板开");
    expect(html).toContain("+8.4");
    expect(html).toContain("换手28.8");
    expect(html).toContain("今开");
    expect(html).toContain("+4.2");
    expect(html).toContain("盘中最高");               // 第二决策信息(主人v5)
    expect(html).toContain("冲到9%+");
    expect(html).toContain("买入");
    expect(html).toContain("不买");
    // 阴阳组判定依据亮出:地基日格 + 徽标写全「·阴地基」(主人点名:阴阳不像正常逻辑)
    expect(html).toContain("打3板");
    expect(html).toContain("地基");
    expect(html).toContain("地基日 11-08");
    expect(html).toContain("阴地基");
    // 板位勾选:默认只勾打3板(本轮1题),打4板 chip 未选中可勾
    expect(html).toContain("第 1/1 题");
    expect(html).toContain("✓ 打3板 0/1");
    expect(html).toContain("打4板 0/1");
    // 打4板的题不在本轮范围
    expect(html).not.toContain("22.0");
  });

  it("打3板无题的月份默认落到打4板(单段只显一个chip)", () => {
    const onlyB4 = renderRunner({ questions: [QUIZ_MISS_Q] });
    expect(onlyB4).toContain("✓ 打4板 0/1");
    expect(onlyB4).not.toContain("打3板 0/1");
  });

  it("实名开关下题干直接显示票名", () => {
    const html = renderRunner({ showName: true });
    expect(html).toContain("粤桂股份");
  });

  it("已答命中题:判定横幅+口诀讲解卡+票名揭示", () => {
    const html = renderRunner({
      answers: { [quizQuestionId(QUIZ_HIT_Q)]: { choice: "buy", score: 10 } },
    });
    expect(html).toContain("口诀对,行情也对");
    expect(html).toContain("+10");
    expect(html).toContain("粤桂股份");          // 答完揭示票名
    expect(html).toContain("B1 强开系·转温");     // 口诀子项全名(q31:与规则页速查表统一)
    expect(html).toContain("落在窗3~5");           // matched_line
    expect(html).toContain("温开3~5");             // 速查表行·今天开列(表格化讲解)
    expect(html).toContain("9笔·胜100%·均+23.2");  // 速查表行·成绩列
    expect(html).not.toContain("主力怎么想");       // 话术字段已删(q31)
    expect(html).not.toContain("典型样例");
    expect(html).toContain("断板日卖");              // 退出原因(v4.3:max(收盘,中间价))
  });

  it("已答未命中题(拒对):避免理由列表+段末入口", () => {
    const html = renderRunner({
      questions: [QUIZ_MISS_Q],
      answers: { [quizQuestionId(QUIZ_MISS_Q)]: { choice: "reject", score: 10 } },
    });
    expect(html).toContain("口诀对,行情也对");
    expect(html).toContain("为什么不买");
    expect(html).toContain("顶格");
    expect(html).toContain("只看不做");
    expect(html).not.toContain("成绩(E3)");        // 顶格题链形不沾边=无最接近口诀,不渲染表格(q34)
    expect(html).toContain("打4板");
    expect(html).toContain("看本段总结");          // 最后一题揭示后的入口
  });

  it("没按口诀买入:扣分横幅(v6对称-10)", () => {
    const html = renderRunner({
      questions: [QUIZ_MISS_Q],
      answers: { [quizQuestionId(QUIZ_MISS_Q)]: { choice: "buy", score: -10 } },
    });
    // miss 票 ret=-5.64,没按口诀买入亏损 → 横幅按当前矩阵现算 -10
    expect(html).toContain("没按口诀,这次判断错了");
    expect(html).toContain("-10");
    expect(html).toContain("标准答案");
  });
});

describe("quizScore.isWrongAnswer 错题判定(重练入选条件)", () => {
  it("违背口诀两档(lucky/bad)算错题,符合口诀两档不算,未答不算", () => {
    // QUIZ_MISS_Q: should_buy=false, ret=-5.64
    expect(isWrongAnswer(QUIZ_MISS_Q, { choice: "buy", score: -5 })).toBe(true);   // bad
    expect(isWrongAnswer(QUIZ_MISS_Q, { choice: "reject", score: 10 })).toBe(false); // great
    // QUIZ_HIT_Q: should_buy=true, ret=+93.07
    expect(isWrongAnswer(QUIZ_HIT_Q, { choice: "reject", score: -5 })).toBe(true);  // bad 踏空
    expect(isWrongAnswer(QUIZ_HIT_Q, { choice: "buy", score: 10 })).toBe(false);   // great
    expect(isWrongAnswer(QUIZ_HIT_Q, undefined)).toBe(false);                      // 未答
  });
});

// ── 动态口诀组联动(v7.2):做题时标注题目所在时代的口诀组当前启用与否(「提取口诀」贯通到做题) ──

describe("QuizRunner 动态口诀组联动(v7.2)", () => {
  it("弱市时代题(2020-22):era chip=弱市组题,当前组=strong 标「当前未启用」", () => {
    const html = renderRunner({ questions: [QUIZ_WEAK_HIT_Q], dynGroup: "strong" });
    expect(html).toContain("2021年11月");
    expect(html).toContain("弱市组题");
    expect(html).toContain("当前未启用");
    // 弱市判定格(v7.1)与 K 系速查表行讲解
    expect(html).toContain("前波60日");
    expect(html).toContain("没炒过");
  });

  it("弱市时代题:当前组=weak 或 both(双开)均标「当前启用中」", () => {
    expect(renderRunner({ questions: [QUIZ_WEAK_HIT_Q], dynGroup: "weak" }))
      .toContain("当前启用中");
    expect(renderRunner({ questions: [QUIZ_WEAK_HIT_Q], dynGroup: "both" }))
      .toContain("当前启用中");
  });

  it("强市时代题(2023起):当前组=strong 标「当前启用中」,无未启用徽章", () => {
    const html = renderRunner({ dynGroup: "strong" });
    expect(html).toContain("强市组题");
    expect(html).toContain("当前启用中");
    expect(html).not.toContain("当前未启用");
  });

  it("不传当前组(koujue 未返回的兜底)不渲染启用徽章", () => {
    const html = renderRunner({});
    expect(html).toContain("强市组题");
    expect(html).not.toContain("当前启用中");
    expect(html).not.toContain("当前未启用");
  });

  // v7.3 逐月动态组:双开月题(暖机期)显示「暖机期·历史数据不足」chip,当前组无论如何都算启用
  it("双开月题(2020 暖机期):chip=暖机期·历史数据不足,当前组=strong 也标启用中", () => {
    const bothQ: HprQuizQuestion = { ...QUIZ_WEAK_HIT_Q, decision_date: "2020-03-10", dyn_state: "both" };
    const html = renderRunner({ questions: [bothQ], dynGroup: "strong" });
    expect(html).toContain("暖机期·历史数据不足");
    expect(html).toContain("当前启用中");
    expect(html).not.toContain("当前未启用");
  });

  it("旧物化兜底:无 dyn_state 字段按日期粗切(2021 题=弱市组题)", () => {
    const legacyQ = { ...QUIZ_WEAK_HIT_Q } as HprQuizQuestion;
    delete (legacyQ as Partial<HprQuizQuestion>).dyn_state;
    const html = renderRunner({ questions: [legacyQ] });
    expect(html).toContain("弱市组题");
    expect(html).not.toContain("暖机期·历史数据不足");
  });
});

// ── 手机适配(2026-10-01):手机类与桌面恢复位并存;fbb 侧逐字同款断言=双份同步防呆 ──

describe("QuizRunner 手机适配", () => {
  it("作答态:买/不买手机撑满一行(text-base 大字),桌面恢复 w-40 定宽", () => {
    const html = renderRunner();
    expect(html).toContain(
      "h-11 flex-1 rounded-md bg-rise text-base font-semibold text-white hover:bg-rise/90 md:w-40 md:flex-none md:text-sm",
    );
    expect(html).toContain(
      "h-11 flex-1 rounded-md border text-base font-semibold text-muted-foreground hover:bg-muted/40 md:w-40 md:flex-none md:text-sm",
    );
    // 信息面板:手机 2 列收紧列距,sm+ 恢复桌面列距(v6.8 加锚位/地基距格后 5 列·lg 10 列)
    expect(html).toContain("gap-x-3 gap-y-1.5 border-t px-4 py-3 text-xs sm:grid-cols-5 sm:gap-x-6");
    // 今开徽章(数字/阴阳字)不被适配破坏(v6.8 信息格重排后为 text-xs font-bold)
    expect(html).toContain("text-xs font-bold text-fall");
  });

  it("揭示态:下一题手机撑满,桌面恢复右对齐小钮", () => {
    const html = renderRunner({
      answers: { [quizQuestionId(QUIZ_HIT_Q)]: { choice: "buy", score: 10 } },
    });
    expect(html).toContain(
      "h-11 w-full rounded-md bg-primary text-base font-semibold text-primary-foreground hover:bg-primary/90 md:h-9 md:w-auto md:px-6 md:text-sm",
    );
    expect(html).toContain("flex md:justify-end");
  });

  it("深链 ?view=quiz 直达答题训练页签(刷新/书签不丢页签)", () => {
    const html = renderToStaticMarkup(
      withProviders(<ShortTermResearchPage />, ["/short-term?research=high-relay&view=quiz"]),
    );
    expect(html).toContain('id="hpr-view-quiz" type="button" role="tab" aria-selected="true"');
  });
});

describe("QuizKlineChart.visibleBarsForWidth 显示窗按容器宽分档", () => {
  it("375px 手机绘图区→32根,桌面→48根封顶,极窄下限24", () => {
    expect(visibleBarsForWidth(261)).toBe(32);   // 375px 机扣价格轴后的绘图区
    expect(visibleBarsForWidth(400)).toBe(48);   // 400/8=50 → 封顶 48
    expect(visibleBarsForWidth(936)).toBe(48);   // 桌面
    expect(visibleBarsForWidth(100)).toBe(24);   // 下限兜底
  });
});

describe("quizProgress 首答不改/重练覆盖", () => {
  it("saveAnswer 已答不改,overwriteAnswer 允许覆盖", () => {
    const ver = `test-${Date.now()}`;
    const qid = "2024-11-13|000797.SZSE";
    let all = saveAnswer(ver, qid, { choice: "buy", score: 10 });
    expect(all[qid].score).toBe(10);
    all = saveAnswer(ver, qid, { choice: "reject", score: -5 }); // 已答不改
    expect(all[qid].choice).toBe("buy");
    all = overwriteAnswer(ver, qid, { choice: "reject", score: -5 }); // 重练覆盖
    expect(all[qid].choice).toBe("reject");
    expect(all[qid].score).toBe(-5);
  });
});

// ── 综合挑战卷(variant="mixed"):七条口诀好票+陷阱票跨月混编(主人定) ──
describe("QuizRunner 综合挑战卷(mixed)", () => {
  // 跨月题:decision_date=2025-03,与 QUIZ_HIT_Q(2024-11)混编——
  // 题干时间背景必须取各题自己的决策日(综合卷没有单一月份)
  const CROSS_MONTH_Q: HprQuizQuestion = {
    ...QUIZ_MISS_Q,
    vt_symbol: "603569.SSE",
    name: "长久物流",
    decision_date: "2025-03-12",
    n_board: 2,
    display: { ...QUIZ_MISS_Q.display, board_label: "打3板" },
    explain: {
      kind: "miss",
      trap_kind: "yin_yang",
      reasons: ["链形是口诀【A2 一字转强】的形态,但那条只在阳地基成立——这题是阴地基,阴阳反了不能打(跨阴阳铁律)"],
      fail_fields: ["阴阳"],
      scheme_row: {
        no: "A2", name: "A2 一字转强",
        yang: "阳·打3板", b1: "不限", b2: "一字≥9.5·一板<3时换手<5", b3: "—",
        today: "7~8.5", ground: "首板前10日涨<10", stat: "14笔·胜64%·均+11.0",
      },
      row_fails: ["yang"],
    },
  };

  function renderMixed(answers?: Record<string, { choice: "buy" | "reject"; score: number }>) {
    return renderToStaticMarkup(
      withProviders(
        <QuizRunner
          variant="mixed"
          questions={[CROSS_MONTH_Q]}
          rulesVersion="hpr-v4.4·q10"
          showName={false}
          answers={answers ?? {}}
          onAnswersChange={() => undefined}
          onBack={() => undefined}
        />,
      ),
    );
  }

  it("进度行与按钮用「本卷」口径,匿名题干取各题自己的决策年月", () => {
    const html = renderMixed();
    expect(html).toContain("本卷得分");
    expect(html).toContain("重置本卷");
    expect(html).toContain("← 返回");
    // mixed 无 month prop:题干显示 2025年3月 证明取的是该题 decision_date(跨月混编各自正确)
    expect(html).toContain("2025年3月 · 打3板");
  });

  it("已答跨月陷阱题:讲解含阴阳反串说明+对面口诀表格红组列(q34)", () => {
    const html = renderMixed({
      [quizQuestionId(CROSS_MONTH_Q)]: { choice: "reject", score: 10 },
    });
    expect(html).toContain("阴阳反了不能打");
    expect(html).toContain("跨阴阳铁律");
    // 错误口诀也给表格:反串题=对面口诀(A2 一字转强)速查表行
    expect(html).toContain("成绩(E3)");
    expect(html).toContain("14笔·胜64%·均+11.0");
    expect(html).toContain("阳·打3板");
    // 组列标红(阴阳反了=组不符):红样式与题面判分红格同款
    expect(html).toContain("bg-fall/10");
  });

  // v7.7 双开月跨组答案说明(主人做弱市卷撞 2020-02 B2 答案困惑
  // 「为什么弱市题目答案是强势口诀」——双开月两组都启用,解析点明)
  it("双开月 hit 题:揭示解析注明「两组都启用,该口诀本月同样出手」", () => {
    const BOTH_HIT_Q: HprQuizQuestion = {
      ...QUIZ_HIT_Q,
      decision_date: "2020-02-25",
      dyn_state: "both",
    };
    const html = renderToStaticMarkup(
      withProviders(
        <QuizRunner
          variant="mixed"
          questions={[BOTH_HIT_Q]}
          rulesVersion="hpr-v4.4·q10"
          showName={false}
          answers={{ [quizQuestionId(BOTH_HIT_Q)]: { choice: "buy", score: 10 } }}
          onAnswersChange={() => undefined}
          onBack={() => undefined}
        />,
      ),
    );
    expect(html).toContain("暖机期：历史数据不够");
    expect(html).toContain("当时按纪律出手");
    expect(html).toContain("暖机期·历史数据不足");
  });
});

describe("KoujueHealthList 分支健康度", () => {
  it("B1 转温与续强分别显示分支名，不混成一条", () => {
    const HealthList = (HighRelayGuide as any).KoujueHealthList;
    expect(typeof HealthList).toBe("function");
    const health = [
      { no: "B1", sub: "转温", name: "强开系", group: "common", n24: 5,
        win24: 0.8, avg24: 4.4, avg_all: 16.5, status: "amber" },
      { no: "B1", sub: "续强", name: "强开系", group: "strong", n24: 9,
        win24: 0.222, avg24: -8.5, avg_all: 0.1, status: "red" },
    ];

    const html = renderToStaticMarkup(<HealthList health={health} />);

    expect(html).toContain("B1 强开系·转温");
    expect(html).toContain("B1 强开系·续强");
  });
});

const KOUJUE_TRADES: HprKoujueTrade[] = [
  {
    d: "2024-01-05", m: "2024-01", code: "002.SZSE", name: "强中",
    g: "strong", p: "B1", s: "转温", g4: "二接三阴", n: 2,
    ep: 20, ap: 3.2, sealed: false, hold: 1,
    xd: "2024-01-08", xp: 19, xr: "break_day_close", r: -5.0, ov: false,
    st: "strong", tk: true, tp: "B1",
    b1o: -1, b2o: 2, b3o: null, b1t: 5, b2t: 8, b3t: null,
    fc: -2, fp: "贴线", dh: -20, ch: "下影→实体",
  },
  {
    d: "2023-07-10", m: "2023-07", code: "001.SZSE", name: "弱市参考",
    g: "strong", p: "A1", s: "低开等强开", g4: "二接三阳", n: 2,
    ep: 10, ap: 1.5, sealed: true, hold: 2,
    xd: "2023-07-14", xp: 11, xr: "break_close", r: 10.0, ov: true,
    st: "weak", tk: false, tp: null,
    b1o: 2, b2o: 5, b3o: null, b1t: 4, b2t: 6, b3t: null,
    fc: 1.2, fp: "站线上", dh: -12.3, ch: "实体→实体",
  },
  {
    // 共用票:强市月 C2 与通用组 K5 双命中,按纪律走 K5(C2 视角非成交也非未启用)
    d: "2026-07-30", m: "2026-07", code: "002460.SZSE", name: "江钨装备",
    g: "strong", p: "C2", s: "四板换手", g4: "三接四阴", n: 3,
    ep: 15, ap: 7.0, sealed: true, hold: 3,
    xd: "2026-08-03", xp: 20.5, xr: "break_close", r: 36.7, ov: false,
    st: "strong", tk: false, tp: "K5",
    b1o: 2, b2o: 1, b3o: 10.0, b1t: 3, b2t: 2, b3t: 4,
    fc: 0.5, fp: "骑线", dh: -9, ch: "实体→下影→一字",
  },
];

describe("HprKoujueTradesPanel 口诀历史票", () => {
  it("三态分类:成交/共用/未启用,共用=有资格但同票走了别条口诀", () => {
    const modes = KOUJUE_TRADES.map((t) => koujueTradeMode(t, ["K5", "B1·转温"]));
    expect(modes).toEqual(["taken", "off", "shared"]);
    // 常开口诀任何月都有资格:K5 弱市月被弱市组优先也是共用而非未启用
    const k5LetGo = {
      ...KOUJUE_TRADES[0],
      p: "K5" as const, g: "weak" as const, tk: false, tp: "K2" as const,
      st: "weak" as const,
    };
    expect(koujueTradeMode(k5LetGo, ["K5"])).toBe("shared");
    expect(
      koujueTradeMode({ ...KOUJUE_TRADES[1], tk: false, tp: null }, []),
    ).toBe("off");
  });

  it("S1/S3 奇兵原口诀让位不归入月组未启用", () => {
    expect(koujueTradeMode({ ...KOUJUE_TRADES[1], p: "S1", tk: false, tp: "B1" }, []))
      .toBe("shared");
    expect(koujueTradeMode({ ...KOUJUE_TRADES[1], p: "S1", tk: false, tp: null }, []))
      .toBe("off");
    expect(koujueTradeMode({ ...KOUJUE_TRADES[1], p: "S3", tk: false, tp: "B1" }, []))
      .toBe("shared");
  });

  it("筛选与统计:三态筛选,持仓重叠按成交口径计入均值", () => {
    expect(
      filterKoujueTrades(KOUJUE_TRADES, {
        year: "all", scope: "taken", keyword: "", alwaysOn: ["K5", "B1·转温"],
      }),
    ).toHaveLength(1);
    expect(
      filterKoujueTrades(KOUJUE_TRADES, {
        year: "all", scope: "shared", keyword: "", alwaysOn: ["K5", "B1·转温"],
      }),
    ).toHaveLength(1);
    expect(
      filterKoujueTrades(KOUJUE_TRADES, {
        year: "2023", scope: "all", keyword: "弱市", alwaysOn: [],
      }),
    ).toHaveLength(1);

    const summary = summarizeKoujueTrades(KOUJUE_TRADES);
    expect(summary.n).toBe(3);
    expect(summary.avg).toBeCloseTo(13.9);
    expect(summary.win).toBeCloseTo(2 / 3);
  });

  it("渲染年份、状态徽章、条件明细与股票链接", () => {
    const html = renderToStaticMarkup(
      withProviders(
        <HprKoujueTradesPanel
          point="C2"
          sub="四板换手"
          label="C2 四板换手"
          data={{
            status: "ok",
            rules_version: "hpr-v7.25",
            trades: [
              ...KOUJUE_TRADES,
              { ...KOUJUE_TRADES[1], p: "S3", s: "三高低换手", g4: "3", n: 4, name: "三高位样本" },
            ],
          }}
          isLoading={false}
          isError={false}
          onRetry={() => undefined}
          onClose={() => undefined}
          alwaysOn={["K5", "B1·转温"]}
        />,
      ),
    );
    expect(html).toContain("C2 四板换手");
    expect(html).toContain("回测事件重放动态计算");
    expect(html).toContain("2024 年 · 1笔");
    expect(html).toContain("成交");
    expect(html).toContain("共用·走K5");
    expect(html).toContain("未启用");
    expect(html).toContain("持仓重叠");
    expect(html).toContain("共用 1 笔");
    expect(html).toContain("收益归执行口诀");
    expect(html).toContain("强中");
    expect(html).toContain("江钨装备");
    expect(html).toContain("下影→实体");
    expect(html).toContain("/stocks/002.SZSE");
    expect(html).toContain("炸板次日卖");
    expect(html).toContain("通用组·奇兵");
  });
});

// ── 当前口径卷(v7.33):综合挑战卷按当前动态口径抽题,卷内徽章标注本卷口径 ──

describe("QuizRunner 当前口径卷徽章(v7.33)", () => {
  it("mixed 卷 eraGroup=strong/weak:头部渲染「当前口径卷」徽章(配色随组)", () => {
    expect(renderRunner({ variant: "mixed", eraGroup: "strong" }))
      .toContain("当前口径卷 · 强市组");
    expect(renderRunner({ variant: "mixed", eraGroup: "weak" }))
      .toContain("当前口径卷 · 弱市组");
  });

  it("month 卷与未选当前口径的 mixed 卷不渲染徽章", () => {
    expect(renderRunner({ eraGroup: "strong" })).not.toContain("当前口径卷");
    expect(renderRunner({ variant: "mixed" })).not.toContain("当前口径卷");
    // both=后端兜底标注(理论不可达),不按口径渲染徽章
    expect(renderRunner({ variant: "mixed", eraGroup: "both" }))
      .not.toContain("当前口径卷 · ");
  });
});

describe("fetchHprQuizMixed era=current 参数(v7.33)", () => {
  it("era=current 透传到查询串,普通时代参数不受影响", async () => {
    const getSpy = vi.spyOn(apiClient, "get").mockResolvedValue({ status: "ok" });
    try {
      await fetchHprQuizMixed({ era: "current" });
      expect(getSpy).toHaveBeenCalledWith("/high-relay/quiz/mixed?era=current");
      await fetchHprQuizMixed({ era: "weak" });
      expect(getSpy).toHaveBeenCalledWith("/high-relay/quiz/mixed?era=weak");
      await fetchHprQuizMixed();
      expect(getSpy).toHaveBeenCalledWith("/high-relay/quiz/mixed");
    } finally {
      getSpy.mockRestore();
    }
  });
});

// ── 情绪下钻(主人 2026-12-07):交割单日头 / 口诀历史票买入日 → 当日二接三、三接四及以上票的竞价 ──

const SENTIMENT_DATE = "2024-03-05";
const SENTIMENT_PAYLOAD: HprSentimentPayload = {
  status: "ok",
  trade_date: SENTIMENT_DATE,
  prev_date: "2024-03-04",
  caliber: "日线口径",
  summary: {
    n: 3, n2: 1, n3: 1, n4p: 1, suspended: 1,
    avg_auction_pct: 1.67, median_auction_pct: 5.0, avg_close_pct: 3.34,
    open_buckets: { cap: 0, high: 1, flat: 0, low: 1, deep: 0 },
    sealed: 1, broken: 0, failed: 1, max_board: 5, prev_top_board: 4, mkt_lim_prev: 61,
    e3_n: 1, e3_avg_pct: 21.0, e3_win: 1, e3_unfinished: 0,
  },
  entries: [
    {
      vt_symbol: "603273.SSE", name: "天元智能", n_board: 4,
      prev_close: 20.0, limit_price: 22.0, open_price: 21.0, auction_pct: 5.0,
      open_bucket: "high", cap_open: false, high_pct: 10.0, low_pct: 2.0,
      close_pct: 10.0, touched: true, sealed: true, one_word: false,
      streak_today: 5, turnover_rate: 61.56, suspended: false,
      e3_ret_pct: 21.0, e3_exit_date: "2024-03-07", e3_exit_reason: "break_close", e3_unfinished: false,
    },
    {
      vt_symbol: "603660.SSE", name: "宏柏新材", n_board: 2,
      prev_close: 10.0, limit_price: 11.0, open_price: 9.4, auction_pct: -6.0,
      open_bucket: "low", cap_open: false, high_pct: -4.0, low_pct: -8.0,
      close_pct: -3.0, touched: false, sealed: false, one_word: false,
      streak_today: 0, turnover_rate: 3.2, suspended: false,
      e3_ret_pct: null, e3_exit_date: null, e3_exit_reason: null, e3_unfinished: false,
    },
    {
      vt_symbol: "002875.SSE", name: "停牌票", n_board: 3,
      prev_close: 10.0, limit_price: null, open_price: null, auction_pct: null,
      open_bucket: null, cap_open: null, high_pct: null, low_pct: null,
      close_pct: null, touched: null, sealed: null, one_word: null,
      streak_today: 0, turnover_rate: null, suspended: true,
      e3_ret_pct: null, e3_exit_date: null, e3_exit_reason: null, e3_unfinished: false,
    },
  ],
};

function renderSentiment(
  payload: HprSentimentPayload,
  highlight: Record<string, string> = {},
  month: HprSentimentMonthPayload | null = null,
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(["hprSentiment", SENTIMENT_DATE], payload);
  if (month) client.setQueryData(["hprSentimentMonth", SENTIMENT_DATE.slice(0, 7)], month);
  return renderToStaticMarkup(
    <ThemeProvider>
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <HprSentimentModal
            date={SENTIMENT_DATE}
            highlight={highlight}
            onClose={() => undefined}
            onDateChange={() => undefined}
          />
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>,
  );
}

describe("HprSentimentModal 当日情绪", () => {
  it("日头数字:梯队家数/竞价均值中位/封板晋级率/炸板断板/竞价分布/昨日涨停", () => {
    const html = renderSentiment(SENTIMENT_PAYLOAD);
    expect(html).toContain("2024-03-05");
    expect(html).toContain("周二");
    expect(html).toContain("03-04 收盘");
    expect(html).toContain("2 板及以上 3 只");
    expect(html).toContain("二接三 1");
    expect(html).toContain("三接四 1");
    expect(html).toContain("4板+ 1");
    expect(html).toContain("停牌/无日线 1");
    expect(html).toContain("+1.67%");
    expect(html).toContain("中位");
    expect(html).toContain("+5.00%");
    expect(html).toContain("晋级率");
    expect(html).toContain("50%");
    // 最高板:今日封到第几板 + 扛旗的票,对照昨日最高板看升降
    expect(html).toContain("最高板");
    expect(html).toContain(">今 5板</span>(天元智能)");
    expect(html).toContain("· 昨 4板");
    expect(html).toContain('>升</span>');
    expect(html).toContain("61");
    // 均收益(E3)=当日可买且已完结票的均值,只计 1 只
    expect(html).toContain("均收益(E3)");
    expect(html).toContain("+21.00%");
    expect(html).toContain("(1只)");
    expect(html).not.toContain("持有中");
    expect(html).toContain("竞价分布:");
    expect(html).toContain('>高开 <span class="font-mono tabular-nums text-foreground">1</span>');
    expect(html).toContain("与交割单竞价列同口径");
    expect(html).toContain("梯队全天平均收盘");
  });

  it("逐票行:板位/竞价/开盘档/全天结果,停牌行如实标注,打标票高亮", () => {
    const html = renderSentiment(SENTIMENT_PAYLOAD, { "603273.SSE": "本日买入" });
    expect(html).toContain("天元智能");
    expect(html).toContain("封板 → 5板");
    expect(html).toContain("+10.00%");
    expect(html).toContain("高开");
    expect(html).toContain("低开");
    expect(html).toContain("炸板");
    expect(html).toContain("断板");
    expect(html).toContain("停牌/无日线");
    expect(html).toContain("-6.00%");
    expect(html).toContain("本日买入");
    expect(html).toContain("/stocks/603273.SSE");
    expect(html).not.toContain("本票");
    // 「一字」只标全天一字(开=高=低=收=涨停价),顶格开后开板的不算
    expect(html).not.toContain(">一字</span>");
    // 按同连板高度分组:组头带板位名与组内汇总,逐票行不再重复「昨日」列
    expect(html).toContain(">二接三</span>");
    expect(html).toContain("昨 2 板");
    expect(html).toContain("三接四");
    expect(html).toContain("4接5");
    expect(html).toContain("1 只");
    expect(html).toContain('封板 <span class="font-mono tabular-nums text-rise">0</span> 只 (晋级率 0%)');
    // 收益(E3)列:已完结票给收益+退出日+原因;未到9%=打不进
    expect(html).toContain("收益(E3)");
    expect(html).toContain("03-07 断板日卖");
    expect(html).toContain(">未到9%</div>");
    // 组头均收益:4接5 组 1 只 +21.00%
    expect(html).toContain('· 断板 0 · 均收益 <span class="font-mono tabular-nums text-rise">+21.00%</span>');
    // 组头写明封到第几板;扛最高板的票(天元智能 4→5)行内打「最高板」
    expect(html).toContain("只 → 5板 (晋级率 100%)");
    expect(html).toContain(">最高板</span>");
    const oneWord = renderSentiment({
      ...SENTIMENT_PAYLOAD,
      entries: [
        // 全天一字买不进:后端不给收益(与未到9%同样不算)
        { ...SENTIMENT_PAYLOAD.entries![0], one_word: true,
          e3_ret_pct: null, e3_exit_date: null, e3_exit_reason: null },
        ...SENTIMENT_PAYLOAD.entries!.slice(1),
      ],
    });
    expect(oneWord).toContain(">一字</span>");
    // 全天一字买不进:收益列标「一字」,不再是收益
    expect(oneWord).toContain(">一字</div>");
    expect(oneWord).not.toContain("03-07 断板日卖");
  });

  it("date=null 不渲染;unavailable 如实提示原因;空梯队单独文案", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const closed = renderToStaticMarkup(
      <ThemeProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter>
            <HprSentimentModal date={null} onClose={() => undefined} onDateChange={() => undefined} />
          </MemoryRouter>
        </QueryClientProvider>
      </ThemeProvider>,
    );
    expect(closed).toBe("");

    const unavailable = renderSentiment({
      status: "unavailable", trade_date: SENTIMENT_DATE,
      reason: "该日不是交易日,或当日日线尚未入库",
    });
    expect(unavailable).toContain("该日不是交易日,或当日日线尚未入库");

    const empty = renderSentiment({
      ...SENTIMENT_PAYLOAD,
      summary: {
        ...SENTIMENT_PAYLOAD.summary!, n: 0, n2: 0, n3: 0, n4p: 0, suspended: 0,
        avg_auction_pct: null, median_auction_pct: null, avg_close_pct: null,
        open_buckets: { cap: 0, high: 0, flat: 0, low: 0, deep: 0 },
        sealed: 0, broken: 0, failed: 0, max_board: 0, mkt_lim_prev: 0,
      },
      entries: [],
    });
    expect(empty).toContain("当日没有 2 板及以上的票");
  });

  it("纯函数:星期/结果文案/晋级率/开盘档", () => {
    expect(weekdayLabel("2024-03-05")).toBe("周二");
    expect(weekdayLabel("bad")).toBe("");
    expect(outcomeLabel(SENTIMENT_PAYLOAD.entries![0]).text).toBe("封板 → 5板");
    expect(outcomeLabel(SENTIMENT_PAYLOAD.entries![1])).toEqual({
      text: "断板", className: "text-muted-foreground",
    });
    expect(outcomeLabel({ ...SENTIMENT_PAYLOAD.entries![1], touched: true }).text).toBe("炸板");
    expect(outcomeLabel(SENTIMENT_PAYLOAD.entries![2]).text).toBe("停牌/无日线");
    expect(promotionRate(SENTIMENT_PAYLOAD.summary!)).toBe(50);
    expect(promotionRate({ ...SENTIMENT_PAYLOAD.summary!, n: 1, suspended: 1 })).toBeNull();
    expect(bucketLabel("cap")).toBe("顶格");
    expect(bucketLabel(null)).toBe("—");
  });

  it("groupLadder:高板位在前,组头只统计有当日日线的票", () => {
    const groups = groupLadder(SENTIMENT_PAYLOAD.entries!);
    expect(groups.map((g) => [g.n_board, g.label, g.entries.length, g.live])).toEqual([
      [4, "4接5", 1, 1], [3, "三接四", 1, 0], [2, "二接三", 1, 1],
    ]);
    expect(groups[0]).toMatchObject({ avgAuction: 5.0, cap: 0, sealed: 1, broken: 0, failed: 0, promotionRate: 100, e3N: 1, e3Avg: 21.0 });
    expect(groups[2]).toMatchObject({ e3N: 0, e3Avg: null });
    expect(groups[1]).toMatchObject({ avgAuction: null, promotionRate: null });   // 全组停牌
    expect(groups[2]).toMatchObject({ avgAuction: -6.0, sealed: 0, failed: 1, promotionRate: 0 });
    expect(boardGroupLabel(2)).toBe("二接三");
    expect(boardGroupLabel(3)).toBe("三接四");
    expect(boardGroupLabel(5)).toBe("5接6");
    expect(boardGroupLabel(9)).toBe("9接10");
    expect(groupLadder([])).toEqual([]);
  });

  it("boardHeight/heightTrend:最高板封到哪、谁扛旗、高度升降", () => {
    const up = boardHeight(SENTIMENT_PAYLOAD.entries!);   // 昨日最高 4 板 → 今 5 板
    expect(up).toEqual({ today: 5, prev: 4, holders: ["天元智能"] });
    expect(heightTrend(up)).toEqual({ text: "升", className: "text-rise" });
    // 昨日最高板断板、只有低位票封住 → 高度下降
    const down = boardHeight([
      SENTIMENT_PAYLOAD.entries![0],
      { ...SENTIMENT_PAYLOAD.entries![1], n_board: 7 },
    ]);
    expect(down).toEqual({ today: 5, prev: 7, holders: ["天元智能"] });
    expect(heightTrend(down)).toEqual({ text: "降", className: "text-fall" });
    // 全军覆没 → 断层;多只同高全部列出
    const none = boardHeight([
      SENTIMENT_PAYLOAD.entries![1],
      { ...SENTIMENT_PAYLOAD.entries![1], n_board: 6 },
    ]);
    expect(none).toEqual({ today: 0, prev: 6, holders: [] });
    expect(heightTrend(none)).toEqual({ text: "断层", className: "text-fall" });
    const flat = boardHeight([
      SENTIMENT_PAYLOAD.entries![0],
      { ...SENTIMENT_PAYLOAD.entries![0], n_board: 5, streak_today: 5, name: "并肩者" },
    ]);
    expect(flat.holders).toEqual(["天元智能", "并肩者"]);
    expect(heightTrend(flat).text).toBe("持平");
  });

  it("e3Label:已完结给收益与退出原因,持有中,顶格回避,一字/未到9%=买不进", () => {
    const [sealed, failed, suspended] = SENTIMENT_PAYLOAD.entries!;
    expect(e3Label(sealed)).toEqual({ text: "+21.00%", className: "text-rise", note: "03-07 断板日卖" });
    expect(e3Label({ ...sealed, e3_ret_pct: -9.84, e3_exit_reason: "break_day_close", e3_exit_date: "2024-03-06" }))
      .toEqual({ text: "-9.84%", className: "text-fall", note: "03-06 炸板次日卖" });
    expect(e3Label({ ...sealed, e3_ret_pct: null, e3_exit_date: null, e3_exit_reason: null, e3_unfinished: true }).text)
      .toBe("持有中");
    expect(e3Label(failed).text).toBe("未到9%");
    expect(e3Label({ ...sealed, one_word: true, e3_ret_pct: null }).text).toBe("一字");
    expect(e3Label({
      ...sealed, auction_pct: 10.0, open_bucket: "cap", cap_open: true,
      sealed: false, e3_ret_pct: null, e3_exit_date: null, e3_exit_reason: null,
    })).toEqual({ text: "顶格回避", className: "text-muted-foreground", note: "今开≥9.5%,高位接力硬规则不买" });
    expect(e3Label(suspended).text).toBe("未到9%");
  });

  it("fetchHprSentiment 透传日期", async () => {
    const getSpy = vi.spyOn(apiClient, "get").mockResolvedValue({ status: "ok" });
    try {
      await fetchHprSentiment(SENTIMENT_DATE);
      expect(getSpy).toHaveBeenCalledWith("/high-relay/sentiment?date=2024-03-05");
      await fetchHprSentimentMonth("2024-03");
      expect(getSpy).toHaveBeenCalledWith("/high-relay/sentiment/month?month=2024-03");
    } finally {
      getSpy.mockRestore();
    }
  });
});

describe("情绪入口", () => {
  it("交割单日头带「情绪」按钮", () => {
    const html = renderToStaticMarkup(
      withProviders(
        <HprLedgerView
          months={[{ month: "2026-09", count: 1, win_rate: 100, avg_ret_pct: 12.6, total_ret_pct: 12.6 }]}
          month="2026-09"
          onMonthChange={() => undefined}
          ledgerDays={[
            {
              trade_date: "2026-09-03", count: 1, win: 1, avg_ret_pct: 12.6,
              trades: [
                {
                  vt_symbol: "002403.SZSE", name: "爱仕达", point: "B1", level: "B",
                  group4: "二接三阴", entry_price: 16.5, auction_pct: 2.1, sealed: true,
                  streak_h: 2, exit_date: "2026-09-05", exit_price: 18.58,
                  exit_reason: "break_close", ret_pct: 12.6, touch: "09:45",
                },
              ],
            },
          ]}
        />,
      ),
    );
    expect(html).toContain('aria-label="查看 2026-09-03 情绪"');
    expect(html).toContain(">情绪</button>");
    // 月份下方挂当月交易日情绪条(未加载时先出骨架,不阻塞交割单)
    expect(html).toContain("当月交易日情绪");
  });

  it("口诀历史票的买入日可点开情绪", () => {
    const html = renderToStaticMarkup(
      withProviders(
        <HprKoujueTradesPanel
          point="B1"
          sub="转温"
          label="B1 强开系"
          data={{ status: "ok", rules_version: "hpr-v7.47", trades: KOUJUE_TRADES }}
          isLoading={false}
          isError={false}
          onRetry={() => undefined}
          onClose={() => undefined}
          alwaysOn={["K5", "B1·转温"]}
        />,
      ),
    );
    expect(html).toContain('aria-label="查看 2024-01-05 情绪"');
    expect(html).toContain("点看情绪");
  });
});

// ── 当月交易日情绪条 + 弹窗逐日翻看(主人 2026-12-07「逐步分析每月每个交易日情绪」) ──

function sentimentDay(trade_date: string, summary: Partial<HprSentimentSummary>): HprSentimentDay {
  return { trade_date, prev_date: "", summary: { ...SENTIMENT_PAYLOAD.summary!, ...summary } };
}

const MONTH_PAYLOAD: HprSentimentMonthPayload = {
  status: "ok",
  month: "2024-03",
  days: [
    sentimentDay("2024-03-01", { n: 5, max_board: 0, prev_top_board: 4, sealed: 0, suspended: 0 }),
    sentimentDay("2024-03-04", { n: 8, max_board: 5, prev_top_board: 4, sealed: 4, suspended: 0 }),
    sentimentDay("2024-03-05", {}),
    sentimentDay("2024-03-06", { n: 6, max_board: 3, prev_top_board: 4, sealed: 1, suspended: 0 }),
  ],
};

describe("HprSentimentMonthStrip 当月交易日情绪条", () => {
  it("monthGrid:周一~周五对齐,周末不占格,工作日无数据留占位", () => {
    const byDate = Object.fromEntries(MONTH_PAYLOAD.days!.map((d) => [d.trade_date, d] as const));
    const weeks = monthGrid("2024-03", byDate);
    expect(weeks).toHaveLength(5);                                   // 2024-03-01 是周五
    expect(weeks[0].map((c) => c.day)).toEqual([0, 0, 0, 0, 1]);
    expect(weeks[0][4].data?.trade_date).toBe("2024-03-01");
    expect(weeks[1][0].data?.trade_date).toBe("2024-03-04");          // 周一 4 日落在第二行首格
    expect(weeks[1][3]).toMatchObject({ day: 7, data: null });        // 工作日无摘要 → 灰日期占位
    expect(weeks[4].map((c) => c.day)).toEqual([25, 26, 27, 28, 29]); // 30/31 是周末,不出格
    const september = monthGrid("2024-09", {});
    expect(september[0].map((c) => c.day)).toEqual([2, 3, 4, 5, 6]);   // 9-01 周日不占位,直接从周一开始
    expect(september[4].map((c) => c.day)).toEqual([30, 0, 0, 0, 0]);  // 月中最后一个工作日后的空位补齐
    expect(monthGrid("2024-13", {})).toEqual([]);
    expect(monthGrid("bad", {})).toEqual([]);
  });

  it("topBoardText/heatClass:最高板升降温与晋级率底色", () => {
    expect(topBoardText({ ...SENTIMENT_PAYLOAD.summary!, max_board: 4, prev_top_board: 5 })).toEqual({
      text: "4板降", className: "text-fall",
    });
    expect(topBoardText({ ...SENTIMENT_PAYLOAD.summary!, max_board: 5, prev_top_board: 4 }).text).toBe("5板升");
    expect(topBoardText({ ...SENTIMENT_PAYLOAD.summary!, max_board: 4, prev_top_board: 4 }).text).toBe("4板平");
    expect(topBoardText({ ...SENTIMENT_PAYLOAD.summary!, max_board: 0, prev_top_board: 5 })).toEqual({
      text: "断层", className: "text-fall",
    });
    expect(heatClass(50)).toBe("bg-rise/15");
    expect(heatClass(49)).toBe("");
    expect(heatClass(25)).toBe("");
    expect(heatClass(24)).toBe("bg-fall/10");
    expect(heatClass(null)).toBe("");
  });

  it("渲染:每格日期/最高板升降/晋级率,成交日描边带日篮收益,当前日高亮", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["hprSentimentMonth", "2024-03"], MONTH_PAYLOAD);
    const html = renderToStaticMarkup(
      <ThemeProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter>
            <HprSentimentMonthStrip
              month="2024-03"
              tradesByDate={{
                "2024-03-04": { ret: -2.5, count: 1 },
                "2024-03-05": { ret: 13.07, count: 2 },
              }}
              activeDate="2024-03-05"
              onPick={() => undefined}
            />
          </MemoryRouter>
        </QueryClientProvider>
      </ThemeProvider>,
    );
    expect(html).toContain("当月交易日情绪");
    expect(html).toContain("4 个交易日");
    expect(html).toContain("断层");
    expect(html).toContain(">5板升</span>");
    expect(html).toContain(">3板降</span>");
    expect(html).toContain(">50%</span>");
    expect(html).toContain(">17%</span>");
    expect(html).toContain(">+13.07%</span>");
    expect(html).toContain(">-2.50%</span>");
    expect(html).toContain(">均+21.00%</span>");     // 每格带当日梯队均收益(E3)
    expect(html).toContain("均收益 = 今开&lt;9.5%且严格突破+9%的票按首个可报价买入");
    expect(html).toContain('aria-label="情绪条 2024-03-05"');
    expect(html).toContain('aria-pressed="true"');
    expect(html).toContain("ring-1 ring-inset ring-primary");   // 成交日描边
    expect(html).toContain("ring-2 ring-inset ring-primary");   // 当前打开的日期加粗
    expect(html).toContain(">5日");                              // 无数据的工作日只留灰日期
  });

  it("只有仓位占用行的成交日:描边并标「仓位占用」,没有日篮收益", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["hprSentimentMonth", "2024-03"], MONTH_PAYLOAD);
    const html = renderToStaticMarkup(
      <ThemeProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter>
            <HprSentimentMonthStrip
              month="2024-03"
              tradesByDate={{ "2024-03-04": { ret: null, count: 0 } }}
              onPick={() => undefined}
            />
          </MemoryRouter>
        </QueryClientProvider>
      </ThemeProvider>,
    );
    expect(html).toContain(">仓位占用</span>");
    expect(html).not.toContain("+13.07%");
  });

  it("basketReturn:日篮=仓位加权 E3,仓位占用行不进收益", () => {
    const trade = (overrides: Partial<HprLedgerTrade>): HprLedgerTrade => ({
      vt_symbol: "002403.SZSE", name: "爱仕达", point: "B1", level: "B", group4: "二接三阴",
      entry_price: 16.5, auction_pct: 2.1, sealed: true, streak_h: 2, exit_date: null,
      exit_price: null, exit_reason: null, ret_pct: null, touch: null, ...overrides,
    });
    expect(basketReturn([
      trade({ ret_pct: 9.0, weight: 0.5 }),
      trade({ ret_pct: 17.14, weight: 0.5 }),
    ])).toBeCloseTo(13.07);
    expect(basketReturn([trade({ ret_pct: 12.6, weight: 1 })])).toBe(12.6);
    // 两席只触发一席:另半仓留现金;只有主动筛选子集时才归一。
    expect(basketReturn([trade({ ret_pct: 10, weight: 0.5 })])).toBe(5);
    expect(basketReturn([trade({ ret_pct: 10, weight: 0.5 })], true)).toBe(10);
    expect(basketReturn([trade({ ret_pct: -5, overlap: true })])).toBeNull();
    expect(basketReturn([])).toBeNull();
  });
});

describe("情绪弹窗逐日翻看", () => {
  const threeDays: HprSentimentMonthPayload = {
    status: "ok",
    month: "2024-03",
    days: [sentimentDay("2024-03-04", {}), sentimentDay("2024-03-05", {}), sentimentDay("2024-03-06", {})],
  };

  it("dayNavigation:按当月交易日列表给上一日/下一日,首尾与未知日期给 null", () => {
    expect(dayNavigation("2024-03-05", threeDays)).toEqual({ prev: "2024-03-04", next: "2024-03-06", index: 2, total: 3 });
    expect(dayNavigation("2024-03-04", threeDays)).toMatchObject({ prev: null, next: "2024-03-05", index: 1 });
    expect(dayNavigation("2024-03-06", threeDays)).toMatchObject({ prev: "2024-03-05", next: null, index: 3 });
    expect(dayNavigation("2024-03-07", threeDays)).toEqual({ prev: null, next: null, index: 0, total: 3 });
    expect(dayNavigation(null, undefined)).toEqual({ prev: null, next: null, index: 0, total: 0 });
    expect(dayNavigation("2024-03-05", { status: "unavailable" })).toEqual({ prev: null, next: null, index: 0, total: 0 });
  });

  it("翻日使用固定窗口高度，头部不动、内容独立滚动且滚动条常驻", () => {
    const html = renderSentiment(SENTIMENT_PAYLOAD, {}, threeDays);
    const dialogClass = html.match(/role="dialog"[^>]*class="([^"]+)"/)?.[1] ?? "";
    expect(dialogClass).toContain("h-[90vh]");
    expect(dialogClass).toContain("max-h-[860px]");
    expect(dialogClass).not.toContain("max-h-[90vh]");
    expect(html).toContain("min-h-0 flex-1 overflow-y-scroll overflow-x-hidden p-0");
    expect(html).toContain("shrink-0");
  });

  it("头部渲染上一日/下一日与当月第几日;首日禁用上一日、末日禁用下一日", () => {
    const middle = renderSentiment(SENTIMENT_PAYLOAD, {}, threeDays);
    expect(middle).toContain("‹ 上一日");
    expect(middle).toContain("下一日 ›");
    expect(middle).toContain("2/3");
    expect(middle).not.toMatch(/<button[^>]*\sdisabled=""/);
    const last = renderSentiment(
      SENTIMENT_PAYLOAD,
      {},
      { ...threeDays, days: threeDays.days!.slice(0, 2) },
    );
    // 当前日 2024-03-05 是列表最后一日 → 下一日禁用、上一日可用
    // 手机端按钮文案收成 ‹/›,桌面端全称在内部 span 里,按按钮内任意后代文本匹配
    expect(last.match(/<button[^>]*\sdisabled=""[^>]*>(?:(?!<\/button>)[\s\S])*下一日/)).not.toBeNull();
    expect(last.match(/<button(?![^>]*\sdisabled="")[^>]*>(?:(?!<\/button>)[\s\S])*上一日/)).not.toBeNull();
    expect(last).toContain("2/2");
  });
});
