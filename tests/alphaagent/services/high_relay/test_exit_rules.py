"""E3 卖出纪律(v7.36,exit_rules.e3_exit):买入次日起每天只看尾盘——涨停继续拿、
封死跌停卖不出去顺延次日尾盘、其余尾盘卖;两个提前跑只看连板高度
(8 板以上偏弱开竞价卖 / 6 板以上非深开盘中破昨收 -8% 卖);v6.4 深开竞价卖已退役。"""

from __future__ import annotations

from alphaagent.server.services.high_relay import contracts, exit_rules
from alphaagent.server.services.high_relay.exit_rules import ExitDay, break_line, e3_exit

MAX = contracts.MAX_HOLD_DAYS


def _d(open_: float, close: float, low: float | None = None, prev: float = 10.0,
       up: bool = False, down: bool = False, open_down: bool = False) -> ExitDay:
    return ExitDay(open=open_, low=low if low is not None else min(open_, close),
                   close=close, prev_close=prev, limit_up=up, limit_down=down,
                   open_at_limit_down=open_down)


def _boards(n: int, prev: float = 10.0):
    """连续 n 个涨停日(高开 +5% 后封板:不触发「偏弱开」也不触发盘中 -8%)。"""
    out, p = [], prev
    for _ in range(n):
        c = round(p * 1.1 + 1e-9, 2)
        out.append(_d(round(p * 1.05, 2), c, low=p, prev=p, up=True))
        p = c
    return out


def test_first_day_sell_unless_limit_up_or_limit_down() -> None:
    r = e3_exit(False, 2, [_d(10.5, 10.4)])
    assert (r.price, r.offset, r.reason, r.unfinished) == (10.4, 1, "break_day_close", False)
    r = e3_exit(True, 2, [_d(11.2, 11.0, low=11.0)])
    assert (r.price, r.offset, r.reason) == (11.0, 1, "next_close_fail")


def test_first_day_reseal_is_held_regardless_of_buy_day() -> None:
    for sealed in (False, True):
        r = e3_exit(sealed, 2, [_d(10.5, 11.0, low=10.4, up=True), _d(11.0, 12.1, low=11.0, up=True),
                                _d(12.0, 11.6, low=11.5)])
        assert (r.price, r.offset, r.reason) == (11.6, 3, "break_close")


def test_limit_down_day_cannot_sell_defers_to_next_close() -> None:
    r = e3_exit(False, 2, [_d(10.28, 9.0, low=9.0, down=True), _d(10.70, 10.90, low=10.6)])
    assert (r.price, r.offset, r.reason, r.unfinished) == (10.90, 2, "limit_down_defer", False)
    r = e3_exit(True, 3, [_d(11.0, 12.1, low=11.0, up=True), _d(11.0, 10.3, low=10.3, down=True),
                          _d(10.4, 10.6, low=10.3)])
    assert (r.price, r.offset, r.reason) == (10.6, 3, "limit_down_defer")


def test_dongjing_pattern_limit_down_then_reversal_boards_is_held() -> None:
    # 东晶电子 2026-11-24:买 11.44 炸板;11-25 封死跌停;11-26/27 反包两涨停 → 在持
    days = [_d(10.28, 10.26, low=10.26, prev=11.40, down=True), _d(10.70, 11.29, low=10.37, prev=10.26, up=True),
            _d(12.31, 12.42, low=11.52, prev=11.29, up=True)]
    r = e3_exit(False, 2, days)
    assert r.unfinished and r.price is None
    r = e3_exit(False, 2, days + [_d(12.40, 12.00, low=12.0, prev=12.42)])
    assert (r.price, r.offset, r.reason) == (12.00, 4, "limit_down_defer")


def test_deep_open_auction_sell_retired() -> None:
    # 旧 v6.4:昨天封板今天开≤-5% 竞价卖——已退役,深开按尾盘三条走(没封死跌停就尾盘卖)
    r = e3_exit(True, 2, [_d(11.0, 11.44, low=11.0, up=True), _d(10.70, 10.40, low=10.6, prev=11.44)])
    assert (r.price, r.offset, r.reason) == (10.40, 2, "break_close")


