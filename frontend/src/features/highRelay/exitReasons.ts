/** 卖出原因文案(与后端 exit_rules.e3_exit 的 reason 一一对应);
 *  交割单、口诀历史票、情绪弹窗三处共用,改文案只改这里。 */
export const EXIT_REASON_LABELS: Record<string, string> = {
  break_day_close: "炸板次日卖",
  next_close_fail: "次日未涨停卖",
  break_close: "断板日卖",
  max_hold_close: "15日兜底卖",
  d2_deep_open_sell: "D+2深开竞价卖",
  limit_down_defer: "跌停顺延·尾盘卖",
  limit_down_locked: "跌停锁死·15日兜底",
  weak_open_auction: "8板弱开·竞价卖",
  intraday_break: "盘中破-8%·立马卖",
};

export function exitReasonLabel(reason: string | null | undefined): string {
  if (!reason) return "";
  return EXIT_REASON_LABELS[reason] ?? reason;
}
