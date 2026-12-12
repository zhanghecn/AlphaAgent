import { apiClient } from "./client";

// ── 高位接力打板(二接三/三接四/高位奇兵)产品线 API 契约 ──
// 策略口径以后端 high_relay/contracts.py 与 /rules 契约为唯一事实源。
// 买点 = 9:25全部合规候选先按今开选前二,盘中严格突破+9%才买(跳空按开盘价);
// 未触发名额留现金不递补;今开≥9.5%顶格不命中(正常开盘口径)。
// 池 = 昨日2/3连板及高位奇兵梯队(雷达);强市八条+弱市K系按月切组,通用组=K5+B1·转温+奇兵S1/S3。

export type HprPoint =
  | "A1" | "A2" | "B1" | "B2" | "C1"
  | "A3" | "B3" | "C2" | "C3" | "—";   // v6.0:A=阳/B=阴/C=中性(字母跨板位统一,E退休);v6.11:C3一字换手拆自C2
export type HprWeakPoint = "K2" | "K4" | "K5" | "K9" | "K3" | "K10";   // 弱市组(v7.0;v7.7 K7退役;v7.30 K10新增)
export type HprSpecialPoint = "S1" | "S3";   // 通用组·奇兵:S1双三换手/S3三高低换手,跨行情常开,不参加月组投票
export type HprAnyPoint = HprPoint | HprWeakPoint | HprSpecialPoint;
/** 常规为二接三/三接四阴阳组;高位奇兵也可使用数字组名 */
export type HprGroup4 = string;
export type HprDynGroup = "weak" | "strong" | "both";

export type HprStatus =
  | "watching" | "sealed_watch" | "entered" | "holding" | "pending_exit" | "closed"
  | "skipped_auction" | "skipped_gap" | "late_touch" | "no_trigger" | "skipped_priority"
  | "skipped_holding" | "skipped_later" | "skipped_timing"
  | "not_selected" | "skipped_sole_only" | "skipped_capital";

/** 口诀候选分支(实时候选2026-10-14):子项级——A1 有低开等强开/平开等温开两档,
 * 链重叠票(C2×A3·B3)/跨组(K2/K5)按竞价窗各走各条;首条=定型归属 */
export interface HprSchemeCandidate {
  no: HprAnyPoint;
  sub: string | null;
  name: string;
  today: [number, number];
  /** 严格下界(如 B2 今开 -3.5 本身也排除);普通窗口为空 */
  today_min_exclusive?: number | null;
  buy: "触板打" | "低吸";
}

export interface HprLiveEntry {
  vt_symbol: string;
  name: string | null;
  group4: HprGroup4;
  n_board: number | null;
  point: HprAnyPoint;
  level: "A" | "B" | "—";
  actionable: boolean;
  avoid_static: string | null;
  /** 动态竞价窗;todayx 前缀表示严格下界,多个窗口用逗号分隔 */
  auction_gate: string | null;
  /** 出手条件人话(今天开多少+怎么买;多分支链重叠票为条件表;point="—"为 null) */
  action_hint: string | null;
  /** 出手今开窗列表(全部候选分支窗;无窗为空数组) */
  today_window: [number, number][];
  /** 强市组全部候选分支(2026-10-14:方案点可能不止一个,显示到子项;空数组=无命中) */
  candidates: HprSchemeCandidate[];
  /** 弱市组候选(v7.1 动态口诀组):K系链级命中,当前组=weak/both 才出手 */
  weak_point: HprWeakPoint | "—";
  weak_label: string | null;
  weak_hint: string | null;
  weak_windows: [number, number][];
  /** 弱市组全部候选分支(2026-10-14;K5=通用组常开) */
  weak_candidates: HprSchemeCandidate[];
  b3_turn: number | null;
  /** 动态组标注(v7.1,后端 get_live 下发):strong/weak_active=该组当前启用且命中;
   *  active=出手资格(启用组任一命中);paused_label=命中但所属组未启用(灰显) */
  strong_active?: boolean;
  weak_active?: boolean;
  active?: boolean;
  paused_label?: string | null;
  prev_close: number | null;
  limit_price: number | null;
  foundation_yang: boolean | null;
  foundation_chg: number | null;
  dist_h60: number | null;
  ma_state: string | null;
  dist_ma10: number | null;
  prior_height: number | null;
  prev_wave60: number | null;
  prev_wave120: number | null;
  chain: string | null;
  b1_open: number | null;
  b2_open: number | null;
  b1_turn: number | null;
  b2_turn: number | null;
  turn_grad: number | null;
  status: HprStatus;
  auction_pct: number | null;
  opened: boolean | null;
  touched_at: string | null;
  entry_price: number | null;
  weight?: number | null;        // 9:25前二既定仓位;未触发名额留现金
  entry_time: string | null;
  last_price: number | null;
  change_pct: number | null;
  sealed: boolean | null;
  streak_h: number | null;
  exit_date: string | null;
  exit_price: number | null;
  exit_reason:
    | "break_day_close" | "next_close_fail" | "break_close" | "max_hold_close"
    | "d2_deep_open_sell" | "limit_down_defer" | "limit_down_locked"
    | "weak_open_auction" | "intraday_break"
    | null;
  ret_pct: number | null;
  /** S3 奇兵·三高低换手:T-1恰好3只三板及以上,选一板换手最低者 */
  triple_candidate?: boolean;
  /** S1 奇兵·双三换手:恰好两只三板时的己方/对手一板换手与0~4窗 */
  pair_candidate?: boolean;
  pair_gate?: "today_0_4" | null;
  pair_other_vt_symbol?: string | null;
  pair_other_b1_turn?: number | null;
  pair_b1_turn?: number | null;
}

