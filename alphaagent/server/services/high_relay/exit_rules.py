"""E3 产品卖出纪律——回测(backtest.build_events)与实时记账(eod_finalize._finalize_exits)
的唯一实现(两边共用,不再各写一份)。

口径(v7.36,主人2026-11-27/28定调):
- 买入日次日起,每天只看尾盘一眼:封住涨停→继续拿;尾盘封死跌停(收盘=跌停价)=卖不出去,
  顺延到次日尾盘再看;其余情形尾盘(收盘价)卖;15 日兜底
- 顺延后的日子同样按这三条走:涨停继续拿(反包)、跌停继续顺延、其余尾盘卖
- 两个提前跑的口子,都只看连板高度(持仓高度=接力板数 N + 买入日起的连板数):
  ① 8 板以上、今天开得弱(开盘 <+3%)→ 9:25 竞价直接卖(该强不强=出货)
  ② 6 板以上、今天不是深开(开盘 >-5%)、盘中跌破昨收 -8% → 立马市价卖
     (低板位的 -8% 多是洗盘,深开砸跌停的多会反包,这两种都不跑)
- 开盘即跌停(竞价封死)卖不出去,两条口子都不成立
- 15 日满仍未卖出:末日跌停=锁死(limit_down_locked),否则 max_hold_close
退出价:竞价卖=开盘价;盘中跑=昨收×0.92;其余=退出日收盘价(尾盘只有收盘价)。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from alphaagent.server.services.high_relay import contracts

WEAK_OPEN_MIN_BOARDS = 8      # ① 竞价卖:持仓高度下限
WEAK_OPEN_MAX_PCT = 3.0       # ① 竞价卖:开盘涨幅上限(<+3%=该强不强)
BREAK_MIN_BOARDS = 6          # ② 盘中跑:持仓高度下限
DEEP_OPEN_PCT = -5.0          # ② 盘中跑:深开(开盘≤-5%)不跑
BREAK_PCT = -8.0              # ② 盘中跑:跌破昨收 -8%


@dataclass(frozen=True)
class ExitDay:
    """买入日之后第 k 个交易日的判定输入(盘中动作只用开盘/最低价,无未来函数)。"""

    open: float
    low: float
    close: float
    prev_close: float          # 昨收(当日涨跌停价与 -8% 线的基准)
    limit_up: bool              # 收盘=涨停价(尾盘封住)
    limit_down: bool            # 收盘=跌停价(尾盘封死,卖不出去)
    open_at_limit_down: bool    # 开盘=跌停价(集合竞价封死)


@dataclass(frozen=True)
class E3Result:
    price: float | None
    offset: int | None          # 退出日=买入日后第 offset 个交易日;未完为 None
    reason: str | None
    unfinished: bool


def break_line(prev_close: float) -> float:
    """盘中跑的触发价=昨收×0.92(四舍五入到分)。"""
    return round(prev_close * (1 + BREAK_PCT / 100) + 1e-9, 2)


def e3_exit(sealed: bool, n_board: int, days: Sequence[ExitDay],
            max_hold: int = contracts.MAX_HOLD_DAYS) -> E3Result:
    """按卖出纪律逐日推进;days=买入日次日起的交易日序列(不足 max_hold 根=数据未走完)。

    sealed/n_board 只用于算持仓高度(买入日封住算一板)和首日卖出的原因文案。
    """
    days = days[:max_hold]
    deferred = False             # 已经历跌停顺延(之后的卖出统一记 limit_down_defer)
    boards = n_board + (1 if sealed else 0)   # 昨日为止的连板数
    for k, d in enumerate(days, start=1):
        open_pct = (d.open / d.prev_close - 1) * 100
        prev_sealed = sealed if k == 1 else days[k - 2].limit_up
        if not d.open_at_limit_down:
            # ① 8 板以上偏弱开:竞价直接卖(顺延路上没有「连板途中」语义,不适用)
            if (not deferred and prev_sealed and boards >= WEAK_OPEN_MIN_BOARDS
                    and open_pct < WEAK_OPEN_MAX_PCT):
                return E3Result(d.open, k, "weak_open_auction", False)
            # ② 6 板以上非深开,盘中破昨收 -8%:立马市价卖
            if (boards >= BREAK_MIN_BOARDS and open_pct > DEEP_OPEN_PCT
                    and d.low <= break_line(d.prev_close)):
                return E3Result(break_line(d.prev_close), k, "intraday_break", False)
        if d.limit_up:
            boards += 1
            continue             # 尾盘封住:继续拿
        if d.limit_down:
            deferred = True      # 尾盘封死跌停:卖不出,顺延
            continue
        if deferred:
            return E3Result(d.close, k, "limit_down_defer", False)
        if k == 1:
            return E3Result(d.close, 1,
                            "next_close_fail" if sealed else "break_day_close", False)
        return E3Result(d.close, k, "break_close", False)
    if len(days) < max_hold:
        return E3Result(None, None, None, True)   # 数据尾部:在持
    last = days[-1]
    reason = "limit_down_locked" if last.limit_down else "max_hold_close"
    return E3Result(last.close, max_hold, reason, False)
