import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown } from "lucide-react";

import {
  fetchHprRules,
  type HprLiveEntry,
  type HprLivePayload,
} from "@/api/highRelay";
import { EmptyState } from "@/components/EmptyState";
import { StockIdentityLink } from "@/components/StockIdentityLink";
import { CopyThsConditionsButton } from "@/components/shared/CopyThsConditionsButton";
import { cn, formatPct, formatPrice } from "@/lib/utils";

import { SyncStatusBar } from "@/components/SyncStatusBar";

const SESSION_LABELS: Record<string, string> = {
  preopen: "盘前",
  auction: "竞价时段",
  first_window: "早盘(09:30~09:45)",
  morning: "上午盘",
  lunch: "午间休市",
  afternoon: "下午盘",
  closed: "已收盘",
};

const STATUS_META: Record<string, { label: string; className: string }> = {
  watching: { label: "待触发", className: "text-muted-foreground" },
  entered: { label: "已买入", className: "text-rise font-semibold" },
  holding: { label: "持有中", className: "text-rise font-semibold" },
  pending_exit: { label: "待退出", className: "text-amber-600" },
  closed: { label: "已了结", className: "text-muted-foreground" },
  skipped_auction: { label: "竞价回避", className: "text-muted-foreground line-through" },
  skipped_gap: { label: "顶格·买不进", className: "text-muted-foreground line-through" },
  skipped_priority: { label: "旧版原口诀优先", className: "text-violet-500/80 line-through" },
  skipped_holding: { label: "同票持仓跳过", className: "text-amber-600 line-through" },
  skipped_later: { label: "较晚触板", className: "text-muted-foreground line-through" },
  skipped_timing: { label: "旧版顺序不明", className: "text-muted-foreground line-through" },
  not_selected: { label: "前二之外", className: "text-muted-foreground line-through" },
  skipped_sole_only: { label: "S1独占门让位", className: "text-muted-foreground line-through" },
  skipped_capital: { label: "仓位未释放", className: "text-amber-600 line-through" },
  no_trigger: { label: "未触发", className: "text-muted-foreground/60" },
};

const EXIT_REASON_LABELS: Record<string, string> = {
  break_day_close: "炸板次日·收盘卖",
  next_close_fail: "次日未涨停·收盘卖",
  break_close: "断板日收盘卖",
  max_hold_close: "15日兜底·收盘卖",
  d2_deep_open_sell: "D+2深开·竞价卖",
  limit_down_defer: "跌停顺延·尾盘卖",
  limit_down_locked: "跌停锁死·15日兜底",
  weak_open_auction: "8板弱开·竞价卖",
  intraday_break: "盘中破-8%·立马卖",
};

