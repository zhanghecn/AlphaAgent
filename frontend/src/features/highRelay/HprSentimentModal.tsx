import { Fragment } from "react";
import { useQuery } from "@tanstack/react-query";

import {
  fetchHprSentiment,
  fetchHprSentimentMonth,
  type HprOpenBucket,
  type HprSentimentEntry,
  type HprSentimentMonthPayload,
  type HprSentimentSummary,
} from "@/api/highRelay";
import { EmptyState } from "@/components/EmptyState";
import { ErrorState } from "@/components/ErrorState";
import { LoadingState } from "@/components/LoadingState";
import { StockIdentityLink } from "@/components/StockIdentityLink";
import { exitReasonLabel } from "@/features/highRelay/exitReasons";
import { Modal, ModalBody, ModalHeader } from "@/components/ui/modal";
import { cn, formatPct } from "@/lib/utils";

export const HPR_SENTIMENT_QUERY_KEY = "hprSentiment";
export const HPR_SENTIMENT_MONTH_QUERY_KEY = "hprSentimentMonth";   // 情绪条与弹窗翻日共用

/** 竞价档人话(与后端 open_buckets 同序):顶格≥9.5/高开≥3/平开≥0/低开≥-5/深低开<-5 */
const BUCKET_ORDER: HprOpenBucket[] = ["cap", "high", "flat", "low", "deep"];
const BUCKET_LABELS: Record<HprOpenBucket, string> = {
  cap: "顶格",
  high: "高开",
  flat: "平开",
  low: "低开",
  deep: "深低开",
};
const WEEKDAYS = ["日", "一", "二", "三", "四", "五", "六"];
const TABLE_COLUMNS = 9;

export function weekdayLabel(date: string): string {
  const parsed = new Date(`${date}T00:00:00`);
  return Number.isNaN(parsed.getTime()) ? "" : `周${WEEKDAYS[parsed.getDay()]}`;
}

export function bucketLabel(bucket: HprOpenBucket | null): string {
  return bucket ? BUCKET_LABELS[bucket] : "—";
}

/** 全天结果:封板晋级 → N 板 / 炸板(触板未封) / 断板(全天未触板) / 停牌 */
export function outcomeLabel(entry: HprSentimentEntry): { text: string; className: string } {
  if (entry.suspended || entry.auction_pct == null) {
    return { text: "停牌/无日线", className: "text-muted-foreground" };
  }
  if (entry.sealed) return { text: `封板 → ${entry.streak_today}板`, className: "text-rise" };
  if (entry.touched) return { text: "炸板", className: "text-amber-600" };
  return { text: "断板", className: "text-muted-foreground" };
}

/** 晋级率(%):封板 ÷ 有当日日线的梯队数;无样本 → null */
export function promotionRate(summary: HprSentimentSummary): number | null {
  const live = summary.n - summary.suspended;
  return live > 0 ? Math.round((summary.sealed / live) * 100) : null;
}

/** 收益(E3)格:可买且已完结=收益%(附退出日与原因);持有中;顶格/一字/未触板=不买或买不进 */
export function e3Label(entry: HprSentimentEntry): { text: string; className: string; note: string } {
  if (entry.e3_ret_pct != null) {
    const exit = entry.e3_exit_date ? `${entry.e3_exit_date.slice(5)} ` : "";
    return {
      text: formatPct(entry.e3_ret_pct),
      className: tone(entry.e3_ret_pct),
      note: `${exit}${exitReasonLabel(entry.e3_exit_reason)}`,
    };
  }
  if (entry.e3_unfinished) return { text: "持有中", className: "text-muted-foreground", note: "数据尾部,卖出纪律还没走完" };
  if (entry.one_word) return { text: "一字", className: "text-muted-foreground", note: "全天一字,买不进" };
  if (entry.open_bucket === "cap") {
    return { text: "顶格回避", className: "text-muted-foreground", note: "今开≥9.5%,高位接力硬规则不买" };
  }
  return { text: "未到9%", className: "text-muted-foreground", note: "全天没有严格突破+9%,买不进" };
}

