import { useState } from "react";

import type { AiLedgerItem, AiLedgerSummary, AiLedgerPayload } from "@/api/shortTermAi";
import { LoadingState } from "@/components/LoadingState";
import { StockIdentityLink } from "@/components/StockIdentityLink";
import { cn } from "@/lib/utils";

export function retColorClass(v: number | null | undefined): string {
  if (v == null || v === 0) return "text-foreground";
  return v > 0 ? "text-rise" : "text-fall";
}

export function summarizeItems(items: AiLedgerItem[]): AiLedgerSummary {
  const closed = items.filter((x) => x.status === "closed" && x.ret_pct != null);
  const rets = closed.map((x) => Number(x.ret_pct));
  const wins = rets.filter((r) => r > 0).length;
  const n = closed.length;
  const sum = rets.reduce((a, b) => a + b, 0);
  const round2 = (v: number) => Math.round(v * 100) / 100;
  const maxVals = closed.map((x) => x.t1_max_pct).filter((v): v is number => v != null);
  return {
    avg_t1_max_pct: maxVals.length ? round2(maxVals.reduce((a, b) => a + b, 0) / maxVals.length) : null,
    total: items.length,
    closed_count: n,
    not_filled_count: items.filter((x) => x.status === "not_filled").length,
    holding_count: items.filter((x) => x.status === "holding").length,
    pending_count: items.filter((x) => x.status === "pending").length,
    win_rate: n ? round2((wins / n) * 100) : null,
    avg_ret: n ? round2(sum / n) : null,
    sum_ret: n ? round2(sum) : null,
    max_ret: n ? Math.max(...rets) : null,
    min_ret: n ? Math.min(...rets) : null,
  };
}

const STATUS_BADGE: Record<string, string> = {
  closed: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400",
  holding: "bg-primary/15 text-primary",
  not_filled: "bg-muted text-muted-foreground",
  pending: "bg-amber-500/15 text-amber-600",
};

export interface EquityPoint {
  date: string;
  count: number;
  day_sum: number;
  cum_ret: number;
}

export function buildEquityCurve(items: AiLedgerItem[]): EquityPoint[] {
  const byDay = new Map<string, { sum: number; count: number }>();
  for (const x of items) {
    if (x.status !== "closed" || x.ret_pct == null || !x.exit_date) continue;
    const cur = byDay.get(x.exit_date) ?? { sum: 0, count: 0 };
    cur.sum += Number(x.ret_pct);
    cur.count += 1;
    byDay.set(x.exit_date, cur);
  }
  let cum = 0;
  return [...byDay.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([day, v]) => {
      cum = Math.round((cum + v.sum) * 100) / 100;
      return {
        date: day,
        count: v.count,
        day_sum: Math.round(v.sum * 100) / 100,
        cum_ret: cum,
      };
    });
}

function EquityCurveSvg({ points }: { points: EquityPoint[] }) {
  if (!points.length) return null;
  const w = 600;
  const h = 110;
  const vals = [0, ...points.map((p) => p.cum_ret)];
  const minV = Math.min(...vals, -2);
  const maxV = Math.max(...vals, 2);
  const span = Math.max(maxV - minV, 1);
  const xOf = (i: number) => (points.length === 1 ? w / 2 : (i / (points.length - 1)) * (w - 60) + 30);
  const yOf = (v: number) => h - 16 - ((v - minV) / span) * (h - 28);
  const poly = points.map((p, i) => `${xOf(i).toFixed(1)},${yOf(p.cum_ret).toFixed(1)}`).join(" ");
  const lastCum = points[points.length - 1].cum_ret;
  const zeroY = yOf(0);
  return (
    <div className="rounded-md border px-3 py-2.5" data-testid="ai-fupan-equity-curve">
      <div className="flex items-center justify-between text-[11px] text-muted-foreground">
        <span>已平仓等权累计收益曲线（单利加总，按卖出日归集）</span>
        <span className={cn("font-mono text-sm font-semibold", lastCum >= 0 ? "text-rise" : "text-fall")}>
          {lastCum > 0 ? "+" : ""}{lastCum.toFixed(2)}%
        </span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className={cn("mt-1 h-28 w-full", lastCum >= 0 ? "text-rise" : "text-fall")} preserveAspectRatio="none">
        <line x1="0" x2={w} y1={zeroY} y2={zeroY} stroke="currentColor" strokeOpacity="0.25" strokeDasharray="4 4" />
        <polyline points={poly} fill="none" stroke="currentColor" strokeWidth="2" />
        {points.map((p, i) => (
          <circle key={p.date} cx={xOf(i)} cy={yOf(p.cum_ret)} r="4" fill="currentColor" />
        ))}
      </svg>
      <div className="flex justify-between font-mono text-[10px] text-muted-foreground">
        <span>{points[0].date}</span>
        <span>共 {points.length} 个平仓日</span>
        <span>{points[points.length - 1].date}</span>
      </div>
    </div>
  );
}