export interface HprLivePayload {
  status: "ok";
  trade_date: string;
  stale: boolean;
  session_stage:
    | "preopen" | "auction" | "first_window" | "morning" | "lunch" | "afternoon" | "closed";
  rules_version: string;
  /** 当前启用口诀组(v7.1:出手资格按组过滤;asof=数据截止月) */
  dyn_group: { group: HprDynGroup; asof: string | null; label: string; always_on?: string[] } | null;
  counts: {
    pool: number;
    actionable: number;
    /** 当前组出手数(启用组命中;未启用组命中只展示) */
    active?: number;
    signals: number;
    by_group: Record<string, number>;
    by_point: Record<string, number>;
    by_weak_point?: Record<string, number>;
    by_special_point?: Record<string, number>;
    by_status: Record<string, number>;
  };
  /** 昨日主板非ST涨停家数(信息项) */
  mkt_lim_tm1: number | null;
  group4_labels: Record<HprGroup4, string>;
  point_labels: Record<string, string>;
  point_levels: Record<string, "A" | "B">;
  last_scan: { finished_at: string | null; status: string; message: string | null } | null;
  /** v7.36 在持仓位+盘中提示(sell_alert: weak_open_auction=8板以上偏弱开竞价卖 /
   *  intraday_break=6板以上非深开盘中破昨收-8%立马卖;boards=持仓连板高度) */
  holdings?: HprHolding[];
  entries: HprLiveEntry[];
}

export interface HprHolding {
  vt_symbol: string;
  name: string | null;
  point: string | null;
  entry_date: string;
  entry_price: number | null;
  streak_h: number | null;
  boards: number;
  sealed: boolean | null;
  last_price: number | null;
  change_pct: number | null;
  sell_alert: "weak_open_auction" | "intraday_break" | null;
  sell_alert_at: string | null;
}

export interface HprStats {
  n: number;
  seal?: number;
  avg_pct?: number | null;
  win?: number | null;
  bw_pct?: number | null;
  bw_median?: number | null;
  bw_win?: number | null;
  e3_pct?: number | null;
  e3_win?: number | null;
}

export interface HprAnchorStats {
  n: number;
  bw_pct: number;
  bw_win: number;
}

export interface HprAnchorCheck {
  n_diff: number;
  bw_diff: number;
  win_diff: number;
  pass: boolean;
}

export interface HprCaseGate {
  name: string;
  date: string;
  expect: string;
  actual_points: string[];
  pass: boolean;
  note: string;
}

export interface HprYearlyTotal {
  year: string;
  n: number;
  avg_pct: number | null;
  sum_pct: number;
  compound_pct: number | null;
}

export interface HprExecSubset {
  name: string;
  n: number;
  e0_win: number | null;
  e0_pct: number | null;
  e3_pct: number | null;
  e3_win: number | null;
  e3_worst: number | null;
  yearly: { year: string; n: number; e3_pct: number }[];
}

