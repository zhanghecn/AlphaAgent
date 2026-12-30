import { apiClient } from "./client";

// ── AI 短线推荐（龙头接力打板复盘）API 契约 ──
// 对应后端 /api/short-term-ai/*，由 pi agent + k3.2-flash 盘后生成并落库。

export interface AiFupanPick {
  kind: string;
  name: string;
  code: string;
  vt_symbol: string;
  role: string;
  score: number | null;
  limit_price: number | null;
  auction_range: string;
  entry_mode?: string;
}

export interface AiFupanReportMeta {
  trade_date: string;
  status: string;
  run_id?: number | null;
  main_line?: string | null;
  source: string;
  model: string;
  attempts?: number;
  as_of: string | null;
  summary: string | null;
  picks: AiFupanPick[];
  duration_seconds: number | null;
  usage: Record<string, unknown> | null;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface AiFupanReport extends AiFupanReportMeta {
  report_md: string;
}

export interface AiFupanListPayload {
  items: AiFupanReportMeta[];
  running: AiFupanReportMeta | null;
  latest: AiFupanReport | null;
}

export interface AiFupanGenerateResult {
  trade_date: string;
  status: string;
  already_running: boolean;
  triggered: boolean;
}

export function fetchAiFupanList(limit = 90): Promise<AiFupanListPayload> {
  return apiClient.get<AiFupanListPayload>(`/short-term-ai/reports?limit=${limit}`);
}

export function fetchAiFupanReport(tradeDate: string): Promise<{ report: AiFupanReport | null }> {
  return apiClient.get<{ report: AiFupanReport | null }>(
    `/short-term-ai/reports/${encodeURIComponent(tradeDate)}`,
  );
}

export function generateAiFupanReport(body: {
  trade_date?: string | null;
  force?: boolean;
}): Promise<AiFupanGenerateResult> {
  return apiClient.post<AiFupanGenerateResult>("/short-term-ai/reports/generate", body);
}

// ── 历史交割单 ──
export interface AiLedgerItem {
  d_date: string;
  buy_date?: string | null;
  board_type?: string;
  board_label?: string;
  d_lbc?: number;
  vt_symbol: string;
  code: string;
  name: string;
  kind: string;
  main_line?: string | null;
  score: number | null;
  role: string | null;
  limit_price: number;
  d_close: number | null;
  auction_range: string | null;
  auction_low: number | null;
  auction_high: number | null;
  entry_mode?: string;
  t_date: string | null;
  t_open: number | null;
  t_open_pct: number | null;
  t_high?: number | null;
  t_high_pct?: number | null;
  t_low?: number | null;
  t_low_pct?: number | null;
  t_close?: number | null;
  t_close_pct: number | null;
  t_touched: boolean | null;
  t_sealed: boolean | null;
  entry_date: string | null;
  entry_price: number | null;
  hold_days?: number | null;
  exit_reason?: string | null;
  exit_date: string | null;
  exit_price: number | null;
  ret_pct: number | null;
  t1_max_pct?: number | null;
  t1_close_pct?: number | null;
  status: "pending" | "not_filled" | "holding" | "closed" | string;
  status_label: string;
  reason: string;
}

export interface AiLedgerSummary {
  total: number;
  closed_count: number;
  not_filled_count: number;
  holding_count: number;
  pending_count: number;
  win_rate: number | null;
  avg_ret: number | null;
  sum_ret: number | null;
  max_ret: number | null;
  min_ret: number | null;
  avg_t1_max_pct?: number | null;
}

export type AiLedgerRule = "strict" | "touch";
export type AiLedgerSell = "e3" | "open";

export interface AiLedgerPayload {
  rule_note: string;
  rule?: AiLedgerRule;
  summary: AiLedgerSummary;
  main_summary: AiLedgerSummary;
  structure_summary?: Record<string, AiLedgerSummary | undefined>;
  items: AiLedgerItem[];
}

export function fetchAiLedger(): Promise<AiLedgerPayload> {
  return apiClient.get<AiLedgerPayload>("/short-term-ai/ledger?limit_days=120&rule=strict&sell=e3");
}

// ── pi agent 执行过程轨迹 ──
export interface AiFupanRun {
  id: number;
  trade_date: string | null;
  status: "running" | "succeeded" | "failed" | string;
  source: string;
  model: string;
  return_code: number | null;
  duration_seconds: number | null;
  usage: Record<string, number | string | undefined> | null;
  error: string | null;
  work_dir: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface AiFupanRunEvent {
  id: number;
  kind: "thinking" | "tool" | "text" | "status" | "error" | string;
  title: string;
  summary: string | null;
  detail: string | null;
  tool_name: string | null;
  args_json: Record<string, unknown> | null;
  duration_ms: number | null;
  is_error: boolean;
  created_at: string | null;
}

export function fetchAiRuns(limit = 30): Promise<{ items: AiFupanRun[] }> {
  return apiClient.get<{ items: AiFupanRun[] }>(`/short-term-ai/runs?limit=${limit}`);
}

export function fetchAiRunDetail(runId: number): Promise<{ run: AiFupanRun; events: AiFupanRunEvent[] }> {
  return apiClient.get<{ run: AiFupanRun; events: AiFupanRunEvent[] }>(`/short-term-ai/runs/${runId}`);
}
