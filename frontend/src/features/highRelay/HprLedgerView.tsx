import { Fragment, useMemo, useState } from "react";

import type { HprLedgerDay, HprLedgerMonth, HprLedgerTrade } from "@/api/highRelay";
import { EmptyState } from "@/components/EmptyState";
import { StockIdentityLink } from "@/components/StockIdentityLink";
import { HprSentimentModal } from "@/features/highRelay/HprSentimentModal";
import { HprSentimentMonthStrip } from "@/features/highRelay/HprSentimentMonthStrip";
import { EXIT_REASON_LABELS } from "@/features/highRelay/exitReasons";
import { cn, formatPct, formatPrice } from "@/lib/utils";

// v7.3 交割单切动态组口径:含 K 系出手点(当月弱市组启用的成交笔,紫色系)
const POINT_KEYS = ["A1", "A2", "A3", "B1", "B2", "B3", "C1", "C2", "C3", "K2", "K4", "K5", "K9", "K3", "K10", "S1", "S3"] as const;

const POINT_BADGES: Record<string, { label: string; className: string }> = {
  A1: { label: "A1", className: "bg-rise/15 text-rise" },
  A2: { label: "A2", className: "bg-teal-500/15 text-teal-500" },
  B1: { label: "B1", className: "bg-amber-500/15 text-amber-500" },
  B2: { label: "B2", className: "bg-yellow-500/15 text-yellow-500" },
  C1: { label: "C1", className: "bg-emerald-500/15 text-emerald-500" },
  A3: { label: "A3", className: "bg-rose-500/15 text-rose-500" },
  B3: { label: "B3", className: "bg-orange-500/15 text-orange-500" },
  C2: { label: "C2", className: "bg-primary/15 text-primary" },
  C3: { label: "C3", className: "bg-primary/15 text-primary" },
  K2: { label: "K2", className: "bg-violet-500/15 text-violet-500" },
  K4: { label: "K4", className: "bg-violet-500/15 text-violet-500" },
  K5: { label: "K5", className: "bg-violet-500/15 text-violet-500" },
  K9: { label: "K9", className: "bg-violet-500/15 text-violet-500" },
  K3: { label: "K3", className: "bg-violet-500/15 text-violet-500" },
  K10: { label: "K10", className: "bg-violet-500/15 text-violet-500" },
  S1: { label: "S1·奇兵", className: "bg-emerald-500/15 text-emerald-500" },
  S3: { label: "S3·奇兵", className: "bg-emerald-500/15 text-emerald-500" },
};

/** 完整日篮=Σ(既定仓位×E3),未触发名额留现金;筛选子集时才按剩余仓位归一 */
export function basketReturn(trades: HprLedgerTrade[], normalize = false): number | null {
  const weighted = trades
    .filter((t) => t.ret_pct != null && !t.overlap)
    .map((t) => [t.weight ?? 1, t.ret_pct as number] as const);
  const weightSum = weighted.reduce((sum, [w]) => sum + w, 0);
  return weightSum > 0
    ? weighted.reduce((sum, [w, r]) => sum + w * r, 0) / (normalize ? weightSum : 1)
    : null;
}