export interface HprBacktestReport {
  rules_version: string;
  generated_at: string;
  coverage: { from: string; to: string; months: number };
  caliber: string;
  group4_labels: Record<HprGroup4, string>;
  point_labels: Record<string, string>;
  point_levels: Record<string, "A" | "B">;
  /** key = 五点 + "A级" + "all" + "miss" */
  summary: Record<string, HprStats>;
  yearly: Record<string, ({ year: string } & HprStats)[]>;
  monthly: Record<string, ({ month: string } & HprStats)[]>;
  curves: Record<string, { date: string; cum_pct: number }[]>;
  yearly_totals: HprYearlyTotal[];
  execution: { caliber: string; subsets: HprExecSubset[] };
  anchors: Record<string, HprAnchorStats>;
  anchor_tolerances: Record<string, number>;
  anchor_check: Record<string, HprAnchorCheck | string>;
  case_gates: HprCaseGate[];
  avoid_stats: Record<string, { hit_n: number; avoid_n: number }>;
  radar: Record<string, { trigger_n: number; hit_n: number }>;
  /** v7.2 弱市时代段(2020-22)K系分条成绩,含 all 合计——回测卡主数字 */
  weak_era_by_point?: Record<string, HprStats>;
  /** v7.2 弱市时代段(2020-22)分年成绩 */
  weak_era_yearly?: ({ year: string } & HprStats)[];
  /** v7.3 动态组实盘口径(按月自动切换启用组)分年成绩 */
  dyn_sim_yearly?: ({ year: string } & HprStats)[];
  /** v7.4 动态组实盘口径的一年的成绩(2020起七年,含复利/相加列) */
  dyn_sim_totals?: HprYearlyTotal[];
  /** 旧版仅同票去重的回归审计基准,不另作产品卡 */
  dyn_legacy_totals?: HprYearlyTotal[];
  /** 同一首触账户下不含奇兵的审计基准,不另作一套产品收益 */
  dyn_without_qibing_yearly?: ({ year: string } & HprStats)[];
  dyn_without_qibing_totals?: HprYearlyTotal[];
  /** v7.3 两组全开对照(14条都打,全时段)分年成绩 */
  dyn_open_yearly?: ({ year: string } & HprStats)[];
  /** v7.5 动态组实盘口径分条分年(key=出手编号;月度另含 all=全部出手) */
  dyn_point_yearly?: Record<string, ({ year: string } & HprStats)[]>;
  dyn_point_monthly?: Record<string, ({ month: string } & HprStats)[]>;
  dyn_point_totals?: Record<string, HprStats>;
  /** v7.5 未启用时代参考层(全量命中)——实盘无成交的格子灰字显示 */
  ref_point_yearly?: Record<string, ({ year: string } & HprStats)[]>;
  execution_coverage?: {
    mode: "basket_top2_all_release";
    candidate_n: number;
    selected_trades: number;
    selected_days: number;
    max_per_day: number;
    skipped_capital: number;
    skipped_sole_only: number;
    not_selected: number;
    touch_from: string | null;
    touch_to: string | null;
    note: string;
  };
  built_at?: string | null;
}

export interface HprRebuildStatus {
  status: "idle" | "queued" | "running" | "done" | "failed";
  stage?: string;
  source?: string;
  rules_version?: string;
  requested_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  message?: string | null;
  error?: string | null;
  metrics?: Record<string, unknown>;
  already_running?: boolean;
  run_id?: number;
}

export interface HprBacktestPayload {
  status: "ok" | "unavailable";
  message?: string;
  is_backtest?: boolean;
  report?: HprBacktestReport;
  rebuild: HprRebuildStatus;
}