/** 打板口诀卡映射(强市组A1~C3 + 弱市组K系v7.1;A=阳 B=阴 C=中性 K=弱市组紫)。 */
const POINT_BADGES: Record<string, { label: string; full: string; className: string }> = {
  A1: { label: "A1", full: "A1 双平贴零(二接三阳)", className: "bg-rise/15 text-rise ring-1 ring-rise/40" },
  A2: { label: "A2", full: "A2 一字转强(二接三阳)", className: "bg-teal-500/15 text-teal-500" },
  B1: { label: "B1", full: "B1 强开系(转温/续强,二接三阴)", className: "bg-amber-500/15 text-amber-500 ring-1 ring-amber-500/40" },
  B2: { label: "B2", full: "B2 捡尸(二接三阴,今开>-3.5且<0)", className: "bg-yellow-500/15 text-yellow-500" },
  C1: { label: "C1", full: "C1 冒泡转弱(阴阳都打,今开<3)", className: "bg-emerald-500/15 text-emerald-500" },
  A3: { label: "A3", full: "A3 高开低吸(三接四阳,低开直接买)", className: "bg-rose-500/15 text-rose-500 ring-1 ring-rose-500/40" },
  B3: { label: "B3", full: "B3 贴零温开(三接四阴)", className: "bg-orange-500/15 text-orange-500" },
  C2: { label: "C2", full: "C2 四板换手(三接四,不分阴阳)", className: "bg-primary/15 text-primary ring-1 ring-primary/40" },
  C3: { label: "C3", full: "C3 一字换手(三接四,不分阴阳)", className: "bg-primary/15 text-primary ring-1 ring-primary/40" },
  // 弱市组(v7.0,定型于2020-22;紫系与强市组区分)
  K2: { label: "K2", full: "C2·弱市版 四板换手(弱市组)", className: "bg-violet-500/15 text-violet-500 ring-1 ring-violet-500/40" },
  K4: { label: "K4", full: "K4 一三换手弱开(弱市组)", className: "bg-violet-500/15 text-violet-500 ring-1 ring-violet-500/40" },
  K5: { label: "K5", full: "K5 二板贴零强开(弱市组,前波=0)", className: "bg-violet-500/15 text-violet-500 ring-1 ring-violet-500/40" },
  K9: { label: "K9", full: "K9 一平二低温开(弱市组)", className: "bg-violet-500/15 text-violet-500 ring-1 ring-violet-500/40" },
  K3: { label: "K3", full: "K3 双低温开贴顶(弱市组)", className: "bg-violet-500/15 text-violet-500 ring-1 ring-violet-500/40" },
  K10: { label: "K10", full: "K10 低价一字锁仓(弱市组)", className: "bg-violet-500/15 text-violet-500 ring-1 ring-violet-500/40" },
  S1: { label: "S1", full: "S1 奇兵·双三换手(两只三板选一板换手更高者,今开0~4触板买)", className: "bg-emerald-500/15 text-emerald-500 ring-1 ring-emerald-500/40" },
  S3: { label: "S3", full: "S3 奇兵·三高低换手(T-1恰好3只三板及以上选一板换手最低者,今开3~4.5且高于二板平均今开,触板买)", className: "bg-emerald-500/15 text-emerald-500 ring-1 ring-emerald-500/40" },
};

const POINT_KEYS = ["A1", "A2", "A3", "B1", "B2", "B3", "C1", "C2", "C3"] as const;
const WEAK_POINT_KEYS = ["K2", "K4", "K5", "K9", "K3", "K10"] as const;

const POINT_COUNT_TONE: Record<string, string> = {
  A1: "text-rise",
  A2: "text-teal-500",
  B1: "text-amber-500",
  B2: "text-yellow-500",
  C1: "text-emerald-500",
  A3: "text-rose-500",
  B3: "text-orange-500",
  C2: "text-primary",
  K2: "text-violet-500",
  K4: "text-violet-500",
  K5: "text-violet-500",
  K9: "text-violet-500",
  K3: "text-violet-500",
  K10: "text-violet-500",
};

/** 动态口诀组横幅样式(v7.1):当前组=哪组口诀赚得多用哪组 */
const DYN_GROUP_META: Record<string, { label: string; className: string }> = {
  strong: { label: "强市组", className: "border-primary/40 bg-primary/10 text-primary" },
  weak: { label: "弱市组", className: "border-violet-500/40 bg-violet-500/10 text-violet-500" },
  both: { label: "双开(样本不足)", className: "border-muted bg-muted/30 text-muted-foreground" },
};

