import { AlertTriangle, Brain, CheckCircle2, Loader2, MessageSquareText, Wrench } from "lucide-react";

import type { AiFupanRun, AiFupanRunEvent } from "@/api/shortTermAi";
import { LoadingState } from "@/components/LoadingState";
import { cn } from "@/lib/utils";

export function runStatusBadge(status: string): { label: string; className: string } {
  if (status === "running") return { label: "运行中", className: "bg-primary/15 text-primary" };
  if (status === "succeeded") return { label: "成功", className: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400" };
  if (status === "failed") return { label: "失败", className: "bg-red-500/15 text-red-500" };
  return { label: status, className: "bg-muted text-muted-foreground" };
}

function formatTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai" });
}

function sourceLabel(source: string): string {
  if (source === "job") return "定时批次";
  if (source === "schedule_reconcile") return "自动补跑";
  return "手动触发";
}

function EventItem({ ev }: { ev: AiFupanRunEvent }) {
  if (ev.kind === "status") {
    return (
      <div className="flex items-start gap-2 rounded bg-muted/40 px-3 py-1.5 text-xs text-muted-foreground">
        <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-primary" />
        <div className="min-w-0">
          <span className="font-medium text-foreground">{ev.title}</span>
          {ev.summary ? <span className="ml-2">{ev.summary}</span> : null}
        </div>
      </div>
    );
  }
  if (ev.kind === "error") {
    return (
      <div className="rounded-md border border-red-500/40 bg-red-500/10 px-3 py-2.5 text-xs text-red-500">
        <div className="flex items-center gap-1.5 font-semibold"><AlertTriangle size={13} />{ev.title}</div>
        {ev.summary ? <div className="mt-1">{ev.summary}</div> : null}
        {ev.detail ? <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded bg-background/60 p-2 text-[11px] text-foreground/90">{ev.detail}</pre> : null}
      </div>
    );
  }

  const Icon = ev.kind === "thinking" ? Brain : ev.kind === "tool" ? Wrench : MessageSquareText;
  const iconColor = ev.kind === "thinking" ? "text-amber-500" : ev.kind === "tool" ? (ev.is_error ? "text-red-500" : "text-primary") : "text-emerald-500";

  return (
    <details className={cn(
      "rounded-md border px-3 py-2",
      ev.is_error ? "border-red-500/40 bg-red-500/5" : "bg-muted/10",
    )}>
      <summary className="cursor-pointer select-none list-none">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-medium">
            <Icon size={14} className={cn("shrink-0", iconColor)} />
            <span>{ev.title}</span>
            {ev.is_error ? <span className="rounded bg-red-500/15 px-1 text-[10px] text-red-500">报错</span> : null}
          </div>
          {ev.kind === "tool" && ev.duration_ms != null ? (
            <span className="font-mono text-[11px] text-muted-foreground">{ev.duration_ms} ms</span>
          ) : null}
        </div>
        {ev.summary ? <div className="mt-1 line-clamp-2 break-all text-xs leading-5 text-muted-foreground">{ev.summary}</div> : null}
      </summary>
      <div className="mt-2 space-y-2 border-t pt-2">
        {ev.kind === "tool" && ev.args_json !== null ? (
          <div>
            <div className="mb-1 text-[11px] font-semibold text-muted-foreground">工具入参</div>
            <pre className="max-h-52 overflow-auto whitespace-pre-wrap rounded bg-muted/50 p-2 font-mono text-[11px] leading-4">
              {JSON.stringify(ev.args_json, null, 2)}
            </pre>
          </div>
        ) : null}
        {ev.detail ? (
          <div>
            <div className="mb-1 text-[11px] font-semibold text-muted-foreground">
              {ev.kind === "tool" ? "工具返回（前 6000 字符）" : ev.kind === "thinking" ? "思考过程" : "正文内容"}
            </div>
            <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded bg-muted/50 p-2 text-xs leading-5">{ev.detail}</pre>
          </div>
        ) : null}
      </div>
    </details>
  );
}

export function AiFupanTraceView({
  runs,
  run,
  events,
  isLoadingRuns,
  isLoadingDetail,
  onSelectRun,
}: {
  runs: AiFupanRun[];
  run: AiFupanRun | null;
  events: AiFupanRunEvent[];
  isLoadingRuns?: boolean;
  isLoadingDetail?: boolean;
  onSelectRun: (runId: number) => void;
}) {
  return (
    <div className="grid min-w-0 gap-3 lg:grid-cols-[260px_minmax(0,1fr)]">
      <section className="min-w-0 self-start rounded-lg border p-2.5">
        <div className="mb-2 flex items-center justify-between px-1">
          <span className="text-xs font-semibold">pi 运行记录</span>
          <span className="text-[11px] text-muted-foreground">{runs.length} 次</span>
        </div>
        {isLoadingRuns && !runs.length ? (
          <LoadingState rows={4} />
        ) : runs.length ? (
          <div className="flex gap-1.5 overflow-x-auto lg:flex-col lg:overflow-visible">
            {runs.map((r) => {
              const badge = runStatusBadge(r.status);
              const active = run?.id === r.id;
              return (
                <button
                  key={r.id}
                  type="button"
                  className={cn(
                    "min-w-[150px] shrink-0 rounded-md border px-2.5 py-2 text-left lg:min-w-0 lg:shrink",
                    active ? "border-primary bg-primary/10" : "hover:bg-muted/40",
                  )}
                  onClick={() => onSelectRun(r.id)}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-semibold">#{r.id} · {r.trade_date?.slice(5)}</span>
                    <span className={cn("rounded px-1.5 py-0.5 text-[10px] font-medium", badge.className)}>{badge.label}</span>
                  </div>
                  <div className="mt-1 flex items-center justify-between text-[11px] text-muted-foreground">
                    <span>{sourceLabel(r.source)}</span>
                    <span className="font-mono">{r.duration_seconds != null ? `${Math.round(r.duration_seconds)}s` : "计时中"}</span>
                  </div>
                </button>
              );
            })}
          </div>
        ) : (
          <p className="px-1 py-4 text-xs text-muted-foreground">暂无 pi 运行记录（新版本部署后触发一次复盘即产生轨迹）。</p>
        )}
      </section>

      <section className="min-w-0 space-y-3">
        {run ? (
          <>
            <div className="rounded-lg border px-4 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold">执行 #{run.id} · {run.trade_date}</span>
                  {run.status === "running" ? <Loader2 size={13} className="text-primary" /> : null}
                  <span className={cn("rounded px-1.5 py-0.5 text-[10px] font-medium", runStatusBadge(run.status).className)}>
                    {runStatusBadge(run.status).label}
                  </span>
                </div>
                <span className="text-[11px] text-muted-foreground">{sourceLabel(run.source)} · {run.model}</span>
              </div>
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-muted-foreground">
                <span>开始 {formatTime(run.started_at)}</span>
                <span>结束 {formatTime(run.finished_at)}</span>
                {run.duration_seconds != null ? <span>耗时 {run.duration_seconds}s</span> : null}
                {run.return_code != null ? <span>退出码 {run.return_code}</span> : null}
              </div>
              {run.usage ? (
                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-foreground/80">
                  <span>输入 token {run.usage.input ?? "—"}</span>
                  <span>缓存命中 {run.usage.cacheRead ?? 0}</span>
                  <span>输出 token {run.usage.output ?? "—"}</span>
                  <span>思考 token {run.usage.reasoning ?? 0}</span>
                  <span>工具调用 {run.usage.tool_calls ?? "—"} 次</span>
                </div>
              ) : null}
              {run.error ? (
                <div className="mt-2 rounded border border-red-500/40 bg-red-500/10 px-2.5 py-2 text-xs text-red-500">
                  {run.error}
                </div>
              ) : null}
              {run.work_dir ? (
                <div className="mt-2 break-all font-mono text-[10px] text-muted-foreground/80">原始日志目录：{run.work_dir}</div>
              ) : null}
            </div>

            {isLoadingDetail && !events.length ? (
              <div className="rounded-lg border px-4 py-4"><LoadingState rows={4} /></div>
            ) : events.length ? (
              <div className="space-y-2" data-testid="ai-fupan-trace-events">
                {events.map((ev) => <EventItem key={ev.id} ev={ev} />)}
              </div>
            ) : (
              <div className="rounded-lg border border-dashed px-4 py-8 text-center text-xs text-muted-foreground">
                该次运行尚未捕获到步骤事件（若刚启动请稍候几秒，正在实时写入）。
              </div>
            )}
          </>
        ) : (
          <div className="rounded-lg border border-dashed px-4 py-10 text-center text-xs text-muted-foreground">
            选择左侧任意一次运行查看 pi agent 的思考、工具调用入参/返回与异常详情。
          </div>
        )}
      </section>
    </div>
  );
}