export interface HprLedgerTrade {
  vt_symbol: string;
  name: string;
  /** 动态组+通用组+奇兵共用同日首触规则的实际出手点 */
  point: HprAnyPoint;
  level: "A" | "B" | "—";
  group4: HprGroup4;
  entry_price: number | null;
  auction_pct: number | null;
  sealed: boolean;
  streak_h: number;
  exit_date: string | null;
  exit_price: number | null;
  exit_reason:
    | "break_day_close" | "next_close_fail" | "break_close" | "max_hold_close"
    | "d2_deep_open_sell" | "limit_down_defer" | "limit_down_locked"
    | "weak_open_auction" | "intraday_break"
    | null;
  /** E3 收益(产品卖出纪律,与规则说明一致) */
  ret_pct: number | null;
  /** v7.43 日篮权重:1(单票满仓)或 0.5(前二等权) */
  weight?: number | null;
  /** 日篮贡献 = 仓位 × E3%;同一天各票相加=日篮收益 */
  weighted_ret_pct?: number | null;
  /** 首触板15分钟K周期末刻(仅参考,不再参与成交判定) */
  touch: string | null;
  /** 未成交行(v7.46 仓位占用/同票重叠):行保留展示、weight=null、不进收益汇总 */
  overlap?: boolean;
}

export interface HprLedgerDay {
  trade_date: string;
  count: number;
  days?: number;
  win: number;
  avg_ret_pct: number | null;
  trades: HprLedgerTrade[];
}

export interface HprLedgerMonth {
  month: string;
  count: number;
  days?: number;
  win_rate: number | null;
  avg_ret_pct: number | null;
  total_ret_pct: number;
}

export interface HprLedgerPayload {
  status: "ok" | "unavailable";
  is_backtest?: boolean;
  coverage?: HprBacktestReport["coverage"];
  caliber?: string;
  month?: string | null;
  months?: HprLedgerMonth[];
  ledger_days: HprLedgerDay[];
}

export interface HprRuleItem {
  no: number | string;   // 机制组=数字序号;口诀卡组=方案点编号(A1/C2…)
  rule: string;
  evidence: string;
}

export interface HprRuleGroup {
  group: "pool" | "A" | "B" | "C" | "E" | HprPoint | "avoid" | "time" | "buy" | "sell";
  title: string;
  items: HprRuleItem[];
}

// 速查表行(后端 contracts.CHEAT_ROWS/WEAK_CHEAT_ROWS 单一事实源;多分支口诀拆子项一行支)
export interface HprCheatRow {
  no: HprAnyPoint;
  sub?: string;      // 子项名(A1 低开等强开/B1 转温/C2 二板一字…;单分支口诀无)
  name: string;      // 行名=子项全名(A1 双平贴零·低开等强开)
  yang: string;      // 组=阴阳+板位(阳·打3板)
  b1: string;
  b2: string;
  b3: string;
  today: string;
  ground?: string;   // 地基腿条件(姿态/前10日/锚点/先手小阳;主人2026-10-05定名ground)
  stat: string;      // 成绩(E3口径)
}

export interface HprRulesPayload {
  rules_version: string;
  group4_labels: Record<HprGroup4, string>;
  point_labels: Record<string, string>;
  point_levels: Record<string, "A" | "B">;
  point_desc: Record<string, string>;
  point_names: Record<string, string>;   // A1→双平贴零(纯口诀名,规则页卡片标题用)
  point_psycho: Record<string, string>;  // A1→主力心理解读(规则页口诀卡用)
  point_stats: Record<string, string>;   // A1→"16笔·胜69%·均+12.0"成绩速览(E3口径)
  point_boards: Record<string, string>;  // A1→"打3板"板位归属
  rules: HprRuleGroup[];
  cheat_rows: HprCheatRow[];             // 速查表(规则页主表;答题讲解卡取命中行)
  weak_cheat_rows: HprCheatRow[];        // 弱市组K系速查表(v7.2 起规则页并列渲染)
  weak_point_boards: Record<string, string>;  // K2→打4板(K系板位归属)
  dyn_group_window: number;                   // 动态组滚动窗宽月数(v7.15=9,机制区算法说明用)
  dyn_always_on: string[];                    // 通用组常开清单(K5+B1·转温+奇兵)
  common_cheat_rows: HprCheatRow[];           // 通用组普通常开口诀
  special_cheat_rows?: HprCheatRow[];          // 通用组·奇兵(S1 双三换手/S3 三高低换手)
  falsified_rules: string[];
  risk_notes: string[];
  ths_pool_conditions: Record<string, string>;
  ths_pool_note: string;
  intraday_playbook: string[];
  anchors: Record<string, HprAnchorStats>;
  anchor_tolerances: Record<string, number>;
  case_gates: Omit<HprCaseGate, "actual_points" | "pass">[];
  pose_cases?: import("@/features/highRelay/PoseCaseChart").HprPoseCase[]; // 地基姿态案例K线窗(v6.10,随物化出)
}