def test_weak_open_auction_sell_only_at_eight_boards_or_more() -> None:
    # _boards(5, prev=11.0) 收盘依次 12.1/13.31/14.64/16.10/17.71;二接三买入日 3 板 + 5 = 昨 8 板
    days = _boards(5, prev=11.0)
    weak = _d(18.19, 19.5, low=18.1, prev=17.71)     # 开 +2.7% → 竞价卖在开盘价
    r = e3_exit(True, 2, days + [weak])
    assert (r.price, r.offset, r.reason) == (18.19, 6, "weak_open_auction")
    # 同样的弱开在 7 板(买入日 3 板 + 4)不触发,尾盘三条照旧
    r = e3_exit(True, 2, _boards(4, prev=11.0) + [_d(16.53, 16.8, low=16.5, prev=16.10)])
    assert (r.price, r.reason) == (16.8, "break_close")
    # 开盘 ≥+3% 不算弱开
    r = e3_exit(True, 2, days + [_d(18.28, 18.5, low=18.2, prev=17.71)])   # +3.2%
    assert (r.price, r.reason) == (18.5, "break_close")
    # 顺延路上(昨天跌停)没有「连板途中」语义,不触发
    r = e3_exit(True, 2, days + [_d(15.94, 15.94, low=15.94, prev=17.71, down=True, open_down=True),  # 开在跌停
                                 _d(15.3, 16.0, low=15.2, prev=15.94)])
    assert (r.price, r.reason) == (16.0, "limit_down_defer")


def test_intraday_break_sell_only_at_six_boards_or_more_and_not_deep_open() -> None:
    # _boards(3, prev=11.0) 收盘 12.1/13.31/14.64;买入日 3 板 + 3 = 昨 6 板
    days = _boards(3, prev=11.0)
    crash = _d(14.6, 13.2, low=13.0, prev=14.64)     # 开 -0.3%,最低 -11.2%,收 -9.8%(未封死)
    r = e3_exit(True, 2, days + [crash])
    assert (r.price, r.offset, r.reason) == (break_line(14.64), 4, "intraday_break")
    assert break_line(14.64) == 13.47
    # 5 板(买入日 3 板 + 2,昨收 13.31)同样的走势不跑(洗盘),尾盘按收盘卖
    r = e3_exit(True, 2, _boards(2, prev=11.0) + [_d(13.27, 12.0, low=11.8, prev=13.31)])
    assert (r.price, r.reason) == (12.0, "break_close")
    # 深开(≤-5%)砸下去的不跑
    r = e3_exit(True, 2, days + [_d(13.8, 13.2, low=13.0, prev=14.64)])    # 开 -5.7%
    assert (r.price, r.reason) == (13.2, "break_close")
    # 没跌破 -8% 线不跑
    r = e3_exit(True, 2, days + [_d(14.6, 13.2, low=13.5, prev=14.64)])    # 最低 -7.8%
    assert (r.price, r.reason) == (13.2, "break_close")
    # 地天板(砸穿 -8% 后收涨停)按纪律也卖在 -8%:这是这条规则设计内的代价
    r = e3_exit(True, 2, days + [_d(14.6, 16.1, low=13.0, prev=14.64, up=True)])
    assert (r.price, r.reason) == (break_line(14.64), "intraday_break")


def test_auction_rule_takes_precedence_over_intraday_rule() -> None:
    # 昨 8 板弱开且盘中又破 -8%:竞价先成交(开盘价)
    r = e3_exit(True, 2, _boards(5, prev=11.0) + [_d(17.9, 16.0, low=16.2, prev=17.71)])
    assert (r.price, r.reason) == (17.9, "weak_open_auction")


def test_fifteen_day_cap_and_unfinished() -> None:
    r = e3_exit(True, 2, _boards(MAX, prev=11.0))
    assert (r.offset, r.reason, r.unfinished) == (MAX, "max_hold_close", False)
    r = e3_exit(False, 2, [_d(10.3, 9.0, low=9.0, down=True)] * MAX)
    assert (r.offset, r.reason, r.unfinished) == (MAX, "limit_down_locked", False)
    r = e3_exit(True, 2, _boards(3, prev=11.0))
    assert r.unfinished and r.price is None
    r = e3_exit(False, 2, [_d(10.3, 9.0, low=9.0, down=True)] * (MAX + 3))
    assert (r.offset, r.reason) == (MAX, "limit_down_locked")
    assert (exit_rules.WEAK_OPEN_MIN_BOARDS, exit_rules.WEAK_OPEN_MAX_PCT) == (8, 3.0)
    assert (exit_rules.BREAK_MIN_BOARDS, exit_rules.BREAK_PCT, exit_rules.DEEP_OPEN_PCT) == (6, -8.0, -5.0)
