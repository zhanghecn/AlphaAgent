import { useQuery } from "@tanstack/react-query";

import {
  fetchHprSentimentMonth,
  type HprSentimentDay,
  type HprSentimentSummary,
} from "@/api/highRelay";
import { ErrorState } from "@/components/ErrorState";
import { LoadingState } from "@/components/LoadingState";
import {
  heightTrend,
  HPR_SENTIMENT_MONTH_QUERY_KEY,
  promotionRate,
} from "@/features/highRelay/HprSentimentModal";
import { cn, formatPct } from "@/lib/utils";

/** 交割单某日的成交情况(描边格用):日篮收益 + 真实成交笔数(仓位占用行不算成交) */
export interface SentimentTradeDay {
  ret: number | null;
  count: number;
}

export interface SentimentCell {
  /** 0 = 对齐占位格 */
  day: number;
  date: string | null;
  /** null = 工作日休市/无日线 */
  data: HprSentimentDay | null;
}

/** 月历格:周一~周五 5 列对齐(A股周末不交易,周末不占格),按真实星期落位;
 *  工作日休市留占位格,保证日期位置不串行。 */
export function monthGrid(
  month: string,
  byDate: Record<string, HprSentimentDay>,
): SentimentCell[][] {
  const [year, mon] = month.split("-").map(Number);
  if (!year || !mon || mon < 1 || mon > 12) return [];
  const blank: SentimentCell = { day: 0, date: null, data: null };
  const firstWeekday = new Date(year, mon - 1, 1).getDay();            // 0=周日
  // 月初落在一周的第几列(周一=0);月初是周末则不占位,直接从下一周一开始
  const lead = firstWeekday === 0 || firstWeekday === 6 ? 0 : firstWeekday - 1;
  const weeks: SentimentCell[][] = [];
  let week: SentimentCell[] = Array(lead).fill(blank);
  const daysInMonth = new Date(year, mon, 0).getDate();
  for (let day = 1; day <= daysInMonth; day++) {
    const weekday = new Date(year, mon - 1, day).getDay();
    if (weekday === 0 || weekday === 6) continue;
    const date = `${month}-${String(day).padStart(2, "0")}`;
    week.push({ day, date, data: byDate[date] ?? null });
    if (weekday === 5) {
      weeks.push(week);
      week = [];
    }
  }
  if (week.length) weeks.push([...week, ...Array(5 - week.length).fill(blank)]);
  return weeks;
}

/** 格内最高板短文案:今 N板 + 升/降/平,梯队无一封板=断层(颜色同弹窗的高度变化) */
export function topBoardText(summary: HprSentimentSummary): { text: string; className: string } {
  const trend = heightTrend({ today: summary.max_board, prev: summary.prev_top_board, holders: [] });
  if (summary.max_board === 0) return { text: "断层", className: trend.className };
  const short = trend.text === "持平" ? "平" : trend.text;
  return { text: `${summary.max_board}板${short}`, className: trend.className };
}

/** 底色(A股红热绿冷):晋级率≥50% 红、<25% 绿,中间不上色 */
export function heatClass(rate: number | null): string {
  if (rate == null) return "";
  if (rate >= 50) return "bg-rise/15";
  if (rate < 25) return "bg-fall/10";
  return "";
}

function tone(value: number | null | undefined) {
  if (value == null) return "";
  return value > 0 ? "text-rise" : value < 0 ? "text-fall" : "";
}

const WEEKDAY_HEADS = ["一", "二", "三", "四", "五"];

/** 当月交易日情绪条(历史交割单专用,主人 2026-12-07):交割单月份联动,
 *  每个交易日一格——最高板升降 / 晋级率,有成交的日期描边并显示日篮收益;
 *  点格子打开情绪弹窗逐票看。数据与弹窗翻日共用同一份月度摘要查询。 */
