import { useState } from "react";
import type React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import { Check, Copy, RefreshCw, Sparkles } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import {
  fetchAiFupanList,
  fetchAiFupanReport,
  fetchAiLedger,
  fetchAiRunDetail,
  fetchAiRuns,
  generateAiFupanReport,
  type AiFupanReport,
  type AiFupanReportMeta,
} from "@/api/shortTermAi";
import { ApiClientError } from "@/api/client";
import { ErrorState } from "@/components/ErrorState";
import { LoadingState } from "@/components/LoadingState";
import { StockIdentityLink } from "@/components/StockIdentityLink";
import { AiFupanLedgerView } from "@/features/shortTermAi/AiFupanLedgerView";
import { AiFupanTraceView } from "@/features/shortTermAi/AiFupanTraceView";
import { cn } from "@/lib/utils";

export const AI_FUPAN_POLL_INTERVAL_MS = 5000;

type MdProps<T extends React.ElementType> = React.ComponentProps<T> & { node?: unknown };

function MdTable({ node, ...props }: MdProps<"table">) {
  void node;
  return (
    <div className="my-3 overflow-x-auto rounded border">
      <table className="w-full border-collapse text-xs leading-5" {...props} />
    </div>
  );
}
function MdTh({ node, ...props }: MdProps<"th">) {
  void node;
  return <th className="border-b bg-muted/60 px-2.5 py-1.5 text-left font-semibold" {...props} />;
}
function MdTd({ node, ...props }: MdProps<"td">) {
  void node;
  return <td className="border-b px-2.5 py-1.5 align-top last:border-r-0" {...props} />;
}
function MdH2({ node, ...props }: MdProps<"h2">) {
  void node;
  return <h2 className="mt-5 mb-2 border-b pb-1.5 text-base font-semibold text-foreground first:mt-0" {...props} />;
}
function MdH3({ node, ...props }: MdProps<"h3">) {
  void node;
  return <h3 className="mt-4 mb-1.5 text-sm font-semibold text-foreground" {...props} />;
}
function MdP({ node, ...props }: MdProps<"p">) {
  void node;
  return <p className="my-1.5 text-xs leading-6 text-foreground/90" {...props} />;
}
function MdUl({ node, ...props }: MdProps<"ul">) {
  void node;
  return <ul className="my-1.5 list-disc space-y-1 pl-5 text-xs leading-6 text-foreground/90" {...props} />;
}

const MD_COMPONENTS = {
  table: MdTable,
  th: MdTh,
  td: MdTd,
  h1: MdH2,
  h2: MdH2,
  h3: MdH3,
  p: MdP,
  ul: MdUl,
};

export function extractGateBadge(summary: string | null | undefined): string | null {
  if (!summary) return null;
  const m = summary.match(/（[^（）]*第\s*\d\s*档[^（）]*）/);
  if (m) return m[0].slice(1, -1);
  const fallback = summary.match(/第\s*\d\s*档/);
  return fallback ? fallback[0] : null;
}

export interface AiFupanViewProps {
  items: AiFupanReportMeta[];
  selectedDate: string | null;
  report: AiFupanReport | null;
  running: AiFupanReportMeta | null;
  isLoading?: boolean;
  isError?: boolean;
  isGenerating?: boolean;
  errorMessage?: string | null;
  noticeMessage?: string | null;
  showLoginHint?: boolean;
  onSelectDate: (tradeDate: string) => void;
  onGenerateLatest: () => void;
  onRegenerateDate: (tradeDate: string) => void;
  onRetryLoad?: () => void;
  onOpenTrace?: (runId?: number | null) => void;
}