export function HprLiveView({
  payload,
  availableDates,
  selectedDate,
  onDateChange,
}: {
  payload: HprLivePayload;
  availableDates: string[];
  selectedDate: string | null;
  onDateChange: (date: string | null) => void;
}) {
  const rulesQuery = useQuery({
    queryKey: ["hprRules"],
    queryFn: fetchHprRules,
    staleTime: 300_000,
  });
  const [playbookOpen, setPlaybookOpen] = useState(false);
  const entries = payload.entries ?? [];
  const thsConditions = rulesQuery.data?.ths_pool_conditions;
  const playbook = rulesQuery.data?.intraday_playbook ?? [];
  const byPoint = payload.counts.by_point ?? {};
  const byWeakPoint = payload.counts.by_weak_point ?? {};
  const specialCount = payload.counts.by_special_point ?? {};
  const byStatus = payload.counts.by_status ?? {};
  const holdings = payload.holdings ?? [];
  const dyn = payload.dyn_group;

  return (
    <div className="space-y-4">
      <section aria-label="高位接力实时推荐" className="rounded-lg border">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b px-4 py-3 text-xs text-muted-foreground">
          <span className="text-sm font-semibold text-foreground">高位接力 · 实时推荐</span>
          <span className="font-mono tabular-nums">{payload.trade_date}</span>
          <span>{SESSION_LABELS[payload.session_stage] ?? payload.session_stage}</span>
          {payload.stale ? (
            <span className="rounded border border-amber-500/40 px-1.5 py-0.5 text-amber-500">
              非当日(最新可用池)
            </span>
          ) : null}
          <span>池 {payload.counts.pool ?? 0}</span>
          {POINT_KEYS.map((pk) => (
            <span key={pk} className={POINT_COUNT_TONE[pk]}>
              {pk} {byPoint[pk] ?? 0}
            </span>
          ))}
          {WEAK_POINT_KEYS.some((k) => (byWeakPoint[k] ?? 0) > 0) ? (
            <span className="flex items-center gap-2">
              {WEAK_POINT_KEYS.filter((k) => (byWeakPoint[k] ?? 0) > 0).map((k) => (
                <span key={k} className={POINT_COUNT_TONE[k]}>
                  {k} {byWeakPoint[k] ?? 0}
                </span>
              ))}
            </span>
          ) : null}
          <span className="font-semibold text-rise">出手 {payload.counts.active ?? payload.counts.actionable ?? 0}</span>
          {(["S1", "S3"] as const).map((point) => (
            (specialCount[point] ?? 0) > 0
              ? <span key={point} className="text-emerald-500">{point} {specialCount[point]}</span>
              : null
          ))}
          <span className="text-rise">已买入 {byStatus.entered ?? 0}</span>
          <span className="text-rise">持有 {byStatus.holding ?? 0}</span>
          <span>已了结 {byStatus.closed ?? 0}</span>
          <span className="ml-auto flex items-center gap-2">
            <select
              className="h-8 rounded-md border bg-background px-2 text-xs"
              value={selectedDate ?? ""}
              onChange={(e) => onDateChange(e.target.value || null)}
              aria-label="选择回看交易日"
            >
              <option value="">实时</option>
              {availableDates.map((d) => (
                <option key={d} value={d}>{d}</option>
              ))}
            </select>
            {thsConditions
              ? POINT_KEYS.map((pk) => (
                  <CopyThsConditionsButton
                    key={pk}
                    conditions={thsConditions[pk]}
                    label={`复制${pk}条件`}
                  />
                ))
              : null}
          </span>
        </div>

        {holdings.length > 0 ? (
          <div className="space-y-1.5 border-b px-4 py-2 text-xs" aria-label="持仓盘中提示">
            {/* v7.36 两条提前跑(只看连板高度):live_scan 盘中写 sell_alert,这里只读 */}
            {holdings.filter((h) => h.sell_alert).map((h) => (
              <div key={h.vt_symbol} className="flex flex-wrap items-center gap-2 rounded bg-fall/10 px-2 py-1.5 font-semibold text-fall">
                <span>立马跑</span>
                <StockIdentityLink name={h.name ?? h.vt_symbol} vtSymbol={h.vt_symbol} />
                <span className="font-mono">{h.boards} 板</span>
                <span className="font-normal">
                  {h.sell_alert === "weak_open_auction"
                    ? "开得弱（<+3%）→ 9:25 竞价直接卖"
                    : `不是深开、盘中跌破昨收 -8% → 市价卖（现价 ${h.change_pct != null ? formatPct(h.change_pct) : "--"}）`}
                </span>
              </div>
            ))}
            <div className="text-muted-foreground">
              在持：
              {holdings.map((h) => (
                <span key={h.vt_symbol} className={cn("ml-1", h.sell_alert ? "font-medium text-foreground" : undefined)}>
                  {h.name} {h.boards}板{h.change_pct != null ? ` ${formatPct(h.change_pct)}` : ""}
                </span>
              ))}
              <span className="ml-2">（买入次日起每天只看尾盘；8板以上开得弱竞价卖，6板以上不是深开盘中破 -8% 立马卖）</span>
            </div>
          </div>
        ) : null}

        {dyn ? (
          <div
            className={cn(
              "flex flex-wrap items-center gap-x-3 gap-y-1 border-b px-4 py-2 text-xs",
              DYN_GROUP_META[dyn.group]?.className,
            )}
          >
            <span className="font-semibold">当前口诀组:{DYN_GROUP_META[dyn.group]?.label ?? dyn.group}</span>
            {dyn.always_on?.length ? (
              <span className="rounded border border-emerald-500/40 px-1.5 py-px font-medium text-emerald-500">
                通用组 {dyn.always_on.join("、")}
              </span>
            ) : null}
            <span className="text-muted-foreground">
              近一年哪组口诀赚得多就用哪组{dyn.asof ? ` · 数据至 ${dyn.asof}` : ""}
              {dyn.group !== "both" ? "——另一组命中的票只看不买(灰显,常驻口诀除外)" : ""}
            </span>
          </div>
        ) : null}

        <SyncStatusBar
          scan={payload.last_scan}
          tradeDate={payload.trade_date}
          stale={payload.stale}
          eodJobId="hpr_eod_finalize"
          rebuildAt="23:05"
        />

        <div className="border-b px-4 py-2">
          <button
            type="button"
            className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
            onClick={() => setPlaybookOpen((v) => !v)}
            aria-expanded={playbookOpen}
          >
            <ChevronDown size={13} className={cn(playbookOpen && "rotate-180")} />
            盘中执行要点(竞价定型对照「今天开」档,命中方案触板即打)
          </button>
          {playbookOpen ? (
            <ol className="mt-2 list-decimal space-y-1 pl-5 text-xs text-muted-foreground">
              {playbook.map((line) => <li key={line}>{line}</li>)}
            </ol>
          ) : null}
        </div>

        {entries.length === 0 ? (
          <div className="p-4">
            <EmptyState message="今日池为空——盘后统一更新链会自动计算次日池" />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[1380px] text-sm">
              <thead className="border-b bg-muted/30 text-xs text-muted-foreground">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">股票</th>
                  <th className="px-3 py-2 text-left font-medium">方案点</th>
                  <th className="px-3 py-2 text-left font-medium">级别</th>
                  <th className="px-3 py-2 text-left font-medium">打板</th>
                  <th className="px-3 py-2 text-left font-medium">地基</th>
                  <th className="px-3 py-2 text-left font-medium">板型链</th>
                  <th className="px-3 py-2 text-right font-medium">昨收</th>
                  <th className="px-3 py-2 text-right font-medium">触发价</th>
                  <th className="px-3 py-2 text-right font-medium">竞价</th>
                  <th className="px-3 py-2 text-right font-medium">现价</th>
                  <th className="px-3 py-2 text-right font-medium">涨幅</th>
                  <th className="px-3 py-2 text-left font-medium">状态</th>
                  <th className="px-3 py-2 text-right font-medium">首触</th>
                  <th className="px-3 py-2 text-right font-medium">买入价</th>
                  <th className="px-3 py-2 text-right font-medium">退出</th>
                  <th className="px-3 py-2 text-right font-medium">收益</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry) => (
                  <LiveRow key={entry.vt_symbol} entry={entry} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

function LiveRow({ entry }: { entry: HprLiveEntry }) {
  const meta = STATUS_META[entry.status] ?? STATUS_META.watching;
  // v7.1 动态口诀组:出手资格=当前启用组命中(active);未启用组命中/雷达降透明度(只看不做)
  const active = entry.active ?? entry.actionable;
  const dimmed = !active;
  const auctionBlocked =
    entry.status === "skipped_auction" ||
    (entry.avoid_static != null && entry.avoid_static !== "");
  return (
    <tr className={cn("border-b last:border-b-0 hover:bg-muted/30", dimmed && "opacity-50")}>
      <td className="px-3 py-2.5">
        <StockIdentityLink name={entry.name ?? entry.vt_symbol} vtSymbol={entry.vt_symbol} />
      </td>
      <td className="px-3 py-2.5">
        <CandidateBadges entry={entry} />
      </td>
      <td className="px-3 py-2.5 text-xs">
        {active ? (
          entry.level === "A" ? (
            <span className="font-semibold text-rise" title="启用组口诀命中">✅出手</span>
          ) : (
            <span className="font-semibold text-primary" title="候选(今天开窗待盘中确认)">🔵候选</span>
          )
        ) : entry.paused_label ? (
          <span className="text-violet-500/80" title={`口诀命中但${entry.paused_label}(动态口诀组:近一年哪组赚得多用哪组)`}>
            {entry.paused_label}
          </span>
        ) : entry.avoid_static ? (
          <span className="text-amber-600" title={entry.avoid_static}>回避</span>
        ) : (
          <span className="text-muted-foreground/60">雷达</span>
        )}
      </td>
      <td className="px-3 py-2.5 text-xs text-muted-foreground">
        {entry.n_board != null ? `打${entry.n_board + 1}板` : "--"}
      </td>
      <td className="px-3 py-2.5 text-xs" title={`均线 ${entry.ma_state || "--"} · 换手梯度 ${fmtNum(entry.turn_grad)}`}>
        {entry.foundation_yang == null ? "--" : entry.foundation_yang ? "阳" : "阴"}
        {entry.dist_h60 != null ? ` 新高${entry.dist_h60.toFixed(0)}%` : ""}
        {entry.prior_height != null ? ` 前${entry.prior_height}板` : ""}
      </td>
      <td className={cn("px-3 py-2.5 text-xs", auctionBlocked && entry.avoid_static ? "text-amber-600" : "text-muted-foreground")}>
        {entry.chain ?? "--"}
      </td>
      <td className="px-3 py-2.5 text-right font-mono tabular-nums">{formatPrice(entry.prev_close)}</td>
      <td className="px-3 py-2.5 text-right font-mono tabular-nums text-primary">
        {formatPrice(entry.limit_price)}
        <span className="ml-1 text-[10px] text-muted-foreground">封板价</span>
      </td>
      <td className={cn("px-3 py-2.5 text-right font-mono tabular-nums",
        entry.status === "skipped_auction" ? "text-amber-600" : pctTone(entry.auction_pct))}>
        {entry.auction_pct == null ? "--" : formatPct(entry.auction_pct)}
      </td>
      <td className="px-3 py-2.5 text-right font-mono tabular-nums">{formatPrice(entry.last_price)}</td>
      <td className={cn("px-3 py-2.5 text-right font-mono tabular-nums", pctTone(entry.change_pct))}>
        {entry.change_pct == null ? "--" : formatPct(entry.change_pct)}
      </td>
      <td className={cn("px-3 py-2.5 text-xs", meta.className)}>
        {meta.label}
        {entry.status === "holding" && entry.streak_h ? `${entry.streak_h}板` : ""}
        {entry.status === "closed" && entry.exit_reason
          ? ` · ${EXIT_REASON_LABELS[entry.exit_reason] ?? entry.exit_reason}`
          : ""}
      </td>
      <td className="px-3 py-2.5 text-right font-mono tabular-nums text-muted-foreground">
        {formatTimeHM(entry.touched_at)}
      </td>
      <td className="px-3 py-2.5 text-right font-mono tabular-nums">{formatPrice(entry.entry_price)}</td>
      <td className="px-3 py-2.5 text-right font-mono tabular-nums text-muted-foreground">
        {entry.exit_price == null ? "--" : `${formatPrice(entry.exit_price)} / ${entry.exit_date ?? ""}`}
      </td>
      <td className={cn("px-3 py-2.5 text-right font-mono tabular-nums", pctTone(entry.ret_pct))}>
        {entry.ret_pct == null ? "--" : formatPct(entry.ret_pct)}
      </td>
    </tr>
  );
}

function pctTone(value: number | null | undefined) {
  if (value == null) return "";
  return value >= 0 ? "text-rise" : "text-fall";
}

/** 方案点候选列表(主人定2026-10-14:方案点按竞价条件可能不止一个,显示到子项级——
 * A1 双平贴零有「低开等强开/平开等温开」两档,C2×A3·B3 链重叠票今开落哪个窗按哪条)。
 * 每候选=编号·子项+各自竞价窗;竞价定型后落窗候选 ✓,落空/未启用组降透明;
 * 悬浮=该分支完整出手条件(开多少+怎么买)。无候选=雷达(—);纯信号行兜底单徽章。 */
function CandidateBadges({ entry }: { entry: HprLiveEntry }) {
  const rows = [
    ...(entry.candidates ?? []).map((c) => ({ c, weak: false })),
    ...(entry.weak_candidates ?? []).map((c) => ({ c, weak: true })),
  ];
  const tripleTitle = entry.triple_candidate
    ? " · 三高位一板换手最低,今开3~4.5且高于二板均开"
    : "";
  const specialHint = (entry.point === "S1" || entry.point === "S3") && entry.action_hint
    ? <span className="max-w-64 whitespace-normal text-[10px] leading-4 text-muted-foreground">{entry.action_hint}</span>
    : null;
  if (rows.length === 0) {
    const badge = POINT_BADGES[entry.point] ?? null;
    if (!badge) return <span className="text-muted-foreground/60">—</span>;
    const pairTitle = entry.pair_candidate
      ? ` · 己方一换${fmtNum(entry.pair_b1_turn)} / 对手${fmtNum(entry.pair_other_b1_turn)}`
      : "";
    return (
      <div className="flex flex-col items-start gap-0.5">
        <span
          className={cn("rounded px-1.5 py-0.5 text-[10px] font-medium", badge.className)}
          title={`${badge.full}${pairTitle}${tripleTitle}`}
        >
          {badge.label}
        </span>
        {specialHint}
      </div>
    );
  }
  const settled = entry.auction_pct != null;
  return (
    <div className="flex flex-col items-start gap-0.5">
      {rows.map(({ c, weak }, i) => {
        const badge = POINT_BADGES[c.no];
        const groupOn = weak ? entry.weak_active !== false : entry.strong_active !== false;
        const hit =
          settled && c.today[0] <= (entry.auction_pct as number) && (entry.auction_pct as number) < c.today[1];
        return (
          <span
            key={`${c.no}-${c.sub ?? i}`}
            className={cn(
              "whitespace-nowrap rounded px-1.5 py-0.5 text-[10px] font-medium",
              badge?.className ?? "bg-muted text-muted-foreground",
              !groupOn && "opacity-40",
              groupOn && settled && !hit && "opacity-45",
            )}
            title={`${c.no} ${c.name}${c.sub ? `·${c.sub}` : ""} · 今天开${fmtWindow(c.today)} · ${
              c.buy === "低吸" ? "开盘直接买(低吸)" : "盘中触涨停价打"
            }${c.no === "S3" ? tripleTitle : ""}${weak && !groupOn ? "(弱市组未启用,只看不做)" : ""}`}
          >
            {c.no}
            {c.sub ? `·${c.sub}` : ""} {fmtWindow(c.today)}
            {settled && hit ? " ✓" : ""}
          </span>
        );
      })}
      {specialHint}
    </div>
  );
}

/** 今开窗格式化:[lo,hi] → "<3" / "≥6" / "6~9.5"(与后端 action_hint 同口径) */
function fmtWindow(win: [number, number]) {
  const [lo, hi] = win;
  if (lo <= -90) return `<${hi}`;
  if (hi >= 90) return `≥${lo}`;
  return `${lo}~${hi}`;
}

function fmtNum(value: number | null | undefined) {
  return value == null ? "--" : value.toFixed(1);
}

function formatTimeHM(value: string | null) {
  if (!value) return "--";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "--";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Shanghai",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(d);
}