export function fetchHprLive(date?: string) {
  const query = date ? `?date=${encodeURIComponent(date)}` : "";
  return apiClient.get<HprLivePayload>(`/high-relay/live${query}`);
}

// ── 动态口诀组(v7.0:「近一年哪组口诀赚得多就用哪组」,规则页「获取最新口诀」) ──
export interface HprKoujueGroupStats {
  n: number;
  avg: number | null;
  win: number | null;
  label: string;                     // 弱市组/强市组
  rows: (HprCheatRow & { dyn_stat: string })[];   // 速查表行+近窗动态成绩(B1按分支,其他多分支按编号汇总)
}

export interface HprKoujueCommonGroup {
  label: string;
  rows: HprKoujueGroupStats["rows"];
}

export interface HprKoujueHealth {
  no: string;
  sub?: string | null;             // 分支级通用组:B1 转温/续强分别体检
  name: string;
  group: "weak" | "strong" | "common";
  n24: number;                        // 近24月笔数(0=形态未出现)
  win24: number | null;
  avg24: number | null;
  avg_all: number | null;             // 全时段均值(衰退对照基准)
  status: "green" | "amber" | "red" | "idle";
}

export interface HprKoujueCurrent {
  status: "ok" | "unavailable";
  rules_version: string;
  window_months: number;
  asof: string;                      // 数据截止月(YYYY-MM)
  current_group: "weak" | "strong" | "both";
  always_on: string[];                // 通用组整点/分支(K5+B1·转温:不论当月组都可出手)
  groups: { common: HprKoujueCommonGroup; weak: HprKoujueGroupStats; strong: HprKoujueGroupStats };
  current_rows: (HprCheatRow & { dyn_stat: string })[];
  switch_history: { month: string; from: string; to: string }[];
  health: HprKoujueHealth[];         // v7.13 口诀近况(红黄绿体检, 异常优先展示)
  caliber: string;
  reason?: string;
}

export function fetchHprKoujueCurrent() {
  return apiClient.get<HprKoujueCurrent>("/high-relay/koujue/current");
}

// ── 规则页「点口诀看历史票」(v7.24):回测物化 koujue_trades 的逐笔下钻 ──
// 每次重建回测由事件表动态重算,不是静态清单;双命中股票在弱/强两组各出一行,
// tk=该口诀当月是否被动态组采用,tk=false 为未启用时代的参考命中。
export interface HprKoujueTrade {
  d: string;                 // 买入日
  m: string;                 // 月(YYYY-MM)
  code: string;
  name: string;
  g: "weak" | "strong";
  p: HprAnyPoint;
  s: string;                 // 子项;空=该编号整条
  g4: HprGroup4;
  n: number;                 // 昨日连板数(2/3)
  ep: number | null;         // 买入价
  ap: number | null;         // 今开%
  sealed: boolean;
  hold: number;              // 持有板数
  xd: string | null;         // 卖出日
  xp: number | null;         // 卖出价
  xr: string | null;         // 卖出原因
  r: number | null;          // E3 收益%
  ov: boolean;               // 同票持仓占用或同日让位(真实未成交)
  st: HprDynGroup;           // 当月动态组状态
  tk: boolean;               // 该口诀是否实际成交
  tp: HprAnyPoint | null;    // 实际成交口诀(双命中时可能不是本行)
  skip?: "skipped_holding" | "skipped_later" | "skipped_timing" | null;
  b1o: number | null;        // 一板开盘%
  b2o: number | null;        // 二板开盘%
  b3o: number | null;        // 三板开盘%
  b1t: number | null;        // 一板换手%
  b2t: number | null;        // 二板换手%
  b3t: number | null;        // 三板换手%
  fc: number | null;         // 地基日涨跌%
  fp: string | null;         // 地基姿态
  dh: number | null;         // 距60日新高%
  ch: string | null;         // 板型链
}