/** 板位名:与池的 group4 命名同一套(二接三/三接四,更高位 N接N+1) */
export function boardGroupLabel(nBoard: number): string {
  if (nBoard === 2) return "二接三";
  if (nBoard === 3) return "三接四";
  return `${nBoard}接${nBoard + 1}`;
}

export interface LadderGroup {
  n_board: number;
  label: string;
  entries: HprSentimentEntry[];
  /** 有当日日线、参与竞价统计的只数(停牌不计) */
  live: number;
  avgAuction: number | null;
  cap: number;
  sealed: number;
  broken: number;
  failed: number;
  promotionRate: number | null;
  /** 组内可买且已完结的票数与均收益(E3) */
  e3N: number;
  e3Avg: number | null;
}

/** 按昨日连板高度分组(主人 2026-12-07「按照同连板高度分组」):高板位在前,
 *  组内保持后端顺序(竞价强者在前);组头数字只统计有当日日线的票。 */
export function groupLadder(entries: HprSentimentEntry[]): LadderGroup[] {
  const byBoard = new Map<number, HprSentimentEntry[]>();
  for (const entry of entries) {
    const bucket = byBoard.get(entry.n_board) ?? [];
    bucket.push(entry);
    byBoard.set(entry.n_board, bucket);
  }
  return [...byBoard.entries()]
    .sort(([a], [b]) => b - a)
    .map(([n_board, groupEntries]) => {
      const liveEntries = groupEntries.filter((e) => e.auction_pct != null);
      const pcts = liveEntries.map((e) => e.auction_pct as number);
      const sealed = liveEntries.filter((e) => e.sealed).length;
      const e3s = groupEntries
        .filter((e) => e.e3_ret_pct != null)
        .map((e) => e.e3_ret_pct as number);
      return {
        n_board,
        label: boardGroupLabel(n_board),
        entries: groupEntries,
        live: liveEntries.length,
        avgAuction: pcts.length ? pcts.reduce((sum, v) => sum + v, 0) / pcts.length : null,
        cap: liveEntries.filter((e) => e.open_bucket === "cap").length,
        sealed,
        broken: liveEntries.filter((e) => e.touched && !e.sealed).length,
        failed: liveEntries.filter((e) => !e.touched).length,
        promotionRate: liveEntries.length ? Math.round((sealed / liveEntries.length) * 100) : null,
        e3N: e3s.length,
        e3Avg: e3s.length ? e3s.reduce((sum, v) => sum + v, 0) / e3s.length : null,
      };
    });
}

export interface BoardHeight {
  /** 今日封板封到的最高连板数(0=当日梯队无一封板) */
  today: number;
  /** 昨日梯队的最高连板数 */
  prev: number;
  /** 扛最高板的票(streak_today == today) */
  holders: string[];
}

/** 空间高度(主人 2026-12-07「显示最高板到哪里」):今日最高板封到第几板、哪只票扛的,
 *  对照昨日最高板看高度是升是降——高位票按竞价开盘后能封到哪一层,一眼可见。 */
export function boardHeight(entries: HprSentimentEntry[]): BoardHeight {
  const sealed = entries.filter((e) => e.sealed);
  const today = sealed.reduce((top, e) => Math.max(top, e.streak_today), 0);
  return {
    today,
    prev: entries.reduce((top, e) => Math.max(top, e.n_board), 0),
    holders: today > 0
      ? sealed.filter((e) => e.streak_today === today).map((e) => e.name || e.vt_symbol)
      : [],
  };
}

/** 高度变化文案:今日无封板=断层;今日高于昨日=升;低于=降;相等=持平 */
export function heightTrend(height: BoardHeight): { text: string; className: string } {
  if (height.today === 0) return { text: "断层", className: "text-fall" };
  if (height.today > height.prev) return { text: "升", className: "text-rise" };
  if (height.today < height.prev) return { text: "降", className: "text-fall" };
  return { text: "持平", className: "text-muted-foreground" };
}

export interface DayNavigation {
  prev: string | null;
  next: string | null;
  /** 当前日在当月交易日里的序号(1 起;不在列表=0) */
  index: number;
  total: number;
}