export function HprSentimentMonthStrip({
  month,
  tradesByDate = {},
  activeDate = null,
  onPick,
}: {
  month: string;
  tradesByDate?: Record<string, SentimentTradeDay>;
  activeDate?: string | null;
  onPick: (date: string) => void;
}) {
  const query = useQuery({
    queryKey: [HPR_SENTIMENT_MONTH_QUERY_KEY, month],
    queryFn: () => fetchHprSentimentMonth(month),
    staleTime: 10 * 60_000,
  });
  const days = query.data?.status === "ok" ? (query.data.days ?? []) : [];
  const byDate = Object.fromEntries(days.map((d) => [d.trade_date, d] as const));
  const weeks = monthGrid(month, byDate);
  return (
    <section aria-label="当月交易日情绪" className="border-b">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 px-4 pt-2 text-[11px] text-muted-foreground">
        <span className="text-xs font-semibold text-foreground">当月交易日情绪</span>
        <span>
          每格 = 当日梯队(昨日 2 板及以上)的最高板升降 / 晋级率 / 均收益;均收益 = 今开&lt;9.5%、当日触板且非全天一字的票按涨停价买入、按卖出纪律(E3)卖出的平均收益;描边格 = 当日有成交,下方为日篮收益;点格子逐票看
        </span>
        {query.data?.status === "ok" ? (
          <span className="ml-auto font-mono tabular-nums">{days.length} 个交易日</span>
        ) : null}
      </div>
      {query.isLoading ? (
        <div className="px-4 py-3">
          <LoadingState rows={2} />
        </div>
      ) : null}
      {query.isError ? (
        <div className="px-4 py-3">
          <ErrorState message="当月情绪暂时不可用" onRetry={() => void query.refetch()} />
        </div>
      ) : null}
      {query.data?.status === "unavailable" ? (
        <div className="px-4 py-3 text-xs text-muted-foreground">{query.data.reason ?? "该月无情绪数据"}</div>
      ) : null}
      {weeks.length > 0 ? (
        <div className="grid grid-cols-5 gap-px border-t bg-border mt-2">
          {WEEKDAY_HEADS.map((w) => (
            <div key={w} className="bg-muted/30 px-2 py-1 text-[10px] text-muted-foreground">周{w}</div>
          ))}
          {weeks.flat().map((cell, i) =>
            cell.day === 0 ? (
              <div key={`blank-${i}`} className="min-h-[80px] bg-background" />
            ) : cell.data === null ? (
              <div
                key={cell.date}
                className="min-h-[80px] bg-background px-2 py-1.5 text-[11px] text-muted-foreground/40"
              >
                {cell.day}日
              </div>
            ) : (
              <StripCell
                key={cell.date}
                cell={cell}
                trade={cell.date ? tradesByDate[cell.date] : undefined}
                active={cell.date === activeDate}
                onPick={onPick}
              />
            ),
          )}
        </div>
      ) : null}
    </section>
  );
}

function StripCell({
  cell,
  trade,
  active,
  onPick,
}: {
  cell: SentimentCell;
  trade?: SentimentTradeDay;
  active: boolean;
  onPick: (date: string) => void;
}) {
  const summary = cell.data!.summary;
  const rate = promotionRate(summary);
  const top = topBoardText(summary);
  // 交割单里有这一天(含只有仓位占用行的日子)就描边;没有日篮收益时标「仓位占用」
  const traded = trade !== undefined;
  return (
    <button
      type="button"
      onClick={() => cell.date && onPick(cell.date)}
      aria-label={`情绪条 ${cell.date}`}
      aria-pressed={active}
      className={cn(
        "flex min-h-[80px] flex-col items-start bg-background px-2 py-1.5 text-left text-[11px] leading-4 transition-colors hover:bg-accent",
        heatClass(rate),
        traded && "ring-1 ring-inset ring-primary",
        active && "ring-2 ring-inset ring-primary",
      )}
    >
      <span className="font-mono font-medium tabular-nums text-foreground">{cell.day}日</span>
      <span className={cn("font-mono tabular-nums", top.className)}>{top.text}</span>
      <span className="font-mono tabular-nums text-muted-foreground">{rate == null ? "--" : `${rate}%`}</span>
      <span className={cn("font-mono tabular-nums", tone(summary.e3_avg_pct))}>
        {`均${summary.e3_n > 0 ? formatPct(summary.e3_avg_pct) : "--"}`}
      </span>
      {traded ? (
        <span className={cn("mt-auto font-mono font-medium tabular-nums", tone(trade!.ret))}>
          {trade!.ret == null ? "仓位占用" : formatPct(trade!.ret)}
        </span>
      ) : null}
    </button>
  );
}