export interface HprKoujueTradesPayload {
  status: "ok" | "unavailable";
  rules_version: string;
  built_at?: string | null;
  point?: string;
  sub?: string | null;
  count?: number;
  trades?: HprKoujueTrade[];
  reason?: string;
}

export function fetchHprKoujueTrades(point: string, sub?: string) {
  const params = new URLSearchParams({ point });
  if (sub) params.set("sub", sub);
  return apiClient.get<HprKoujueTradesPayload>(
    `/high-relay/koujue/trades?${params.toString()}`,
  );
}

export function fetchHprLiveDates() {
  return apiClient.get<{ dates: string[] }>("/high-relay/live/dates");
}

// 池哨兵(11-04 事故产物):19 点后仍无次日池时 status=alert+原因,页面顶红条
export interface HprPoolAlert {
  status: "ok" | "alert";
  checked_at?: string;
  next_pool_date?: string;
  detail?: string;
  message?: string;
  batch_status?: string;
  reasons?: string[];
}

export function fetchHprPoolAlert() {
  return apiClient.get<HprPoolAlert>("/high-relay/pool-alert");
}

export function fetchHprBacktest() {
  return apiClient.get<HprBacktestPayload>("/high-relay/backtest");
}

export function rebuildHprBacktest() {
  return apiClient.post<HprRebuildStatus>("/high-relay/backtest/rebuild");
}

export function fetchHprBacktestStatus() {
  return apiClient.get<HprRebuildStatus>("/high-relay/backtest/status");
}

export function fetchHprLedger(month?: string) {
  const query = month ? `?month=${encodeURIComponent(month)}` : "";
  return apiClient.get<HprLedgerPayload>(`/high-relay/ledger${query}`);
}

export function fetchHprRules() {
  return apiClient.get<HprRulesPayload>("/high-relay/rules");
}

// ── 情绪(交割单日头/口诀历史票买入日下钻):该交易日二接三、三接四及以上
// (昨日收盘≥2连板)主板非ST票的竞价与全天结果,按需从日线现算,口径与池/回测同源。
export type HprOpenBucket = "cap" | "high" | "flat" | "low" | "deep";

export interface HprSentimentEntry {
  vt_symbol: string;
  name: string;
  n_board: number;            // 昨日连板数(2=二接三,3=三接四,4+=更高位)
  prev_close: number | null;
  limit_price: number | null; // 今日涨停价
  open_price: number | null;
  auction_pct: number | null; // 竞价=今开÷昨收-1(与交割单竞价列同一数字)
  open_bucket: HprOpenBucket | null;
  cap_open: boolean | null;   // 开盘即涨停价(一字/顶格开)
  high_pct: number | null;
  low_pct: number | null;
  close_pct: number | null;
  touched: boolean | null;    // 盘中触及涨停价
  sealed: boolean | null;     // 收盘涨停(晋级)
  one_word: boolean | null;   // 全天一字
  streak_today: number;       // 封板则为晋级后的连板数,否则 0
  turnover_rate: number | null;
  suspended: boolean;         // 当日无日线(停牌或未入库)
  /** 收益(E3):今开<9.5%且严格突破+9%时按首个可报价买入(跳空按开盘价)、按产品卖出纪律退出;
   *  顶格/未突破+9%=不买(null);封板/炸板/断板仍按涨停价判定;数据尾部未走完=e3_unfinished */
  e3_ret_pct: number | null;
  e3_exit_date: string | null;
  e3_exit_reason: string | null;
  e3_unfinished: boolean;
}

export interface HprSentimentSummary {
  n: number;
  n2: number;
  n3: number;
  n4p: number;
  suspended: number;
  avg_auction_pct: number | null;
  median_auction_pct: number | null;
  avg_close_pct: number | null;
  open_buckets: Record<HprOpenBucket, number>;
  sealed: number;   // 封板晋级
  broken: number;   // 炸板(触板未封)
  failed: number;   // 断板(全天未触板)
  max_board: number;          // 今日封板封到的最高连板数(0=梯队无一封板)
  prev_top_board: number;     // 昨日梯队的最高连板数(对照看空间高度升降)
  mkt_lim_prev: number;  // 昨日主板非ST涨停家数
  e3_n: number;               // 可买且已完结的票数
  e3_avg_pct: number | null;  // 均收益(E3):只计已完结
  e3_win: number;             // 其中收益>0 的票数
  e3_unfinished: number;      // 持有中(数据尾部未走完)的票数
}