/** 逐日翻看(主人 2026-12-07「逐步分析每个交易日」):按当月交易日列表给上一日/下一日。 */
export function dayNavigation(
  date: string | null,
  monthData: HprSentimentMonthPayload | undefined,
): DayNavigation {
  const days = monthData?.status === "ok"
    ? (monthData.days ?? []).map((d) => d.trade_date)
    : [];
  const at = date ? days.indexOf(date) : -1;
  return {
    prev: at > 0 ? days[at - 1] : null,
    next: at >= 0 && at < days.length - 1 ? days[at + 1] : null,
    index: at + 1,
    total: days.length,
  };
}

/** 情绪弹窗(交割单日头 / 口诀历史票买入日共用):当日二接三、三接四及以上票的竞价与全天结果。
 *  date=null 关闭;highlight = {vt_symbol: 徽标文案}(本日买入/仓位占用/本票),在梯队行上打标;
 *  onDateChange = 头部「上一日/下一日」逐日翻看(父组件持有 date,成交打标与情绪条高亮跟着走)。 */
export function HprSentimentModal({
  date,
  highlight = {},
  onClose,
  onDateChange,
}: {
  date: string | null;
  highlight?: Record<string, string>;
  onClose: () => void;
  onDateChange: (date: string) => void;
}) {
  const month = date ? date.slice(0, 7) : null;
  const monthQuery = useQuery({
    queryKey: [HPR_SENTIMENT_MONTH_QUERY_KEY, month],
    queryFn: () => fetchHprSentimentMonth(month!),
    enabled: month !== null,
    staleTime: 10 * 60_000,
  });
  const query = useQuery({
    queryKey: [HPR_SENTIMENT_QUERY_KEY, date],
    queryFn: () => fetchHprSentiment(date!),
    enabled: date !== null,
    staleTime: 10 * 60_000,
  });
  const nav = dayNavigation(date, monthQuery.data);
  return (
    <Modal
      open={date !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      // 固定外框高度，翻日只更新内容；否则矮日突然缩窗，连续点击会落到遮罩上误关。
      className="flex h-[90vh] max-h-[860px] w-full max-w-5xl flex-col"
      ariaLabel="当日情绪"
      closeOnOutsideClick={false}
    >
      <ModalHeader
        title={
          <>
            情绪
            <span className="ml-2 font-mono text-sm font-normal text-muted-foreground">{date}</span>
            {date ? (
              <span className="ml-1.5 hidden whitespace-nowrap text-xs font-normal text-muted-foreground sm:inline">
                {weekdayLabel(date)}
              </span>
            ) : null}
          </>
        }
        onClose={onClose}
        actions={
          <nav className="flex items-center gap-1 text-xs" aria-label="逐日翻看">
            <button
              type="button"
              disabled={!nav.prev}
              onClick={() => nav.prev && onDateChange(nav.prev)}
              className="whitespace-nowrap rounded border px-2 py-0.5 text-muted-foreground hover:bg-muted hover:text-foreground disabled:pointer-events-none disabled:opacity-40"
            >
              <span className="hidden sm:inline">‹ 上一日</span>
              <span className="sm:hidden">‹</span>
            </button>
            <span className="font-mono tabular-nums text-muted-foreground">
              {nav.total > 0 && nav.index > 0 ? `${nav.index}/${nav.total}` : "--"}
            </span>
            <button
              type="button"
              disabled={!nav.next}
              onClick={() => nav.next && onDateChange(nav.next)}
              className="whitespace-nowrap rounded border px-2 py-0.5 text-muted-foreground hover:bg-muted hover:text-foreground disabled:pointer-events-none disabled:opacity-40"
            >
              <span className="hidden sm:inline">下一日 ›</span>
              <span className="sm:hidden">›</span>
            </button>
          </nav>
        }
        className="shrink-0"
      />
      {/* key=date 让翻日回到内容顶部；纵向滚动条常驻，避免有无数据时宽度也跟着跳。 */}
      <ModalBody key={date} className="min-h-0 flex-1 overflow-y-scroll overflow-x-hidden p-0">
        {date !== null && query.isLoading ? (
          <div className="p-4">
            <LoadingState rows={4} />
          </div>
        ) : null}
        {query.isError ? (
          <div className="p-4">
            <ErrorState message="当日情绪暂时不可用" onRetry={() => void query.refetch()} />
          </div>
        ) : null}
        {query.data?.status === "unavailable" ? (
          <div className="p-4">
            <EmptyState message={query.data.reason ?? "该日无情绪数据"} />
          </div>
        ) : null}
        {query.data?.status === "ok" ? (
          <SentimentBody
            tradeDate={query.data.trade_date}
            prevDate={query.data.prev_date ?? null}
            summary={query.data.summary!}
            entries={query.data.entries ?? []}
            highlight={highlight}
          />
        ) : null}
      </ModalBody>
    </Modal>
  );
}

function SentimentBody({
  tradeDate,
  prevDate,
  summary,
  entries,
  highlight,
}: {
  tradeDate: string;
  prevDate: string | null;
  summary: HprSentimentSummary;
  entries: HprSentimentEntry[];
  highlight: Record<string, string>;
}) {
  const live = summary.n - summary.suspended;
  const rate = promotionRate(summary);
  const groups = groupLadder(entries);
  const height = boardHeight(entries);
  const trend = heightTrend(height);
  const holderText = height.holders.length > 2
    ? `${height.holders.slice(0, 2).join("/")}等${height.holders.length}只`
    : height.holders.join("/");
  return (
    <div>
      <div className="border-b px-4 py-2 text-xs leading-5 text-muted-foreground">
        <span className="text-foreground">
          {`${prevDate ? `${prevDate.slice(5)} 收盘` : "昨日"} 2 板及以上 ${summary.n} 只`}
        </span>
        {` · 二接三 ${summary.n2} · 三接四 ${summary.n3} · 4板+ ${summary.n4p}`}
        {summary.suspended > 0 ? ` · 停牌/无日线 ${summary.suspended}` : ""}
        <span className="mx-1.5 text-muted-foreground/40">|</span>
        {"平均竞价 "}
        <span className={cn("font-mono tabular-nums", tone(summary.avg_auction_pct))}>{formatPct(summary.avg_auction_pct)}</span>
        {" 中位 "}
        <span className={cn("font-mono tabular-nums", tone(summary.median_auction_pct))}>{formatPct(summary.median_auction_pct)}</span>
        <span className="mx-1.5 text-muted-foreground/40">|</span>
        {"封板 "}
        <span className="font-mono tabular-nums text-rise">{summary.sealed}</span>
        {` (晋级率 ${rate == null ? "--" : `${rate}%`}) · 炸板 `}
        <span className="font-mono tabular-nums text-amber-600">{summary.broken}</span>
        {" · 断板 "}
        <span className="font-mono tabular-nums">{summary.failed}</span>
        {" · 均收益(E3) "}
        <span className={cn("font-mono tabular-nums", tone(summary.e3_avg_pct))}>
          {summary.e3_n > 0 ? formatPct(summary.e3_avg_pct) : "--"}
        </span>
        {summary.e3_n > 0 ? ` (${summary.e3_n}只)` : ""}
        {summary.e3_unfinished > 0 ? ` · 持有中 ${summary.e3_unfinished}` : ""}
        <span className="mx-1.5 text-muted-foreground/40">|</span>
        {"最高板 "}
        <span className="font-mono tabular-nums text-foreground">
          {height.today > 0 ? `今 ${height.today}板` : "今 无封板"}
        </span>
        {holderText ? `(${holderText})` : ""}
        {` · 昨 ${height.prev}板 `}
        <span className={cn("font-medium", trend.className)}>{trend.text}</span>
        {" · 昨日涨停 "}
        <span className="font-mono tabular-nums">{summary.mkt_lim_prev}</span>
        {" 家"}
      </div>
      <div className="border-b px-4 py-1.5 text-[11px] text-muted-foreground">
        竞价分布:
        {BUCKET_ORDER.map((key) => (
          <span key={key} className="ml-2">
            {`${BUCKET_LABELS[key]} `}
            <span className="font-mono tabular-nums text-foreground">{summary.open_buckets?.[key] ?? 0}</span>
          </span>
        ))}
      </div>
      {entries.length === 0 ? (
        <div className="p-4">
          <EmptyState message={`${tradeDate} 当日没有 2 板及以上的票`} description="前一天没有连板梯队,自然没有接力竞价" />
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="sticky top-0 z-10 border-b bg-background text-xs text-muted-foreground">
              <tr>
                {/* 手机只留 股票/竞价/结果,其余列随断点逐个出现 */}
                <th className="px-2 py-2 text-left font-medium sm:px-3">股票</th>
                <th className="px-2 py-2 text-right font-medium sm:px-3">竞价</th>
                <th className="hidden px-2 py-2 text-left font-medium sm:table-cell sm:px-3">开盘档</th>
                <th className="hidden px-3 py-2 text-right font-medium md:table-cell">最高</th>
                <th className="hidden px-3 py-2 text-right font-medium sm:table-cell">最低</th>
                <th className="hidden px-2 py-2 text-right font-medium sm:table-cell sm:px-3">收盘</th>
                <th className="px-2 py-2 text-right font-medium sm:px-3">收益(E3)</th>
                <th className="hidden px-3 py-2 text-right font-medium md:table-cell">换手</th>
                <th className="px-2 py-2 text-left font-medium sm:px-3">结果</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {groups.map((group) => (
                <Fragment key={group.n_board}>
                  <GroupHeaderRow group={group} />
                  {group.entries.map((entry) => (
                    <SentimentRow
                      key={entry.vt_symbol}
                      entry={entry}
                      mark={highlight[entry.vt_symbol]}
                      topBoard={height.today}
                    />
                  ))}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="border-t px-4 py-1.5 text-[11px] leading-4 text-muted-foreground/70">
        {live > 0 ? (
          <>
            {"梯队全天平均收盘 "}
            <span className={cn("font-mono tabular-nums", tone(summary.avg_close_pct))}>
              {formatPct(summary.avg_close_pct)}
            </span>
            {" · "}
          </>
        ) : null}
        {"竞价=今开÷昨收-1(与交割单竞价列同口径);封板=收盘涨停,炸板=盘中触板未封,断板=全天未触板;昨日板数=信号日连板数,与交割单/回测同一判定。收益(E3)=今开<9.5%且严格突破+9%的票按首个可报价买入(开盘高于触发价按开盘价)、按卖出纪律退出;未突破+9%/顶格不计,均收益只计已完结的票。"}
      </div>
    </div>
  );
}

/** 组头:同连板高度一组的汇总(只数/均竞价/顶格/封板晋级率/炸板/断板),停牌不计 */
function GroupHeaderRow({ group }: { group: LadderGroup }) {
  return (
    <tr className="bg-muted/40">
      <td colSpan={TABLE_COLUMNS} className="px-2 py-1.5 text-xs sm:px-3">
        <span className="font-semibold text-foreground">{group.label}</span>
        <span className="ml-1.5 text-muted-foreground">{`昨 ${group.n_board} 板`}</span>
        <span className="mx-1.5 text-muted-foreground/40">|</span>
        <span className="text-foreground">{`${group.entries.length} 只`}</span>
        {group.live > 0 ? (
          <>
            {" · 均竞价 "}
            <span className={cn("font-mono tabular-nums", tone(group.avgAuction))}>{formatPct(group.avgAuction)}</span>
            {` · 顶格 ${group.cap} · 封板 `}
            <span className="font-mono tabular-nums text-rise">{group.sealed}</span>
            {group.sealed > 0
              ? ` 只 → ${group.n_board + 1}板 (晋级率 ${group.promotionRate ?? "--"}%) · 炸板 `
              : ` 只 (晋级率 ${group.promotionRate ?? "--"}%) · 炸板 `}
            <span className="font-mono tabular-nums text-amber-600">{group.broken}</span>
            {` · 断板 ${group.failed}`}
            {group.e3N > 0 ? (
              <>
                {" · 均收益 "}
                <span className={cn("font-mono tabular-nums", tone(group.e3Avg))}>{formatPct(group.e3Avg)}</span>
              </>
            ) : null}
          </>
        ) : null}
        {group.entries.length > group.live ? ` · 停牌/无日线 ${group.entries.length - group.live}` : ""}
      </td>
    </tr>
  );
}

function SentimentRow({
  entry,
  mark,
  topBoard,
}: {
  entry: HprSentimentEntry;
  mark?: string;
  topBoard: number;
}) {
  const outcome = outcomeLabel(entry);
  const e3 = e3Label(entry);
  const isTop = Boolean(entry.sealed) && entry.streak_today === topBoard && topBoard > 0;
  return (
    <tr className={cn(mark && "bg-primary/[0.06]")}>
      <td className="whitespace-nowrap px-2 py-1.5 sm:px-3">
        <StockIdentityLink name={entry.name || entry.vt_symbol} vtSymbol={entry.vt_symbol} />
        {mark ? (
          <span className="ml-1 rounded bg-primary/15 px-1 py-0.5 text-[10px] font-medium text-primary">
            {mark}
          </span>
        ) : null}
      </td>
      <td className={cn("whitespace-nowrap px-2 py-1.5 text-right font-mono font-medium tabular-nums sm:px-3", tone(entry.auction_pct))}>
        {formatPct(entry.auction_pct)}
      </td>
      <td className="hidden whitespace-nowrap px-2 py-1.5 text-xs text-muted-foreground sm:table-cell sm:px-3">
        {bucketLabel(entry.open_bucket)}
        {entry.one_word ? (
          <span className="ml-1 rounded bg-muted px-1 text-[10px] text-muted-foreground">一字</span>
        ) : null}
      </td>
      <td className={cn("hidden whitespace-nowrap px-3 py-1.5 text-right font-mono text-xs tabular-nums md:table-cell", tone(entry.high_pct))}>
        {formatPct(entry.high_pct)}
      </td>
      <td className={cn("hidden whitespace-nowrap px-3 py-1.5 text-right font-mono text-xs tabular-nums sm:table-cell", tone(entry.low_pct))}>
        {formatPct(entry.low_pct)}
      </td>
      <td className={cn("hidden whitespace-nowrap px-2 py-1.5 text-right font-mono text-xs tabular-nums sm:table-cell sm:px-3", tone(entry.close_pct))}>
        {formatPct(entry.close_pct)}
      </td>
      <td className="whitespace-nowrap px-2 py-1.5 text-right sm:px-3" title={e3.note}>
        <div className={cn("font-mono font-medium tabular-nums", e3.className)}>{e3.text}</div>
        {entry.e3_ret_pct != null ? (
          <div className="hidden text-[10px] font-normal text-muted-foreground sm:block">
            {`${entry.e3_exit_date?.slice(5) ?? ""} ${exitReasonLabel(entry.e3_exit_reason)}`}
          </div>
        ) : null}
      </td>
      <td className="hidden whitespace-nowrap px-3 py-1.5 text-right font-mono text-xs tabular-nums text-muted-foreground md:table-cell">
        {entry.turnover_rate == null ? "--" : `${entry.turnover_rate.toFixed(2)}%`}
      </td>
      <td className={cn("whitespace-nowrap px-2 py-1.5 text-xs font-medium sm:px-3", outcome.className)}>
        {/* 手机只留 封板/炸板/断板,晋级到第几板由收益列和组头说明 */}
        <span className="sm:hidden">{outcome.text.split(" ")[0]}</span>
        <span className="hidden sm:inline">{outcome.text}</span>
        {isTop ? (
          <span className="ml-1 rounded bg-rise/15 px-1 py-0.5 text-[10px] font-medium text-rise">最高板</span>
        ) : null}
      </td>
    </tr>
  );
}

function tone(value: number | null | undefined) {
  if (value == null) return "text-muted-foreground";
  return value > 0 ? "text-rise" : value < 0 ? "text-fall" : "text-muted-foreground";
}