/** 高位接力历史交割单:普通口诀与奇兵共用同日首触规则,支持月份/口诀/搜票筛选。 */
export function HprLedgerView({
  ledgerDays,
  months,
  month,
  onMonthChange,
}: {
  ledgerDays: HprLedgerDay[];
  months: HprLedgerMonth[];
  month: string | null;
  onMonthChange: (month: string) => void;
  caliber?: string;
}) {
  const [pointFilter, setPointFilter] = useState<string>("all");
  const [keyword, setKeyword] = useState("");
  // 情绪下钻(主人 2026-12-07):点日头看当日二接三/三接四及以上票的竞价;成交票在梯队里打标
  const [sentimentDate, setSentimentDate] = useState<string | null>(null);
  const sentimentMarks = useMemo(() => {
    const day = ledgerDays.find((d) => d.trade_date === sentimentDate);
    if (!day) return {};
    return Object.fromEntries(
      day.trades.map((t) => [t.vt_symbol, t.overlap ? "仓位占用" : "本日买入"] as const),
    );
  }, [ledgerDays, sentimentDate]);

  const filteredDays = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    const filtering = pointFilter !== "all" || !!kw;
    return ledgerDays
      .map((day) => {
        const trades = day.trades
          .filter((t) => (pointFilter === "all" || t.point === pointFilter))
          .filter((t) =>
            !kw
            || t.vt_symbol.toLowerCase().includes(kw)
            || (t.name ?? "").toLowerCase().includes(kw),
          );
        if (!trades.length) return null;
        return { day, trades, ret: basketReturn(trades, filtering), filtering };
      })
      .filter((item): item is NonNullable<typeof item> => item !== null);
  }, [ledgerDays, pointFilter, keyword]);
  const tradeCount = filteredDays.reduce((sum, item) => sum + item.trades.length, 0);
  // 情绪条描边格:当月每个成交日的日篮收益(不受口诀/搜票筛选影响,与月份联动)
  const basketByDate = useMemo(
    () => Object.fromEntries(ledgerDays.map((day) => [
      day.trade_date,
      { ret: basketReturn(day.trades), count: day.trades.filter((t) => !t.overlap).length },
    ])),
    [ledgerDays],
  );

  const pointSummaries = useMemo(
    () => summarizeByPoint(ledgerDays),
    [ledgerDays],
  );

  if (!ledgerDays.length) {
    return <EmptyState message="该月暂无交割记录——先在回测页运行一次「重新计算」,或切换其他月份" />;
  }

  return (
    <section aria-label="高位接力历史交割单" className="rounded-lg border">
      <div className="border-b px-4 py-2 text-xs text-muted-foreground">
        回测模拟口径(非实盘):<span className="text-foreground">动态口诀组纪律——每月自动切换启用组(近一年哪组赚得多用哪组),当月未启用组的命中不成交</span>(2020-01~07 双开期两组都出手/2020-08~2023-08 弱市组 K 系/2023-09 起强市组八条)
        ;9:25全部合规候选按今开%取前2只各占1/2(只有1只候选时满仓),未触发名额留现金不递补,S1 只在独占日出手、有其它候选时让位,严格突破+9%按首个可报价买入(开盘高于触发价按开盘价);买入次日起每天只看尾盘:涨停继续拿、封死跌停卖不出去顺延次日尾盘、其余尾盘卖(15日兜底);提前跑只看连板高度:8板以上偏弱开竞价卖、6板以上不是深开盘中破-8%立马卖;收益=E3卖出纪律口径。普通口诀、通用组与奇兵只负责选票;首触时刻仅展示,不参与成交;任何仓位未完全释放(含尾盘卖出日当天)不开新仓,当日候选标「仓位占用」灰行仅供参考。主回测只列入选成交,实时前推成交随产品上线逐日沉淀。
      </div>
      <div className="border-b px-4 py-2 text-[11px] text-muted-foreground">
        日篮收益 = Σ(仓位 × 个股 E3);例如 50%×+9.00% + 50%×+17.14% = +13.07%。
        个股收益不能直接相加;点筛选/搜票后按剩余票的仓位重新归一。
      </div>

      <PointSummaryBar summaries={pointSummaries} />

      <div className="flex flex-wrap items-end gap-2 border-b px-4 py-2">
        <label className="text-xs text-muted-foreground">
          月份
          <select
            className="mt-1 block h-9 rounded-md border bg-background px-2 text-sm"
            value={month ?? ""}
            onChange={(e) => onMonthChange(e.target.value)}
            aria-label="选择月份"
          >
            {months.map((m) => (
              <option key={m.month} value={m.month}>
                {m.month} · {m.days ?? m.count}天/{m.count}笔 · 均{m.avg_ret_pct == null ? "--" : formatPct(m.avg_ret_pct)}
              </option>
            ))}
          </select>
        </label>
        <span className="inline-flex border">
          {(["all", ...POINT_KEYS] as const).map((pk) => (
            <button
              key={pk}
              type="button"
              onClick={() => setPointFilter(pk)}
              className={cn(
                "px-3 py-1 text-xs",
                pointFilter === pk ? "bg-primary/15 font-medium text-primary" : "text-muted-foreground",
              )}
            >
              {pk === "all" ? "全部" : pk}
            </button>
          ))}
        </span>
        <label className="text-xs text-muted-foreground">
          搜票
          <input
            type="text"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder="代码 / 名称"
            className="mt-1 block h-9 w-36 border bg-background px-2 text-sm text-foreground"
          />
        </label>
        <span className="text-xs text-muted-foreground">{tradeCount} 条记录 · {filteredDays.length} 天</span>
      </div>

      <HprSentimentMonthStrip
        month={month ?? ""}
        tradesByDate={basketByDate}
        activeDate={sentimentDate}
        onPick={setSentimentDate}
      />

      {tradeCount === 0 ? (
        <EmptyState message="无匹配记录" description="调整方案点筛选或搜索关键字" />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1180px] text-sm">
            <thead className="border-b bg-muted/30 text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 text-left font-medium">股票</th>
                <th className="px-3 py-2 text-left font-medium">点</th>
                <th className="px-3 py-2 text-left font-medium">组</th>
                <th className="px-3 py-2 text-right font-medium">仓位</th>
                <th className="px-3 py-2 text-right font-medium">竞价</th>
                <th className="px-3 py-2 text-right font-medium">买入价</th>
                <th className="px-3 py-2 text-right font-medium">首触(参考)</th>
                <th className="px-3 py-2 text-right font-medium">卖出价</th>
                <th className="px-3 py-2 text-right font-medium">卖出日</th>
                <th className="px-3 py-2 text-left font-medium">卖出原因</th>
                <th className="px-3 py-2 text-right font-medium">持有板数</th>
                <th className="px-3 py-2 text-right font-medium">收益(E3)</th>
                <th className="px-3 py-2 text-right font-medium">加权贡献</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {filteredDays.map(({ day, trades, ret, filtering }) => (
                <Fragment key={day.trade_date}>
                  <tr className="bg-muted/30">
                    <td colSpan={13} className="px-3 py-2">
                      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
                        <span className="font-mono text-xs text-muted-foreground">{day.trade_date}</span>
                        <button
                          type="button"
                          onClick={() => setSentimentDate(day.trade_date)}
                          aria-label={`查看 ${day.trade_date} 情绪`}
                          title="当日二接三、三接四及以上票的早盘竞价情况"
                          className="rounded border border-primary/40 px-1.5 py-0.5 text-[11px] font-medium text-primary hover:bg-primary/10"
                        >
                          情绪
                        </button>
                        <span className={cn("text-sm font-semibold", tone(ret))}>
                          日篮 {ret == null ? "--" : formatPct(ret)}
                        </span>
                        <span className="text-[11px] text-muted-foreground">
                          {trades.length}笔 · {weightLabel(trades)}
                          {filtering ? " · 筛选子集按剩余仓位归一" : ""}
                        </span>
                      </div>
                    </td>
                  </tr>
                  {trades.map((trade) => (
                    <LedgerRow key={`${day.trade_date}-${trade.vt_symbol}`} trade={trade} />
                  ))}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <HprSentimentModal
        date={sentimentDate}
        highlight={sentimentMarks}
        onClose={() => setSentimentDate(null)}
        onDateChange={setSentimentDate}
      />
    </section>
  );
}

function weightLabel(trades: HprLedgerTrade[]): string {
  const executed = trades.filter((t) => !t.overlap && t.weight != null);
  const weights = [...new Set(executed.map((t) => t.weight as number))].sort((a, b) => b - a);
  if (weights.length === 1) {
    return weights[0] === 1 ? "满仓" : `各${Math.round(weights[0] * 100)}%`;
  }
  return weights.map((w) => `${Math.round(w * 100)}%`).join("/");
}

function LedgerRow({ trade }: { trade: HprLedgerTrade }) {
  const badge = POINT_BADGES[trade.point] ?? null;
  return (
    <tr className={trade.overlap ? "opacity-50" : undefined}>
      <td className="px-3 py-2">
        <StockIdentityLink name={trade.name ?? trade.vt_symbol} vtSymbol={trade.vt_symbol} />
      </td>
      <td className="px-3 py-2">
        {badge ? (
          <span className={cn("rounded px-1.5 py-0.5 text-[10px] font-medium", badge.className)}>
            {badge.label}
            {trade.level === "A" ? "·出" : "·轻"}
          </span>
        ) : null}
        {trade.overlap ? (
          <span className="ml-1 rounded bg-muted px-1 py-0.5 text-[10px] text-muted-foreground" title="仓位未完全释放(含尾盘卖出日当天),当日不开新仓;收益仅作参考">
            仓位占用
          </span>
        ) : null}
      </td>
      <td className="px-3 py-2 text-xs text-muted-foreground">{trade.group4}</td>
      <td className="px-3 py-2 text-right font-mono tabular-nums text-xs text-muted-foreground">
        {trade.weight == null ? "—" : `${Math.round(trade.weight * 100)}%`}
      </td>
      <td className={cn("px-3 py-2 text-right font-mono tabular-nums", tone(trade.auction_pct))}>
        {trade.auction_pct == null ? "--" : formatPct(trade.auction_pct)}
      </td>
      <td className="px-3 py-2 text-right font-mono tabular-nums">{formatPrice(trade.entry_price)}</td>
      <td className="px-3 py-2 text-right font-mono tabular-nums text-muted-foreground">
        {trade.touch ?? "--"}
      </td>
      <td className="px-3 py-2 text-right font-mono tabular-nums">{formatPrice(trade.exit_price)}</td>
      <td className="px-3 py-2 text-right font-mono tabular-nums text-muted-foreground">
        {trade.exit_date ?? "--"}
      </td>
      <td className="px-3 py-2 text-xs text-muted-foreground">
        {trade.exit_reason ? EXIT_REASON_LABELS[trade.exit_reason] ?? trade.exit_reason : "--"}
      </td>
      <td className="px-3 py-2 text-right font-mono tabular-nums text-muted-foreground">
        {trade.sealed ? `${trade.streak_h}板` : "炸板"}
      </td>
      <td className={cn("px-3 py-2 text-right font-mono tabular-nums font-medium", tone(trade.ret_pct))}>
        {trade.ret_pct == null ? "--" : formatPct(trade.ret_pct)}
      </td>
      <td className={cn("px-3 py-2 text-right font-mono tabular-nums", tone(trade.weighted_ret_pct))}>
        {trade.weighted_ret_pct == null ? "--" : formatPct(trade.weighted_ret_pct)}
      </td>
    </tr>
  );
}

function PointSummaryBar({
  summaries,
}: {
  summaries: { point: string; count: number; win_rate: number | null; avg_ret_pct: number | null }[];
}) {
  if (!summaries.length) return null;
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 border-b px-4 py-2 text-xs text-muted-foreground">
      <span className="text-muted-foreground/60">分点逐票(未加权):</span>
      {summaries.map((s) => (
        <span key={s.point}>
          <span className="font-medium text-foreground">{s.point}</span> {s.count}笔 · 胜
          {s.win_rate == null ? "--" : `${s.win_rate.toFixed(0)}%`} · 均
          {s.avg_ret_pct == null ? "--" : formatPct(s.avg_ret_pct)}
        </span>
      ))}
    </div>
  );
}

function summarizeByPoint(days: HprLedgerDay[]) {
  const acc = new Map<string, { count: number; win: number; sum: number }>();
  for (const day of days) {
    for (const t of day.trades) {
      if (t.ret_pct == null) continue;
      if (t.overlap) continue; // 同票持仓中未成交,不进收益汇总
      const key = t.point || "—";
      const v = acc.get(key) ?? { count: 0, win: 0, sum: 0 };
      v.count += 1;
      v.sum += t.ret_pct;
      if (t.ret_pct > 0) v.win += 1;
      acc.set(key, v);
    }
  }
  return [...acc.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([point, v]) => ({
      point,
      count: v.count,
      win_rate: v.count ? (v.win / v.count) * 100 : null,
      avg_ret_pct: v.count ? v.sum / v.count : null,
    }));
}

function tone(value: number | null | undefined) {
  if (value == null) return "";
  return value >= 0 ? "text-rise" : "text-fall";
}