export function AiFupanView({
  items,
  selectedDate,
  report,
  running,
  isLoading,
  isError,
  isGenerating,
  errorMessage,
  noticeMessage,
  showLoginHint,
  onSelectDate,
  onGenerateLatest,
  onRegenerateDate,
  onRetryLoad,
  onOpenTrace,
}: AiFupanViewProps) {
  const [copied, setCopied] = useState(false);
  const gateBadge = extractGateBadge(report?.summary);
  const isSelectedRunning = report?.status === "running";
  const showRunningBanner = Boolean(running || isSelectedRunning);
  const runningDate = running?.trade_date ?? report?.trade_date;

  const handleCopy = async () => {
    if (!report?.report_md) return;
    try {
      await navigator.clipboard.writeText(report.report_md);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="min-w-0 space-y-3">
      <section className="rounded-lg border px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <Sparkles size={16} className="text-primary" />
              <span className="text-sm font-semibold">AI 短线推荐 · 龙头接力复盘</span>
              <span className="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] font-medium text-primary ring-1 ring-primary/30">
                pi agent · k3.2-flash
              </span>
            </div>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">
              每个交易日盘后（18:35 批次）自动生成次日打板计划，只打沪深主板 10% 非 ST 龙头；情绪退潮或无 ≥80 分标的时给出空仓结论。
            </p>
          </div>
          <div className="flex items-center gap-2">
            {onOpenTrace ? (
              <button
                type="button"
                className="flex h-8 items-center rounded-md border px-2.5 text-xs font-medium text-muted-foreground hover:bg-muted/40 hover:text-foreground"
                onClick={() => onOpenTrace(report?.run_id)}
              >
                执行过程
              </button>
            ) : null}
            <button
              type="button"
              className="flex h-8 items-center gap-1.5 rounded-md bg-primary px-3 text-xs font-semibold text-primary-foreground hover:bg-primary/90 disabled:opacity-60"
              disabled={showRunningBanner || isGenerating}
              onClick={onGenerateLatest}
            >
              <Sparkles size={13} />
              立即生成最新复盘
            </button>
            {report ? (
              <button
                type="button"
                className="flex h-8 items-center gap-1 rounded-md border px-2.5 text-xs font-medium text-muted-foreground hover:bg-muted/40 hover:text-foreground disabled:opacity-60"
                disabled={showRunningBanner || isGenerating}
                title={`强制重新生成 ${report.trade_date} 的报告`}
                onClick={() => onRegenerateDate(report.trade_date)}
              >
                <RefreshCw size={12} />
                重跑此日
              </button>
            ) : null}
          </div>
        </div>
      </section>

      {showRunningBanner ? (
        <div
          data-testid="ai-fupan-running-banner"
          className="rounded-lg border border-primary/40 bg-primary/10 px-3.5 py-2.5 text-xs text-foreground"
        >
          <span className="font-semibold text-primary">AI 正在生成 {runningDate ?? "最新交易日"} 复盘报告…</span>
          <span className="ml-2 text-muted-foreground">
            模型需多轮拉取涨停池与候选深查，全程约 2～5 分钟；页面每 5 秒自动刷新，完成后自动展示。
          </span>
        </div>
      ) : null}

      {errorMessage ? (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-400">
          <div>{errorMessage}</div>
          {showLoginHint ? (
            <Link to="/login" className="mt-1.5 inline-block font-semibold text-primary underline">
              前往管理员登录后再重试 →
            </Link>
          ) : null}
        </div>
      ) : null}

      {noticeMessage ? (
        <div className="rounded-lg border bg-muted/40 px-3.5 py-2 text-xs text-muted-foreground">{noticeMessage}</div>
      ) : null}

      <section className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-4 py-2.5">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
          <span className="mr-1 text-xs text-muted-foreground">交易日报告：</span>
          {items.slice(0, 10).map((item) => {
            const active = selectedDate === item.trade_date;
            return (
              <button
                key={item.trade_date}
                type="button"
                className={cn(
                  "rounded border px-2 py-1 font-mono text-xs",
                  active
                    ? "border-primary bg-primary/15 font-semibold text-primary"
                    : "text-muted-foreground hover:bg-muted/40 hover:text-foreground",
                )}
                title={`${item.trade_date} 复盘（模型 ${item.model}）`}
                onClick={() => onSelectDate(item.trade_date)}
              >
                {item.trade_date.slice(5)}
              </button>
            );
          })}
          {!items.length && !isLoading ? (
            <span className="text-xs text-muted-foreground">暂无历史报告</span>
          ) : null}
        </div>
        <label className="flex items-center gap-2 text-xs text-muted-foreground">
          <span>指定日期</span>
          <input
            type="date"
            lang="zh-CN"
            aria-label="指定报告交易日"
            className="h-8 rounded border bg-background px-2 font-mono text-xs text-foreground"
            value={selectedDate ?? ""}
            onChange={(e) => {
              if (e.target.value) onSelectDate(e.target.value);
            }}
          />
        </label>
      </section>

      {isLoading ? (
        <div className="py-4"><LoadingState rows={6} /></div>
      ) : isError ? (
        <ErrorState message="AI 短线推荐报告加载失败" onRetry={onRetryLoad ?? (() => undefined)} />
      ) : report && report.status === "failed" ? (
        <section className="rounded-lg border border-red-500/40 bg-red-500/5 px-4 py-4">
          <div className="text-sm font-semibold text-red-400">{report.trade_date} 复盘生成失败</div>
          <p className="mt-1 break-all text-xs leading-5 text-muted-foreground">{report.error || "未知错误"}</p>
          <button
            type="button"
            className="mt-3 rounded-md bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground disabled:opacity-60"
            disabled={showRunningBanner || isGenerating}
            onClick={() => onRegenerateDate(report.trade_date)}
          >
            重试生成此日
          </button>
        </section>
      ) : report ? (
        <>
          <section className="rounded-lg border px-4 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-semibold">{report.trade_date} 短线推荐</span>
                {report.main_line ? (
                  <span
                    data-testid="ai-fupan-main-line-badge"
                    className="rounded bg-primary/10 px-2 py-0.5 text-xs font-semibold text-primary ring-1 ring-primary/30"
                  >
                    主线：{report.main_line}
                  </span>
                ) : null}
                {gateBadge ? (
                  <span className="rounded bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-500 ring-1 ring-amber-500/30">
                    {gateBadge}
                  </span>
                ) : null}
              </div>
              <div className="font-mono text-[11px] text-muted-foreground">
                {report.as_of ? `数据截至 ${report.as_of}` : null}
                {report.duration_seconds != null ? ` · 耗时 ${Math.round(report.duration_seconds)}s` : null}
                {report.model ? ` · ${report.model}` : null}
              </div>
            </div>
            {report.summary ? (
              <p className="mt-2 rounded-md bg-muted/40 px-3 py-2 text-xs leading-6 text-foreground/90">
                <span className="mr-1 font-semibold text-foreground">一句话结论：</span>
                {report.summary}
              </p>
            ) : null}

            {report.picks.length ? (
              <div className="mt-3 grid gap-3 lg:grid-cols-2">
                {report.picks.map((pick) => (
                  <div key={`${pick.kind}-${pick.code}`} className="flex flex-col rounded-lg border bg-muted/15 px-3.5 py-3">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span
                          className={cn(
                            "rounded px-1.5 py-0.5 text-[10px] font-semibold",
                            pick.kind.includes("替代")
                              ? "bg-muted text-muted-foreground"
                              : "bg-primary text-primary-foreground",
                          )}
                        >
                          {pick.kind}
                        </span>
                        <StockIdentityLink name={pick.name} vtSymbol={pick.vt_symbol} />
                      </div>
                      {pick.score != null ? (
                        <span className="font-mono text-sm font-semibold text-primary">{pick.score} 分</span>
                      ) : null}
                    </div>
                    <p className="mt-1.5 text-xs text-muted-foreground">{pick.role}</p>
                    <div className="mt-2.5 grid grid-cols-2 gap-2 border-t pt-2.5">
                      <div>
                        <div className="text-[11px] text-muted-foreground">明日打板价 B（涨停价）</div>
                        <div className="mt-0.5 font-mono text-base font-semibold text-rise">
                          {pick.limit_price != null ? `${pick.limit_price.toFixed(2)} 元` : "—"}
                        </div>
                      </div>
                      <div>
                        <div className="text-[11px] text-muted-foreground">建议 9:25 竞价区间</div>
                        <div className="mt-0.5 font-mono text-xs font-semibold text-foreground">
                          {pick.auction_range || "—"}
                        </div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="mt-3 rounded-md border border-dashed px-3 py-2.5 text-xs text-muted-foreground">
                本报告未列出入选打板标的（可能为明日空仓计划），详见下方完整复盘正文。
              </div>
            )}
          </section>

          <section className="rounded-lg border px-4 py-3">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-sm font-semibold">每日交易日报告全文</span>
              <button
                type="button"
                className="flex items-center gap-1 rounded border px-2 py-1 text-[11px] text-muted-foreground hover:bg-muted/40 hover:text-foreground"
                onClick={() => void handleCopy()}
              >
                {copied ? <Check size={12} /> : <Copy size={12} />}
                {copied ? "已复制" : "复制 Markdown"}
              </button>
            </div>
            <div className="min-w-0" data-testid="ai-fupan-markdown">
              <ReactMarkdown remarkPlugins={[remarkGfm]} components={MD_COMPONENTS}>
                {report.report_md}
              </ReactMarkdown>
            </div>
          </section>
        </>
      ) : showRunningBanner ? (
        <section className="rounded-lg border px-4 py-6" data-testid="ai-fupan-generating-placeholder">
          <div className="text-sm font-medium text-foreground">正在生成 {runningDate ?? selectedDate} 的复盘报告</div>
          <p className="mt-1 text-xs text-muted-foreground">报告写库后会自动替换此占位内容并展示推荐标的卡片与全文，无需手动刷新。</p>
          <div className="mt-4"><LoadingState rows={5} /></div>
        </section>
      ) : (
        <section className="rounded-lg border border-dashed px-4 py-10 text-center">
          <div className="text-sm font-medium text-foreground">
            {selectedDate ? `${selectedDate} 暂无已生成的 AI 复盘报告` : "尚未生成任何 AI 复盘报告"}
          </div>
          <p className="mx-auto mt-1 max-w-lg text-xs leading-5 text-muted-foreground">
            交易日盘后 18:35 自动生成当日报告（非交易日自动顺延到最近交易日）；也可点击上方「立即生成最新复盘」立即跑一次。
          </p>
        </section>
      )}
    </div>
  );
}

type AiSubView = "report" | "ledger" | "trace";

export function AiFupanPage() {
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const rawDate = searchParams.get("date");
  const dateParam = rawDate && /^\d{4}-\d{2}-\d{2}$/.test(rawDate) ? rawDate : null;
  const rawView = searchParams.get("view");
  const view: AiSubView = rawView === "ledger" || rawView === "trace" ? rawView : "report";
  const rawRun = searchParams.get("run");
  const runParam = rawRun && /^\d+$/.test(rawRun) ? Number(rawRun) : null;

  const [noticeMessage, setNoticeMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [showLoginHint, setShowLoginHint] = useState(false);

  const listQuery = useQuery({
    queryKey: ["shortTermAiList"],
    queryFn: () => fetchAiFupanList(90),
    refetchInterval: AI_FUPAN_POLL_INTERVAL_MS,
  });
  const running = listQuery.data?.running ?? null;
  const selectedDate = dateParam ?? listQuery.data?.latest?.trade_date ?? null;

  const detailQuery = useQuery({
    queryKey: ["shortTermAiReport", selectedDate],
    queryFn: () => fetchAiFupanReport(selectedDate!),
    enabled: Boolean(selectedDate) && view === "report",
    refetchInterval: (query) => {
      const status = query.state.data?.report?.status;
      return running || status === "running" ? AI_FUPAN_POLL_INTERVAL_MS : false;
    },
  });

  const ledgerQuery = useQuery({
    queryKey: ["shortTermAiLedger"],
    queryFn: () => fetchAiLedger(),
    enabled: view === "ledger",
    refetchInterval: running ? AI_FUPAN_POLL_INTERVAL_MS : 60_000,
  });

  const runsQuery = useQuery({
    queryKey: ["shortTermAiRuns"],
    queryFn: () => fetchAiRuns(30),
    enabled: view === "trace",
    refetchInterval: (query) =>
      query.state.data?.items.some((r) => r.status === "running") ? 5000 : 15_000,
  });
  const runItems = runsQuery.data?.items ?? [];
  const selectedRunId =
    runParam ?? (runItems.find((r) => r.status === "running")?.id ?? runItems[0]?.id ?? null);

  const runDetailQuery = useQuery({
    queryKey: ["shortTermAiRunDetail", selectedRunId],
    queryFn: () => fetchAiRunDetail(selectedRunId!),
    enabled: view === "trace" && selectedRunId != null,
    refetchInterval: (query) => (query.state.data?.run.status === "running" ? 4000 : false),
  });

  const patchParams = (mutate: (next: URLSearchParams) => void) => {
    const next = new URLSearchParams(searchParams);
    mutate(next);
    setSearchParams(next, { replace: false });
  };

  const selectSubView = (v: AiSubView) => {
    patchParams((next) => {
      if (v === "report") next.delete("view");
      else next.set("view", v);
      if (v !== "trace") next.delete("run");
    });
  };

  const openTrace = (runId?: number | null) => {
    patchParams((next) => {
      next.set("view", "trace");
      if (runId != null) next.set("run", String(runId));
      else next.delete("run");
    });
  };

  const selectDate = (d: string) => {
    patchParams((next) => {
      next.set("date", d);
    });
    setNoticeMessage(null);
  };

  const generateMutation = useMutation({
    mutationFn: ({ tradeDate, force }: { tradeDate: string | null; force: boolean }) =>
      generateAiFupanReport({ trade_date: tradeDate, force }),
    onSuccess: (res) => {
      setErrorMessage(null);
      setShowLoginHint(false);
      void queryClient.invalidateQueries({ queryKey: ["shortTermAiList"] });
      if (res.trade_date) {
        patchParams((next) => {
          next.set("date", res.trade_date);
          next.delete("view");
        });
      }
      if (!res.triggered) {
        setNoticeMessage(
          res.already_running
            ? `${res.trade_date} 的 AI 复盘正在生成中，完成后自动展示。`
            : `${res.trade_date} 的 AI 复盘报告已存在，已为你打开（如需重算请点「重跑此日」）。`,
        );
      } else {
        setNoticeMessage(null);
      }
    },
    onError: (err) => {
      setNoticeMessage(null);
      setErrorMessage(err instanceof Error ? err.message : "生成请求失败");
      setShowLoginHint(
        err instanceof ApiClientError && (err.status === 401 || err.status === 403),
      );
    },
  });

  const report: AiFupanReport | null =
    detailQuery.data && detailQuery.data.report
      ? detailQuery.data.report
      : !dateParam || dateParam === listQuery.data?.latest?.trade_date
        ? listQuery.data?.latest ?? null
        : null;

  const subTabs: { value: AiSubView; label: string; id: string }[] = [
    { value: "report", label: "推荐报告", id: "ai-view-report" },
    { value: "ledger", label: "历史交割单", id: "ai-view-ledger" },
    { value: "trace", label: "执行过程", id: "ai-view-trace" },
  ];

  return (
    <div className="min-w-0">
      <nav className="mb-3 flex h-10 items-end gap-5 border-b" role="tablist" aria-label="AI 短线推荐视图">
        {subTabs.map((t) => (
          <button
            key={t.value}
            id={t.id}
            type="button"
            role="tab"
            aria-selected={view === t.value}
            className={cn(
              "flex h-10 items-center border-b-2 text-xs",
              view === t.value
                ? "border-primary font-semibold text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
            onClick={() => selectSubView(t.value)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      {view === "report" ? (
        <AiFupanView
          items={listQuery.data?.items ?? []}
          selectedDate={selectedDate}
          report={report}
          running={running}
          isLoading={listQuery.isLoading || (Boolean(selectedDate) && detailQuery.isLoading && !report)}
          isError={listQuery.isError}
          isGenerating={generateMutation.isPending}
          errorMessage={errorMessage}
          noticeMessage={noticeMessage}
          showLoginHint={showLoginHint}
          onSelectDate={selectDate}
          onGenerateLatest={() => {
            setNoticeMessage(null);
            setErrorMessage(null);
            generateMutation.mutate({ tradeDate: null, force: false });
          }}
          onRegenerateDate={(d) => {
            setNoticeMessage(null);
            setErrorMessage(null);
            generateMutation.mutate({ tradeDate: d, force: true });
          }}
          onRetryLoad={() => {
            void listQuery.refetch();
            void detailQuery.refetch();
          }}
          onOpenTrace={openTrace}
        />
      ) : view === "ledger" ? (
        <AiFupanLedgerView payload={ledgerQuery.data} isLoading={ledgerQuery.isLoading} />
      ) : (
        <AiFupanTraceView
          runs={runItems}
          run={runDetailQuery.data?.run ?? runItems.find((r) => r.id === selectedRunId) ?? null}
          events={runDetailQuery.data?.events ?? []}
          isLoadingRuns={runsQuery.isLoading}
          isLoadingDetail={runDetailQuery.isLoading}
          onSelectRun={(id) => {
            patchParams((next) => {
              next.set("view", "trace");
              next.set("run", String(id));
            });
          }}
        />
      )}
    </div>
  );
}