export interface HprSentimentPayload {
  status: "ok" | "unavailable";
  trade_date: string;
  prev_date?: string;
  caliber?: string;
  summary?: HprSentimentSummary;
  entries?: HprSentimentEntry[];
  reason?: string;
}

export function fetchHprSentiment(date: string) {
  return apiClient.get<HprSentimentPayload>(
    `/high-relay/sentiment?date=${encodeURIComponent(date)}`,
  );
}

// 月度情绪条(交割单月份联动):当月每个交易日的梯队摘要,不含逐票;整月一次算,与单日口径一致。
export interface HprSentimentDay {
  trade_date: string;
  prev_date: string;
  summary: HprSentimentSummary;
}

export interface HprSentimentMonthPayload {
  status: "ok" | "unavailable";
  month?: string;
  caliber?: string;
  days?: HprSentimentDay[];
  reason?: string;
}

export function fetchHprSentimentMonth(month: string) {
  return apiClient.get<HprSentimentMonthPayload>(
    `/high-relay/sentiment/month?month=${encodeURIComponent(month)}`,
  );
}

// ── 答题训练题库(hpr-quiz):回测事件逐题物化,按月下发,前端本地判分 ──
// 题库随回测重建整表刷新,版本串 hpr-v4.0·qN 进 localStorage key(版本变→旧进度作废)。
// 事件范围含顶格票(今开≥9.5,月内置后,练「顶格不打」);收益=E3卖出纪律口径;K线未复权。

export interface HprQuizBar {
  d: string;  // YYYY-MM-DD
  o: number;
  h: number;
  l: number;
  c: number;
  v: number;
}

export interface HprQuizMonthSummary {
  month: string;
  total: number;
  buy_count: number;     // 命中口诀(该买)题数
  reject_count: number;  // 未命中(该拒)题数
}

export interface HprQuizOverviewPayload {
  status: "ok" | "unavailable";
  rules_version?: string;
  total?: number;
  years?: { year: string; months: HprQuizMonthSummary[]; dyn_states?: string[] }[];
}

export interface HprQuizDisplay {
  board_label: string;          // 打3板/打4板
  b1_open: number | null;       // 一板开盘%
  b2_open: number | null;       // 二板开盘%
  b3_open: number | null;       // 三板开盘%(三接四)
  b2_turn: number | null;       // 二板换手率
  b3_turn: number | null;       // 三板换手率(三接四)
  pre20_pct: number | null;     // 首板前20日涨幅(半山腰判定)
  pre10_pct: number | null;     // 首板前10日涨幅(A2近端透支判定)
  b1_f_turn_ratio?: number | null; // 一板换手/地基日换手(A2 v7.23)
  dist_ma10?: number | null;    // 地基收盘距十日线%(v7.19 A2站线腿,≥0=站上十日线)
  foundation_chg: number | null; // 地基日涨幅%(判定同源单源下发,q32;C2「涨1~3%×三板<7」腿)
  foundation_pose: string | null; // 地基K线姿态(v6.10弱票腿B2/B3判定:站线上/骑线/贴线/掉线下)
  foundation_ma20: number | null; // 地基日收盘距20日线%(v6.10起仅参考)
  anchor_pos: number | null;      // 地基日收盘距前期涨停高点%(v6.8 C2锚点腿:贴着-2~0/超5%不碰)
  anchor_pose?: string | null;    // 锚腿姿态(v7.29 判定同源):贴板/超板/离板/无前板(无前板=这条免看)
  auction_pct: number;          // 今开%(决策日竞价)
  prev_close: number;
  limit_price: number | null;   // 涨停价(打板买入价)
  decision_open: number;        // 决策日开盘价(今开十字bar用)
  day_high_pct: number;         // 决策日盘中最高涨幅%(第二决策信息:冲到9%快触板才决定打不打)
  chain: string | null;         // 板型链 实体→一字
  // 弱市组题判定格(v7.1,仅2020-22题下发;题面可判原则):K4一板换手腿/
  // K5前波命根/K3距新高贴顶腿
  b1_turn?: number | null;
  prev_wave60?: number | null;
  dist_h60?: number | null;
}