export function AiFupanLedgerView({
  payload,
  isLoading,
}: {
  payload: AiLedgerPayload | undefined;
  isLoading?: boolean;
}) {
  const [mode, setMode] = useState<"all" | "main">("all");
  const allItems = payload?.items ?? [];
  const items = mode === "all" ? allItems : allItems.filter((x) => !x.kind.includes("替代"));
  const summary = mode === "all" && payload?.summary ? payload.summary : summarizeItems(items);

  if (isLoading && !payload) {
    return <div className="py-4"><LoadingState rows={5} /></div>;
  }

  return (
    <div className="min-w-0 space-y-3">
      <section className="rounded-lg border px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-semibold">AI 短线推荐 · 历史交割单</div>
            <p className="mt-0.5 text-xs text-muted-foreground">
              首列主日期为买入日期 T（小字附复盘推荐日 D），买入按盘中触板开过口即成交（不用收盘结果过滤，无未来函数），卖出用高位接力 E3。
            </p>
          </div>
          <div className="flex rounded-md border p-0.5">
            {([["all", "全部推荐"], ["main", "仅看主选"]] as const).map(([v, label]) => (
              <button
                key={v}
                type="button"
                className={cn(
                  "rounded px-2.5 py-1 text-xs font-medium",
                  mode === v ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground",
                )}
                onClick={() => setMode(v)}
            >
              {label}
            </button>
          ))}
        </div>
        </div>
        <p className="mt-2 text-[11px] leading-5 text-muted-foreground">
          统一口径：不看竞价；盘中触板开过口即成交（含当天炸板亏损，无收盘后未来函数），卖出用 E3 高位接力纪律。
        </p>
        <p className="mt-1 text-[11px] leading-5 text-muted-foreground">{payload?.rule_note}</p>

        <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
          <div className="rounded-md bg-muted/40 px-3 py-2">
            <div className="text-[11px] text-muted-foreground">已平仓 / 总推荐</div>
            <div className="mt-0.5 font-mono text-base font-semibold">
              {summary.closed_count} <span className="text-xs font-normal text-muted-foreground">/ {summary.total}</span>
            </div>
            <div className="text-[10px] text-muted-foreground">
              未成交 {summary.not_filled_count} · 持仓 {summary.holding_count} · 待买 {summary.pending_count}
            </div>
          </div>
          <div className="rounded-md bg-muted/40 px-3 py-2">
            <div className="text-[11px] text-muted-foreground">平仓胜率</div>
            <div className="mt-0.5 font-mono text-base font-semibold">
              {summary.win_rate != null ? `${summary.win_rate}%` : "—"}
            </div>
          </div>
          <div className="rounded-md bg-muted/40 px-3 py-2">
            <div className="text-[11px] text-muted-foreground">平均每笔收益</div>
            <div className={cn("mt-0.5 font-mono text-base font-semibold", retColorClass(summary.avg_ret))}>
              {summary.avg_ret != null ? `${summary.avg_ret > 0 ? "+" : ""}${summary.avg_ret.toFixed(2)}%` : "—"}
            </div>
            <div className="text-[10px] text-muted-foreground">
              次日最高均 {summary.avg_t1_max_pct != null ? `${summary.avg_t1_max_pct > 0 ? "+" : ""}${summary.avg_t1_max_pct.toFixed(2)}%` : "—"}
            </div>
          </div>
          <div className="rounded-md bg-muted/40 px-3 py-2">
            <div className="text-[11px] text-muted-foreground">等权收益合计（单利）</div>
            <div className={cn("mt-0.5 font-mono text-base font-semibold", retColorClass(summary.sum_ret))}>
              {summary.sum_ret != null ? `${summary.sum_ret > 0 ? "+" : ""}${summary.sum_ret.toFixed(2)}%` : "—"}
            </div>
          </div>
          <div className="col-span-2 rounded-md bg-muted/40 px-3 py-2 sm:col-span-1">
            <div className="text-[11px] text-muted-foreground">最好 / 最差单笔</div>
            <div className="mt-0.5 font-mono text-xs font-semibold">
              <span className={retColorClass(summary.max_ret)}>
                {summary.max_ret != null ? `${summary.max_ret > 0 ? "+" : ""}${summary.max_ret.toFixed(2)}%` : "—"}
              </span>
              <span className="mx-1 text-muted-foreground">/</span>
              <span className={retColorClass(summary.min_ret)}>
                {summary.min_ret != null ? `${summary.min_ret.toFixed(2)}%` : "—"}
              </span>
            </div>
          </div>
        </div>
        <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3" data-testid="ai-fupan-structure-summary">
          {([["lianban", "连板龙头（严格 ≥2 连板）"], ["fanbao", "反包（断板后首板且 10 日内有板）"], ["first", "纯首板（10 日内无其它板）"]] as const).map(([k, title]) => {
            const ss = payload?.structure_summary?.[k];
            if (!ss) return null;
            return (
              <div key={k} className="rounded-md border border-dashed px-3 py-2">
                <div className="text-[11px] text-muted-foreground">{title}</div>
                <div className="mt-1 flex items-baseline justify-between">
                  <span className="font-mono text-xs text-muted-foreground">
                    成交 {ss.closed_count} / 推荐 {ss.total}（胜率 {ss.win_rate != null ? `${ss.win_rate}%` : "—"}）
                  </span>
                  <span className={cn("font-mono text-sm font-semibold", retColorClass(ss.avg_ret))}>
                    均 {ss.avg_ret != null ? `${ss.avg_ret > 0 ? "+" : ""}${ss.avg_ret.toFixed(2)}%` : "—"}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <EquityCurveSvg points={buildEquityCurve(items)} />

      {items.length ? (
        <section className="rounded-lg border p-3">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[880px] border-collapse text-xs">
              <thead>
                <tr className="border-b text-left text-muted-foreground">
                  <th className="px-2 py-2 font-medium">买入日期 T</th>
                  <th className="px-2 py-2 font-medium">标的 / 定位</th>
                  <th className="px-2 py-2 font-medium">打板价 B</th>
                  <th className="px-2 py-2 font-medium">T 日表现</th>
                  <th className="px-2 py-2 font-medium">模拟买卖（B → 卖价）</th>
                  <th className="px-2 py-2 text-right font-medium">收益</th>
                  <th className="px-2 py-2 font-medium">状态与说明</th>
                </tr>
              </thead>
              <tbody>
                {items.map((it, idx) => (
                  <tr key={`${it.d_date}-${it.vt_symbol}-${it.kind}-${idx}`} className="border-b last:border-0">
                    <td className="px-2 py-2.5 font-mono align-top">
                      <div className="font-semibold">{(it.buy_date || it.t_date || it.d_date).slice(5)}</div>
                      <div className="mt-0.5 font-sans text-[10px] font-normal text-muted-foreground">复盘 D={it.d_date.slice(5)}</div>
                    </td>
                    <td className="px-2 py-2.5 align-top">
                      <div className="flex items-center gap-1.5">
                        <StockIdentityLink name={it.name} vtSymbol={it.vt_symbol} />
                        {it.score != null ? <span className="font-mono text-xs font-semibold text-primary">{it.score}分</span> : null}
                        {it.board_label ? (
                          <span className={cn(
                            "rounded px-1.5 py-0.5 text-[10px] font-medium",
                            it.board_type === "lianban"
                              ? "bg-primary/10 text-primary"
                              : it.board_type === "fanbao"
                                ? "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                                : "bg-muted text-muted-foreground",
                          )} data-testid="ai-ledger-board-type-badge">{it.board_label}</span>
                        ) : null}
                      </div>
                      <div className="mt-0.5 text-[11px] text-muted-foreground">{it.kind} · {it.role || "—"}</div>
                      {it.entry_mode === "rebreak" ? (
                        <span className="mt-0.5 inline-block rounded bg-primary/10 px-1.5 py-0.5 text-[10px] text-primary">分歧回封标的</span>
                      ) : null}
                      {it.main_line ? <div className="text-[10px] text-primary/80">主线：{it.main_line}</div> : null}
                    </td>
                    <td className="px-2 py-2.5 font-mono align-top">{it.limit_price.toFixed(2)}</td>
                    <td className="px-2 py-2.5 font-mono align-top">
                      {it.t_open_pct != null ? (
                        <div className="space-y-0.5 text-[11px]" data-testid="ai-ledger-t-day-ohlc">
                          <div>
                            开 {it.t_open != null ? it.t_open.toFixed(2) : "—"}{" "}
                            <span className={retColorClass(it.t_open_pct)}>({it.t_open_pct > 0 ? "+" : ""}{it.t_open_pct.toFixed(2)}%)</span>
                          </div>
                          <div>
                            高 {it.t_high != null ? it.t_high.toFixed(2) : "—"}{" "}
                            <span className={retColorClass(it.t_high_pct ?? null)}>({it.t_high_pct != null ? `${it.t_high_pct > 0 ? "+" : ""}${it.t_high_pct.toFixed(2)}%` : "—"})</span>
                          </div>
                          <div>
                            低 {it.t_low != null ? it.t_low.toFixed(2) : "—"}{" "}
                            <span className={retColorClass(it.t_low_pct ?? null)}>({it.t_low_pct != null ? `${it.t_low_pct > 0 ? "+" : ""}${it.t_low_pct.toFixed(2)}%` : "—"})</span>
                          </div>
                          <div>
                            收 {it.t_close != null ? it.t_close.toFixed(2) : "—"}{" "}
                            {it.t_close_pct != null ? <span className={retColorClass(it.t_close_pct)}>({it.t_close_pct > 0 ? "+" : ""}{it.t_close_pct.toFixed(2)}%)</span> : null}
                            {it.t_sealed ? " 封板" : ""}
                          </div>
                        </div>
                      ) : (
                        <span className="font-sans text-muted-foreground">待行情</span>
                      )}
                    </td>
                    <td className="px-2 py-2.5 font-mono align-top">
                      {it.entry_price != null ? (
                        <>
                          <div>{it.entry_price.toFixed(2)}{it.exit_price != null ? ` → ${it.exit_price.toFixed(2)}` : "（持有中）"}</div>
                          <div className="font-sans text-[11px] text-muted-foreground">
                            {it.entry_date?.slice(5)} 买{it.exit_date ? ` · ${it.exit_date.slice(5)} 卖` : ""}{it.hold_days ? ` · 持${it.hold_days}日` : ""}
                          </div>
                        </>
                      ) : (
                        <span className="font-sans text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className={cn("px-2 py-2.5 text-right font-mono text-sm font-semibold align-top", retColorClass(it.ret_pct))}>
                      {it.ret_pct != null ? `${it.ret_pct > 0 ? "+" : ""}${it.ret_pct.toFixed(2)}%` : "—"}
                      {it.t1_max_pct != null ? (
                        <div className="text-[10px] font-normal text-muted-foreground">T+1高 {it.t1_max_pct > 0 ? "+" : ""}{it.t1_max_pct.toFixed(2)}%</div>
                      ) : null}
                    </td>
                    <td className="px-2 py-2.5 align-top max-w-[240px]">
                      <span className={cn("rounded px-1.5 py-0.5 text-[10px] font-medium", STATUS_BADGE[it.status] ?? "bg-muted text-muted-foreground")}>
                        {it.status_label}
                      </span>
                      <div className="mt-1 text-[11px] leading-4 text-muted-foreground">{it.reason}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : (
        <section className="rounded-lg border border-dashed px-4 py-10 text-center text-xs text-muted-foreground">
          暂无交割记录。每个交易日 AI 复盘成功落库后，推荐标的会自动写入这里并逐日结算。
        </section>
      )}
    </div>
  );
}