export interface HprQuizAnswer {
  point: HprAnyPoint;           // —=不该买;2020-22题=K系编号(弱市组),2023+题=强市组编号
  should_buy: boolean;
  ret_pct: number | null;       // E3收益%(判分用)
  buy_price: number | null;
  sealed: boolean;
  hold_days: number | null;
  exit_date: string | null;
  exit_price: number | null;
  exit_reason: string | null;
}

export interface HprQuizExplainHit {
  kind: "hit";
  scheme_no: string;
  scheme_name: string;          // 子项全名(A1 双平贴零·低开等强开;q31与规则页速查表统一)
  scheme_row: HprCheatRow | null; // 速查表命中行(表格化讲解;地基/一板/二板/三板/今天开/地基日/成绩)
  matched_line: string;         // 本票数据对照行
  fail_fields?: string[];       // 命中=空数组(红格仅 miss 题用)
  row_fails?: string[];         // 速查表红列键(q34;hit 恒空)
}

export interface HprQuizExplainMiss {
  kind: "miss";
  trap_kind?: "yin_yang" | "near" | "toxic" | "plain";  // 陷阱类型(q10起,综合挑战卷抽题用)
  reasons: string[];            // 为什么不该买(1~3条)
  fail_fields?: string[];       // 不符合的腿对应的题面格子标签(q32:前端判分后红格标出)
  scheme_row?: HprCheatRow | null; // 最接近口诀的速查表行(q34「错误的口诀也给出表格」;链形不沾边=null)
  row_fails?: string[];         // 速查表红列键(yang/b1/b2/b3/today/ground;q34;反串题只标组列)
}

export interface HprQuizQuestion {
  seq: number;                  // 月内题号(匿名题干用)
  vt_symbol: string;
  name: string;
  decision_date: string;
  /** v7.3 该题所属月的动态组状态(weak/strong/both):判组按月滚动无未来函数;
   *  旧物化缺省时前端按日期兜底切分 */
  dyn_state?: "weak" | "strong" | "both";
  n_board: number;
  group4: HprGroup4;
  display: HprQuizDisplay;
  bars_before: HprQuizBar[];    // 截断K线(末根=末板收盘)
  bars_after: HprQuizBar[];     // 揭示K线(首根=决策日全天)
  answer: HprQuizAnswer;
  explain: HprQuizExplainHit | HprQuizExplainMiss;
}

export interface HprQuizQuestionsPayload {
  status: "ok" | "unavailable";
  month?: string;
  rules_version?: string;
  count?: number;
  /** 本卷实际口径(v7.33:era=current 时后端下发 strong|weak|both,卷内横幅用) */
  era_group?: string;
  questions?: HprQuizQuestion[];
}

export function fetchHprQuizOverview() {
  return apiClient.get<HprQuizOverviewPayload>("/high-relay/quiz/overview");
}

export function fetchHprQuizQuestions(month: string) {
  return apiClient.get<HprQuizQuestionsPayload>(
    `/high-relay/quiz/questions?month=${encodeURIComponent(month)}`,
  );
}

// 综合挑战卷(主人定 2026-09-28):每条口诀随机2道好票+28~35道陷阱差票
// (阴阳反串/形态接近/毒段三等分,差:好=1.5:1~3:1),每次调用重抽、全卷乱序;
// year 指定=只在该年抽(按年份练市场环境,单年池不足的口诀有多少抽多少);
// era 优先于 year:weak/strong=按年份段的时代抽题(v7.2);
// current=当前口径卷(v7.33):后端按当前动态口诀组抽题(整卷只出当前组
// 启用时代的题,切组自动跟随),响应 era_group=本卷实际口径;
// 结构与月题一致(month 缺省),进度与月题共享(同一题 key)。
export function fetchHprQuizMixed(scope?: { year?: string; years?: string[]; era?: "weak" | "strong" | "current" }) {
  const params = new URLSearchParams();
  const yearParam = scope?.years?.length ? scope.years.join(",") : scope?.year;
  if (yearParam) params.set("year", yearParam);
  if (scope?.era) params.set("era", scope.era);
  const query = params.size > 0 ? `?${params.toString()}` : "";
  return apiClient.get<HprQuizQuestionsPayload>(`/high-relay/quiz/mixed${query}`);
}
