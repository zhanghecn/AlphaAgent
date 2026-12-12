"""高位接力打板池计算:T-1 收盘后给次日 2/3 连板票打链式方案候选标。

口径 = contracts.SCHEMES / WEAK_SCHEMES(当前版本,唯一事实源):
- 池 = 昨日恰好 2/3 连板的主板非ST票(原口诀全量雷达)，另加 S3 选中的四板及以上高位票;地基日=首板前一天,阴阳分组
- 候选 = 链档条件(一板×二板[×三板]的开盘档)+换手窗;今天开窗由竞价定型后复核,
  ≥9.5顶格不命中;多分支口诀(捡尸/便捷一字系档)共享编号,顺序判定
- 回避 = v3.0 旧两条(半温不火/追高透支)已废止为观察注记,见 contracts.AVOID_OBSERVE
- 字段与 relay_research.py/relay_summary2.py 同口径(事件静态字段含 b1/b2/b3 开盘档)
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import func, select

from alphaagent.server.db import schema
from alphaagent.server.db.session import get_engine, session_scope
from alphaagent.server.services.high_relay import contracts, ladder_rule, pair_rule
from alphaagent.server.services.first_relay.execution import trigger_9pct

_LOOKBACK_CAL_DAYS = 300  # ≈200 个交易日,覆盖 前波120(120)+h60(60)+ma30(30)+余量


def latest_daily_date() -> date | None:
    """全市场日线最新交易日(数据基准日 T-1)。"""
    with session_scope() as session:
        value = session.execute(
            select(func.max(schema.stock_daily_bars.c.trade_date))
        ).scalar_one_or_none()
    return value if isinstance(value, date) else None


def next_weekday(day: date) -> date:
    """下一工作日(周一~周五)。节假日池会闲置,由下一真交易日的 EOD 重算覆盖。"""
    nxt = day + timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    return nxt


def board_of(code6: str) -> str:
    """板块分类(与研究 board_of 逐字一致):主板/创业板/科创板/北交所。"""
    if code6.startswith(("300", "301")):
        return "cyb"
    if code6.startswith(("688", "689")):
        return "kcb"
    if code6.startswith(("8", "4", "92")):
        return "bse"
    return "main"


def load_universe(engine) -> pd.DataFrame:
    """主板非ST非退宇宙(与研究过滤逐字一致:板块=main,名称不含ST/退)。"""
    stocks = pd.read_sql(select(schema.stocks.c.vt_symbol, schema.stocks.c.name), engine)
    stocks["code6"] = stocks["vt_symbol"].str[:6]
    stocks["board"] = stocks["code6"].map(board_of)
    stocks["bad"] = (stocks["name"].str.upper().str.contains("ST")
                     | stocks["name"].str.contains("退"))
    return stocks[(stocks["board"] == "main") & (~stocks["bad"])].copy()


def derive_daily(bars: pd.DataFrame) -> pd.DataFrame:
    """日线派生列(pool/backtest 共用基础件;与 relay_research.build_events 同口径)。"""
    bars = bars.copy()
    bars.sort_values(["vt_symbol", "trade_date"], inplace=True, ignore_index=True)
    bars["sid"], _ = pd.factorize(bars["vt_symbol"])
    g = bars.groupby("sid", sort=False)
    bars["prev_close"] = g["close_price"].shift(1)
    bars["pos"] = g.cumcount().astype("int32")
    bars["limit_price"] = np.round(bars["prev_close"] * 1.10 + 1e-9, 2)
    elig = bars["prev_close"].notna() & (bars["prev_close"] > 0) & (bars["pos"] >= 5)
    bars["is_lim"] = elig & ((bars["close_price"] - bars["limit_price"]).abs() <= 1e-6)
    # 跌停价/尾盘封死跌停/竞价封死跌停(v7.35 卖出纪律:跌停卖不出去顺延,exit_rules 共用)
    bars["down_limit_price"] = np.round(bars["prev_close"] * 0.90 + 1e-9, 2)
    bars["is_dnlim"] = elig & ((bars["close_price"] - bars["down_limit_price"]).abs() <= 1e-6)
    bars["open_dnlim"] = elig & ((bars["open_price"] - bars["down_limit_price"]).abs() <= 1e-6)
    ow = ((bars["open_price"] - bars["close_price"]).abs() <= 1e-6) & \
         ((bars["open_price"] - bars["high_price"]).abs() <= 1e-6) & \
         ((bars["open_price"] - bars["low_price"]).abs() <= 1e-6)
    bars["one_word"] = bars["is_lim"] & ow
    is_lim_i = bars["is_lim"].astype("int8")
    brk = (~bars["is_lim"]).groupby(bars["sid"], sort=False).cumsum()
    bars["streak"] = is_lim_i.groupby([bars["sid"], brk], sort=False).cumsum()
    bars["touch"] = elig & (bars["high_price"] >= bars["limit_price"] - 1e-6)
    bars["chg"] = bars["close_price"] / bars["prev_close"] - 1
    lo = pd.concat([bars["open_price"], bars["close_price"]], axis=1).min(axis=1)
    bars["lshadow"] = (lo - bars["low_price"]) / bars["prev_close"] * 100
    gv = g["volume"]
    bars["vol_rel5"] = bars["volume"] / gv.transform(
        lambda s: s.rolling(5, min_periods=3).mean())
    gc = g["close_price"]
    for w in (5, 10, 20, 30):
        bars[f"ma{w}"] = gc.transform(lambda s, w=w: s.rolling(w, min_periods=w).mean())
    bars["h60"] = g["high_price"].transform(lambda s: s.rolling(60, min_periods=20).max())
    bars["l60"] = g["low_price"].transform(lambda s: s.rolling(60, min_periods=20).min())
    bars["c20"] = gc.shift(20)
    bars["c10"] = gc.shift(10)
    bars["streak_prev"] = g["streak"].shift(1).fillna(0).astype(int)
    # 连板段尾(供前波查询): 当天涨停且第二天不再涨停
    bars["run_end"] = bars["is_lim"] & (~g["is_lim"].shift(-1).fillna(False).astype(bool))
    # 市场环境: 每天全市场(宇宙内)涨停家数
    mkt = bars.groupby("trade_date", sort=False)["is_lim"].sum()
    bars["mkt_lim"] = bars["trade_date"].map(mkt)
    bars["mkt_prev"] = bars["trade_date"].map(mkt.shift(1))
    return bars


def board_type(one_word: bool, lshadow: float) -> str:
    if one_word:
        return "一字"
    return "下影" if lshadow >= contracts.LSHADOW_TH else "实体"


def make_ctx(bars: pd.DataFrame) -> dict[str, object]:
    """事件字段计算上下文(一次性预建;pool/backtest 共用,O(1)/事件)。

    bars 必须先过 derive_daily(已按 vt_symbol,trade_date 排序,同票行连续)。
    """
    cols = {c: bars[c].to_numpy() for c in
            ["close_price", "open_price", "high_price", "low_price", "prev_close",
             "is_lim", "one_word", "streak", "chg", "lshadow", "turnover_rate",
             "ma5", "ma10", "ma20", "ma30", "h60", "l60", "c20", "c10"]}
    sid = bars["sid"].to_numpy()
    pos = bars["pos"].to_numpy()
    # 每只票的首行 iloc(同票行连续 → iloc = start + pos)
    starts: dict[int, int] = {}
    for i in range(len(bars)):
        s = int(sid[i])
        if s not in starts:
            starts[s] = i
    # 连板段尾(高度≥2): sid → (段尾 pos 数组, 高度数组)
    runs = bars[bars["run_end"] & (bars["streak"] >= 2)]
    run_by = {int(s_): (a["pos"].to_numpy(), a["streak"].to_numpy())
              for s_, a in runs.groupby("sid", sort=False)}
    return {"cols": cols, "sid": sid, "pos": pos, "starts": starts, "run_by": run_by}


def static_fields(ctx: dict[str, object], i_last: int, n_board: int) -> dict[str, object] | None:
    """事件静态字段(地基/均线/前波/接力链/前板高度)。

    i_last = 末板日(信号日 T-1)在 bars 中的行号;n_board = 昨日连板数(2/3)。
    与 relay_research.build_events 事件段 + relay_foundation.augment 同口径
    (前板高度的 60 日窗按同票 pos 计算,不跨票)。
    """
    cols: dict[str, np.ndarray] = ctx["cols"]  # type: ignore[assignment]
    sid: np.ndarray = ctx["sid"]  # type: ignore[assignment]
    pos_arr: np.ndarray = ctx["pos"]  # type: ignore[assignment]
    s = int(sid[i_last])
    pos = int(pos_arr[i_last])
    if pos - n_board < 0:
        return None  # 首板前一天都没有,地基缺失
    f = i_last - n_board        # 地基日(首板前一天)
    if int(sid[f]) != s:
        return None
    rec: dict[str, object] = {}
    fc = float(cols["close_price"][f])
    fo = float(cols["open_price"][f])
    rec["foundation_yang"] = bool(fc >= fo)
    rec["foundation_chg"] = round(float(cols["chg"][f]) * 100, 2) \
        if cols["chg"][f] == cols["chg"][f] else None
    h60 = cols["h60"][f]
    rec["dist_h60"] = round((fc / h60 - 1) * 100, 2) if h60 == h60 and h60 > 0 else None
    ma = [cols[m][f] for m in ("ma5", "ma10", "ma20", "ma30")]
    rec["ma_state"] = "".join("+" if a >= b else "-" for a, b in zip(ma, ma[1:], strict=False)) \
        if all(x == x for x in ma) else ""
    ma10 = cols["ma10"][f]
    rec["dist_ma10"] = round((fc / ma10 - 1) * 100, 2) if ma10 == ma10 and ma10 > 0 else None
    ma20f = cols["ma20"][f]
    rec["foundation_ma20_gap"] = round((fc / ma20f - 1) * 100, 2) \
        if ma20f == ma20f and ma20f > 0 else None
    # 地基K线姿态(v6.10 弱票腿B2/B3): 站线上(最低价离线≥2%=有人扛)/骑线(线穿K线=有人争)
    # →接;贴线(最低价在线上但<2%=死水)/掉线下(最高价也在线下=没人救)→不接
    if ma20f == ma20f and ma20f > 0:
        fl_gap = (float(cols["low_price"][f]) / ma20f - 1) * 100
        fh_gap = (float(cols["high_price"][f]) / ma20f - 1) * 100
        if fl_gap >= 2:
            rec["foundation_pose"] = "站线上"
        elif fh_gap < 0:
            rec["foundation_pose"] = "掉线下"
        elif fl_gap < 0:
            rec["foundation_pose"] = "骑线"
        else:
            rec["foundation_pose"] = "贴线"
    else:
        rec["foundation_pose"] = None
    # 前波(连板段尾高度≥2 的段,首板之前)
    ends, hts = ctx["run_by"].get(s, (np.array([]), np.array([])))  # type: ignore[attr-defined]
    b1_pos = pos - n_board + 1                     # 首板日 pos
    before = ends < b1_pos
    for win in (60, 120):
        inwin = before & (ends >= b1_pos - win)
        rec[f"prev_wave{win}"] = int(hts[inwin].max()) if inwin.any() else 0
    # 前板高度(B3): 首板前 60 个交易日内最近一个涨停的连板高度(同票窗,不跨票)
    start = ctx["starts"][s]  # type: ignore[index]
    lo_i = start + max(0, b1_pos - 60)
    hi_i = start + b1_pos                          # 首板 iloc(不含)
    lim_idx = np.flatnonzero(cols["is_lim"][lo_i:hi_i])
    if len(lim_idx):
        j = lo_i + int(lim_idx[-1])
        rec["prior_height"] = int(cols["streak"][j])
        rec["prior_gap"] = int(b1_pos - int(pos_arr[j]) - 1)
    else:
        rec["prior_height"] = None
        rec["prior_gap"] = None
    # 接力链: 首板~末板逐板
    types: list[str] = []
    for k in range(1, n_board + 1):
        j = i_last - n_board + k
        bt = board_type(bool(cols["one_word"][j]), float(cols["lshadow"][j]))
        og = (float(cols["open_price"][j]) / float(cols["prev_close"][j]) - 1) * 100
        turn = cols["turnover_rate"][j]
        rec[f"b{k}_type"] = bt
        rec[f"b{k}_open"] = round(og, 2)
        rec[f"b{k}_turn"] = round(float(turn), 2) if turn == turn else None
        types.append(bt)
    rec["chain"] = "→".join(types)
    b1t = rec.get("b1_turn")
    b2t = rec.get("b2_turn")
    rec["turn_grad"] = round(b2t - b1t, 2) if b1t is not None and b2t is not None else None
    # 一板换手 / 地基日换手(v7.23 A2):比例带 1.45~1.75 = 中等扩张,强市里老资金借情绪出货
    ft = cols["turnover_rate"][f]
    rec["b1_f_turn_ratio"] = (round(float(b1t) / float(ft), 4)
                              if b1t is not None and ft == ft and float(ft) > 0 else None)
    # 首3日累计涨幅(含地基日): 地基日收盘 / 3个交易日前收盘 - 1(回避「追高透支」用)
    if f - 3 >= 0 and int(sid[f - 3]) == s:
        c3 = float(cols["close_price"][f - 3])
        rec["pre3_pct"] = round((fc / c3 - 1) * 100, 2) if c3 > 0 else None
    else:
        rec["pre3_pct"] = None
    # 首板前20日涨幅(阳组半山腰毒档5~15%判定/答题信息面板用;与 relay_research 同口径)
    c20 = cols["c20"][f]
    rec["pre20_pct"] = round((fc / c20 - 1) * 100, 2) if c20 == c20 and c20 > 0 else None
    c10 = cols["c10"][f]
    rec["pre10_pct"] = round((fc / c10 - 1) * 100, 2) if c10 == c10 and c10 > 0 else None
    # 锚点(v6.8 C2腿): 地基日收盘 vs 地基前20日内最近涨停日最高价
    # (主人2026-10-04人眼判据: 贴着断板高点不涨=没能量 / 超前期涨停高点5%=妖顶透支)
    anchor_pos = anchor_dist = None
    for j in range(f - 1, max(f - 20, start) - 1, -1):
        if bool(cols["is_lim"][j]):
            ah = float(cols["high_price"][j])
            if ah > 0:
                anchor_pos = round((fc / ah - 1) * 100, 2)
                anchor_dist = f - j
            break
    rec["anchor_pos"] = anchor_pos
    rec["anchor_dist"] = anchor_dist
    return rec


def _blocked_by_b1_f_turn_ratio(scheme: dict, ratio) -> bool:
    """A2 一板/地基换手带(v7.23):两边都不是毒,中间 1.45~1.75 是中等扩张。"""
    band = scheme.get("block_b1_f_turn_ratio")
    return band is not None and ratio is not None and band[0] <= ratio < band[1]


def _blocked_by_board_type(scheme: dict, key: str, board_type) -> bool:
    """弱市板型质量腿(v7.24):指定板是实体/一字(没洗过)就不接。"""
    blocked = scheme.get(key)
    return blocked is not None and board_type is not None and board_type in blocked


def scheme_auction_ok(scheme: dict, auction_pct: float) -> bool:
    """今开是否落在分支窗;today_min_exclusive 表示下界本身也排除。"""
    lo, hi = scheme["today"]
    if not (lo <= auction_pct < hi):
        return False
    min_exclusive = scheme.get("today_min_exclusive")
    return min_exclusive is None or auction_pct > float(min_exclusive)


def _gate_token(scheme: dict) -> str:
    """竞价门字符串;todayx 使用严格下界,供实时扫描原样解析。"""
    lo, hi = scheme["today"]
    prefix = "todayx" if scheme.get("today_min_exclusive") is not None else "today"
    return f"{prefix}_{lo:g}_{hi:g}"


def _scheme_window_text(scheme: dict) -> str:
    text = _fmt_window(scheme["today"])
    min_exclusive = scheme.get("today_min_exclusive")
    if min_exclusive is not None:
        text += f"(不含{float(min_exclusive):g})"
    return text


def tag_scheme(group4: str, b1_open, b2_open, b3_open,
               auction_pct=None, b2_turn=None, b3_turn=None,
               foundation_chg=None, pre10_pct=None,
               foundation_pose=None, anchor_pos=None, anchor_dist=None,
               dist_ma10=None, b1_f_turn_ratio=None):
    """打板口诀卡八条打标·分支版(判定逻辑唯一实现,tag_point 是它的编号薄壳):
    返回命中的 SCHEMES 条目本身——多分支口诀(A1/B1/B2/C2)定位到具体分支,
    答题讲解取子项名/速查表行用(q31);未命中返回 None。
    chain = 数值区间半开[lo,hi);vol2/vol3 = 二板/三板换手率窗(缺数据不命中带窗点);
    vol2_when_b1_low = A2 条件换手(一板<3 板弱时二板一字须换手<5,假锁排除);
    block_foundation_chg = (lo,hi,cap) 条件回避(v6.2 C2):首板前一日涨跌∈[lo,hi)
    (先手小阳)且三板开<cap(温开) → 不命中;三开≥cap(强开链)照打(保华瓷们);
    block_pre10 = X 条件回避(v6.3 A2,v7.19 阈值10→20):首板前10个交易日
    涨幅≥X(近端透支,一字=高位末段冲刺)不命中——阳组专属毒(阴组反向肥,勿通用);
    dist_ma10_min = 地基站线腿(v7.19 A2):首板前一日(地基日)收盘距MA10 ≥X
    才命中——地基收在十日线上方=涨势里歇脚;破线=阴跌里挣扎,弱势地基的一字
    是诱多(49笔里破线7笔均-2.17/站线42笔均+6.5,七年检验站线组零负年);
    block_foundation_ma20 = (已废弃v6.10)原首板前日收盘距20日线<X%回避,
    被 foundation_pose_ok 姿态尺替代(数字口径混掉穿线/整根线下两类,见FALSIFIED);
    foundation_pose_ok = 地基K线姿态尺(v6.10 B2/B3):首板前一日K线 vs 20日线——
    站线上(最低价离线≥2%=有人扛)或骑线(线从K线中间穿过=还有人争)才命中;
    贴线(最低价在线上但离线<2%=死水)与掉线下(最高价也在线下=没人救)不命中
    (主人2026-10-05提出看K线整根位置:信隆穿线+51/神雾整根线下-26,收盘口径永远分不开);
    block_anchor = ((lo,hi),dist,cap) 锚点回避(v6.8 C2):地基日收盘距
    地基前20日内最近涨停日高点∈[lo,hi)(贴锚)且距≤dist(刚断) → 不命中
    (断单板贴着不动=没能量);或距锚≥cap(大超) → 不命中(连板妖顶透支);
    group4 支持 tuple:C1 冒泡转弱阴阳都打,C2 四板便捷不分阴阳(v6.0 七条);
    auction_pct = 今天开盘 %(池计算时未知传 None → 只按链条件打候选标,
    今天开窗由盘中扫描/回测复核;≥9.5 顶格一律不命中);
    today_min_exclusive = 今开下界本身也排除(v7.41 B2:今开须>-3.5且<0)。"""
    c = contracts
    if auction_pct is not None and auction_pct >= c.TODAY_CAP:
        return None
    for s in c.SCHEMES:
        if group4 not in s["group4"]:
            continue
        ok = True
        for rng, val in zip(s["chain"], (b1_open, b2_open, b3_open), strict=False):
            if rng is None:
                continue
            if val is None or not (rng[0] <= val < rng[1]):
                ok = False
                break
        if not ok:
            continue
        vol = s.get("vol2")
        if vol is not None and (b2_turn is None
                                or not (vol[0] <= b2_turn < vol[1])):
            continue
        v2wl = s.get("vol2_when_b1_low")
        if v2wl is not None and b1_open is not None and b1_open < c.CHAIN_FLAT_HI:
            if b2_turn is None or not (v2wl[0] <= b2_turn < v2wl[1]):
                continue
        vol3 = s.get("vol3")
        if vol3 is not None and (b3_turn is None
                                 or not (vol3[0] <= b3_turn < vol3[1])):
            continue
        blk = s.get("block_foundation_chg")
        if blk is not None:
            blo, bhi, bcap = blk
            if (foundation_chg is not None and b3_open is not None
                    and blo <= foundation_chg < bhi and b3_open < bcap):
                continue  # 先手小阳×三板温开=半路残局(v6.2)
        bp10 = s.get("block_pre10")
        if bp10 is not None and pre10_pct is not None and pre10_pct >= bp10:
            continue  # 近10日已涨透支=高位一字末段冲刺(v6.3 A2;v7.19 阈值10→20)
        ma10min = s.get("dist_ma10_min")
        if ma10min is not None and (dist_ma10 is None or dist_ma10 < ma10min):
            continue  # 地基破十日线=阴跌里挣扎,弱势一字诱多(v7.19 A2)
        ma10max = s.get("dist_ma10_max")
        if ma10max is not None and (dist_ma10 is None or dist_ma10 >= ma10max):
            continue  # 地基已站上十日线=涨过一波,弱开是派发(v7.24 C1)
        if _blocked_by_b1_f_turn_ratio(s, b1_f_turn_ratio):
            continue  # 一板换手/地基日换手 1.45~1.75=中等扩张(v7.23 A2)
        fpok = s.get("foundation_pose_ok")
        if fpok and foundation_pose not in ("站线上", "骑线"):
            continue  # 弱票地基要有人做:站线上=有人扛/骑线=有人争;贴线死水掉线下没人救(v6.10)
        banch = s.get("block_anchor")
        if banch is not None and anchor_pos is not None:
            (alo, ahi), adist, aover = banch
            if ((alo <= anchor_pos < ahi and anchor_dist is not None and anchor_dist <= adist)
                    or anchor_pos >= aover):
                continue  # 贴断板锚不涨=没能量 / 超前期涨停锚≥5%=妖顶透支(v6.8 C2)
        if auction_pct is None:
            return s
        # 链区间存在包含关系(C2 链全不限/B1 含转温的二板段):
        # 链过但今开不在窗 → 继续尝试后面的方案,不能提前返回 —;
        # today_min_exclusive 用于 B2 深开回避,下界 -3.5 本身也不命中(v7.41)。
        if scheme_auction_ok(s, auction_pct):
            return s
    return None


def tag_weak(group4: str, b1_open, b2_open, b3_open,
             auction_pct=None, b1_turn=None, b2_turn=None, b3_turn=None,
             foundation_chg=None, prev_wave60=None, dist_h60=None,
             b1_type=None, b2_type=None, b3_type=None,
             buy_price=None, dist_ma10=None, b1_f_turn_ratio=None):
    """弱市口诀组打标(v7.0起,以 contracts.WEAK_SCHEMES 为唯一判定定义)。

    判定独立于 tag_scheme(强市组零回归):K系含缩量承接(三换<二换)/前波=0/
    距新高贴顶等强市组 matcher 没有的条件。返回命中的 WEAK_SCHEMES 条目
    (K4 双分支定位到子条目),未命中 None;顺序即优先级(vol3 12~15 与 K2 的
    10~15 交集归 K2);缺数据的带窗条件不命中(对齐 tag_scheme 惯例);
    顶格≥9.5 一律不命中。字段语义见 contracts.WEAK_SCHEMES 注释。"""
    if auction_pct is not None and auction_pct >= contracts.TODAY_CAP:
        return None
    for s in contracts.WEAK_SCHEMES:
        if group4 not in s["group4"]:
            continue
        ok = True
        for key, val in (("b1", b1_open), ("b2", b2_open), ("b3", b3_open)):
            rng = s.get(key)
            if rng is None:
                continue
            if val is None or not (rng[0] <= val < rng[1]):
                ok = False
                break
        if not ok:
            continue
        vol3 = s.get("vol3")
        if vol3 is not None and (b3_turn is None
                                 or not (vol3[0] <= b3_turn < vol3[1])):
            continue
        tmin = s.get("b1_turn_min")
        if tmin is not None and (b1_turn is None or b1_turn < tmin):
            continue
        rng = s.get("today")
        if rng is not None and (auction_pct is None
                                or not (rng[0] <= auction_pct < rng[1])):
            continue
        fmax = s.get("foundation_chg_max")
        if fmax is not None and (foundation_chg is None or foundation_chg > fmax):
            continue
        wmax = s.get("prev_wave_max")
        if wmax is not None and (prev_wave60 is None or prev_wave60 > wmax):
            continue
        dmin = s.get("dist_h60_min")
        if dmin is not None and (dist_h60 is None or dist_h60 < dmin):
            continue
        btype = s.get("b2_type")
        if btype is not None and b2_type != btype:
            continue  # 二板板型必须为该型(v7.30 K10 一字)
        pmax = s.get("buy_price_max")
        if pmax is not None and (buy_price is None or buy_price > pmax):
            continue  # 买价上界(v7.30 K10 低价)
        hacc = s.get("block_high_accel")
        if (hacc is not None and dist_h60 is not None and dist_ma10 is not None
                and dist_h60 > hacc[0] and dist_ma10 > hacc[1]):
            continue  # 高位加速不碰(v7.30 K10 N=3)
        if _blocked_by_b1_f_turn_ratio(s, b1_f_turn_ratio):
            continue  # 一板/地基换手带不碰(v7.30 K10 复用 A2 腿)
        if (_blocked_by_board_type(s, "block_b1_type", b1_type)
                or _blocked_by_board_type(s, "block_b2_type", b2_type)
                or _blocked_by_board_type(s, "block_b3_type", b3_type)):
            continue  # 弱市板型质量腿(v7.24):实体/一字没洗过,不接
        if s.get("vol3_lt_vol2") and (b3_turn is None or b2_turn is None
                                      or b3_turn >= b2_turn):
            continue
        return s
    return None


def match_weak_schemes(group4: str, b1_open, b2_open, b3_open,
                       b1_turn=None, b2_turn=None, b3_turn=None,
                       foundation_chg=None, prev_wave60=None,
                       dist_h60=None, b1_type=None, b2_type=None,
                       b3_type=None, buy_price=None, dist_ma10=None,
                       b1_f_turn_ratio=None) -> list[dict]:
    """弱市组链级候选定位(v7.1,不含今开窗;镜像 tag_weak 的链段判定,
    改任何一处另一处必须同步)。返回链条件全过的 WEAK_SCHEMES 条目按优先级序——
    池打标/竞价门用(窗=全部候选条目 today 并集,竞价定型后归属=tag_weak 首窗命中者,
    与强市组 match_schemes 同构);K4 双分支同窗由调用方去重。"""
    out: list[dict] = []
    for s in contracts.WEAK_SCHEMES:
        if group4 not in s["group4"]:
            continue
        ok = True
        for key, val in (("b1", b1_open), ("b2", b2_open), ("b3", b3_open)):
            rng = s.get(key)
            if rng is None:
                continue
            if val is None or not (rng[0] <= val < rng[1]):
                ok = False
                break
        if not ok:
            continue
        vol3 = s.get("vol3")
        if vol3 is not None and (b3_turn is None
                                 or not (vol3[0] <= b3_turn < vol3[1])):
            continue
        tmin = s.get("b1_turn_min")
        if tmin is not None and (b1_turn is None or b1_turn < tmin):
            continue
        fmax = s.get("foundation_chg_max")
        if fmax is not None and (foundation_chg is None or foundation_chg > fmax):
            continue
        wmax = s.get("prev_wave_max")
        if wmax is not None and (prev_wave60 is None or prev_wave60 > wmax):
            continue
        dmin = s.get("dist_h60_min")
        if dmin is not None and (dist_h60 is None or dist_h60 < dmin):
            continue
        btype = s.get("b2_type")
        if btype is not None and b2_type != btype:
            continue  # 二板板型必须为该型(v7.30 K10 一字;镜像 tag_weak)
        pmax = s.get("buy_price_max")
        if pmax is not None and (buy_price is None or buy_price > pmax):
            continue  # 买价上界(v7.30 K10 低价;镜像 tag_weak)
        hacc = s.get("block_high_accel")
        if (hacc is not None and dist_h60 is not None and dist_ma10 is not None
                and dist_h60 > hacc[0] and dist_ma10 > hacc[1]):
            continue  # 高位加速不碰(v7.30 K10 N=3;镜像 tag_weak)
        if _blocked_by_b1_f_turn_ratio(s, b1_f_turn_ratio):
            continue  # 一板/地基换手带不碰(v7.30 K10;镜像 tag_weak)
        if (_blocked_by_board_type(s, "block_b1_type", b1_type)
                or _blocked_by_board_type(s, "block_b2_type", b2_type)
                or _blocked_by_board_type(s, "block_b3_type", b3_type)):
            continue  # 弱市板型质量腿(v7.24;镜像 tag_weak)
        if s.get("vol3_lt_vol2") and (b3_turn is None or b2_turn is None
                                      or b3_turn >= b2_turn):
            continue
        out.append(s)
    return out


def tag_point(group4: str, b1_open, b2_open, b3_open,
              auction_pct=None, b2_turn=None, b3_turn=None,
              foundation_chg=None, pre10_pct=None,
              foundation_pose=None, anchor_pos=None, anchor_dist=None,
              dist_ma10=None, b1_f_turn_ratio=None) -> str:
    """强市八条口诀编号打标(以 contracts.SCHEMES 为唯一判定定义)。
    tag_scheme 的薄壳:返回命中条目的编号(如「A1」),未命中「—」;
    判定细节/各腿语义见 tag_scheme docstring。"""
    s = tag_scheme(group4, b1_open, b2_open, b3_open,
                   auction_pct=auction_pct, b2_turn=b2_turn, b3_turn=b3_turn,
                   foundation_chg=foundation_chg, pre10_pct=pre10_pct,
                   foundation_pose=foundation_pose,
                   anchor_pos=anchor_pos, anchor_dist=anchor_dist,
                   dist_ma10=dist_ma10, b1_f_turn_ratio=b1_f_turn_ratio)
    return str(s["no"]) if s else "—"


def match_schemes(group4: str, b1_open, b2_open, b3_open,
                  b2_turn=None, b3_turn=None,
                  foundation_chg=None, pre10_pct=None,
                  foundation_pose=None, anchor_pos=None, anchor_dist=None,
                  dist_ma10=None, b1_f_turn_ratio=None) -> list[dict]:
    """按链条件(不含今开)定位全部链全过分支,按 SCHEMES 优先级序返回。

    多分支口诀(捡尸/便捷一字系档)共享编号,且存在跨方案链重叠
    (C2 链全不限含 A3/B3;B1 链含转温的二板段):该票今天按哪条出手由今开决定,
    盘前出手条件=全部候选分支窗的条件表(今开落在哪窗就按哪条);
    今开定型后归属=tag_point(首窗命中者,与本列表顺序一致)。
    镜像 tag_point 的链段判定(改任何一处另一处必须同步,含 block_foundation_chg/
    block_pre10/dist_ma10_min)。"""
    c = contracts
    out: list[dict] = []
    for s in c.SCHEMES:
        if group4 not in s["group4"]:
            continue
        ok = True
        for rng, val in zip(s["chain"], (b1_open, b2_open, b3_open), strict=False):
            if rng is None:
                continue
            if val is None or not (rng[0] <= val < rng[1]):
                ok = False
                break
        if not ok:
            continue
        vol = s.get("vol2")
        if vol is not None and (b2_turn is None
                                or not (vol[0] <= b2_turn < vol[1])):
            continue
        v2wl = s.get("vol2_when_b1_low")
        if v2wl is not None and b1_open is not None and b1_open < c.CHAIN_FLAT_HI:
            if b2_turn is None or not (v2wl[0] <= b2_turn < v2wl[1]):
                continue
        vol3 = s.get("vol3")
        if vol3 is not None and (b3_turn is None
                                 or not (vol3[0] <= b3_turn < vol3[1])):
            continue
        blk = s.get("block_foundation_chg")
        if blk is not None:
            blo, bhi, bcap = blk
            if (foundation_chg is not None and b3_open is not None
                    and blo <= foundation_chg < bhi and b3_open < bcap):
                continue  # 先手小阳×三板温开(v6.2;镜像 tag_point)
        bp10 = s.get("block_pre10")
        if bp10 is not None and pre10_pct is not None and pre10_pct >= bp10:
            continue  # 近10日涨幅透支(v6.3 A2;镜像 tag_point)
        ma10min = s.get("dist_ma10_min")
        if ma10min is not None and (dist_ma10 is None or dist_ma10 < ma10min):
            continue  # 地基破十日线诱多(v7.19 A2;镜像 tag_point)
        ma10max = s.get("dist_ma10_max")
        if ma10max is not None and (dist_ma10 is None or dist_ma10 >= ma10max):
            continue  # 地基已站上十日线=派发(v7.24 C1;镜像 tag_point)
        if _blocked_by_b1_f_turn_ratio(s, b1_f_turn_ratio):
            continue  # 一板换手/地基日换手带(v7.23 A2;镜像 tag_point)
        fpok = s.get("foundation_pose_ok")
        if fpok and foundation_pose not in ("站线上", "骑线"):
            continue  # 地基姿态尺(v6.10 B2/B3;镜像 tag_point)
        banch = s.get("block_anchor")
        if banch is not None and anchor_pos is not None:
            (alo, ahi), adist, aover = banch
            if ((alo <= anchor_pos < ahi and anchor_dist is not None and anchor_dist <= adist)
                    or anchor_pos >= aover):
                continue  # 锚点腿(v6.8 C2;镜像 tag_point)
        out.append(s)
    return out


def _fmt_window(win) -> str:
    lo, hi = win
    if lo <= -90:
        return f"<{hi:g}"
    if hi >= 90:
        return f"≥{lo:g}"
    return f"{lo:g}~{hi:g}"


def action_hint(schemes: list[dict]) -> str | None:
    """出手条件人话(主人定:实时推荐必须提示今天开多少+怎么买)。
    单分支=「今天开6~9.5,涨幅>9%买」;多分支链重叠(C2×A3·B3/B1×转温)=
    条件表「开X按甲>9%买;开Y按乙>9%买」(顺序=归属优先级,与 tag_point 一致)。
    今天开盘档只是候选条件;9:25先定前二,实际等待严格突破+9%后按首个可报价成交。"""
    if not schemes:
        return None
    if len(schemes) == 1:
        s = schemes[0]
        return f"今天开{_scheme_window_text(s)},涨幅>9%买"
    parts = []
    for s in schemes:
        label = f"{s['name']}·{s['sub']}" if s.get("sub") else str(s["name"])
        parts.append(f"开{_scheme_window_text(s)}按{label}>9%买")
    return ";".join(parts)


def scheme_today_window(point: str, auction_pct=None):
    """方案「今天开」窗 (lo, hi);有今开时含下界排除规则一起复核。"""
    schemes = [s for s in contracts.SCHEMES if s["no"] == point]
    if not schemes:
        return None
    if auction_pct is not None:
        for scheme in schemes:
            if scheme_auction_ok(scheme, auction_pct):
                return scheme["today"]
    return schemes[0]["today"]


def _cand_row(s: dict) -> dict:
    """候选分支 → 下发行 {no,sub,name,today,buy}(实时候选展示,2026-10-14)。"""
    lo, hi = s["today"]
    return {"no": str(s["no"]), "sub": s.get("sub"), "name": str(s["name"]),
            "today": [lo, hi], "today_min_exclusive": s.get("today_min_exclusive"),
            "buy": "触板打"}


def entry_candidates(entry: Mapping[str, object]) -> list[dict]:
    """池条目重算强市组全部候选分支(2026-10-14,主人:方案点按竞价
    条件可能有多个,实时推荐显示到 A1·低开等强开 子项级)。

    判定输入池条目已全存(b*_open/b*_turn/pre10_pct/foundation_pose/
    anchor_*/foundation_chg),运行时重算=永远当前 contracts 口径(改窗发版
    后存量池展示不滞后);与物化定型 tag_point 同源(match_schemes 首命中
    即 point),顺序=出手优先级。C2×A3·B3 链重叠票今开落哪个窗就按哪条。"""
    brs = match_schemes(
        str(entry.get("group4") or ""), entry.get("b1_open"),
        entry.get("b2_open"), entry.get("b3_open"),
        b2_turn=entry.get("b2_turn"), b3_turn=entry.get("b3_turn"),
        foundation_chg=entry.get("foundation_chg"),
        pre10_pct=entry.get("pre10_pct"),
        foundation_pose=entry.get("foundation_pose"),
        anchor_pos=entry.get("anchor_pos"), anchor_dist=entry.get("anchor_dist"),
        dist_ma10=entry.get("dist_ma10"), b1_f_turn_ratio=entry.get("b1_f_turn_ratio"))
    return [_cand_row(s) for s in brs]


def entry_weak_candidates(entry: Mapping[str, object]) -> list[dict]:
    """池条目重算弱市组全部候选分支(与 entry_candidates 同构;K4 双子项
    同窗并列展示,首条=weak_point 归属)。K5 通用组常开(v7.17)。"""
    wbrs = match_weak_schemes(
        str(entry.get("group4") or ""), entry.get("b1_open"),
        entry.get("b2_open"), entry.get("b3_open"),
        b1_turn=entry.get("b1_turn"), b2_turn=entry.get("b2_turn"),
        b3_turn=entry.get("b3_turn"),
        foundation_chg=entry.get("foundation_chg"),
        prev_wave60=entry.get("prev_wave60"), dist_h60=entry.get("dist_h60"),
        b1_type=entry.get("b1_type"), b2_type=entry.get("b2_type"),
        b3_type=entry.get("b3_type"), dist_ma10=entry.get("dist_ma10"),
        buy_price=trigger_9pct(float(entry["prev_close"])),
        b1_f_turn_ratio=entry.get("b1_f_turn_ratio"))
    return [_cand_row(s) for s in wbrs]


def static_avoid(point: str, group4: str, b1_open, b2_open, pre3_pct,
                 buy_price=None, n_board=None, b2_turn=None, b3_turn=None) -> str:
    """静态回避原因(v7.34 高价锁仓庄股:买价≥45元×决策板换手<3% 命中也不买;
    二接三看二板换手/三接四看三板换手。低价锁仓=K10肥腿不拦、高价放量不拦。
    旧「半温不火/追高透支」两条 v3.0 废止为 miss 池观察注记,见 contracts.AVOID_OBSERVE)。"""
    if buy_price is not None and n_board in (2, 3):
        turn = b2_turn if n_board == 2 else b3_turn
        if (float(buy_price) >= contracts.HIGH_PRICE_LOCK_MIN
                and turn is not None and float(turn) < contracts.HIGH_PRICE_LOCK_TURN):
            return contracts.HIGH_PRICE_LOCK_TEXT
    return ""


def compute_pool(data_date: date | None = None) -> dict[str, object]:
    """以 data_date(默认最新日线日)为 T-1 计算次日池(2/3连板全量+链式方案候选打标)。

    返回 {data_date, exec_date, rules_version, mkt_lim_tm1, entries, filter_stats}。
    """
    engine = get_engine()
    if data_date is None:
        data_date = latest_daily_date()
    if data_date is None:
        return {"data_date": None, "exec_date": None, "mkt_lim_tm1": None, "entries": [],
                "rules_version": contracts.HPR_RULES_VERSION,
                "filter_stats": {"error": "no_daily_bars"}}
    window_start = data_date - timedelta(days=_LOOKBACK_CAL_DAYS)

    bars = pd.read_sql(
        select(
            schema.stock_daily_bars.c.vt_symbol,
            schema.stock_daily_bars.c.trade_date,
            schema.stock_daily_bars.c.open_price,
            schema.stock_daily_bars.c.high_price,
            schema.stock_daily_bars.c.low_price,
            schema.stock_daily_bars.c.close_price,
            schema.stock_daily_bars.c.volume,
            schema.stock_daily_bars.c.turnover_rate,
        ).where(schema.stock_daily_bars.c.trade_date >= window_start,
                schema.stock_daily_bars.c.trade_date <= data_date),
        engine, parse_dates=["trade_date"],
    )
    universe = load_universe(engine)
    stats: dict[str, int] = {"bars_rows": int(len(bars))}
    if bars.empty or universe.empty:
        return {"data_date": data_date.isoformat(), "exec_date": None, "mkt_lim_tm1": None,
                "entries": [], "rules_version": contracts.HPR_RULES_VERSION,
                "filter_stats": {**stats, "error": "empty_source"}}

    name_map = universe.set_index("vt_symbol")["name"]
    bars = bars[bars["vt_symbol"].isin(set(universe["vt_symbol"]))].copy()
    bars = derive_daily(bars)
    pair_leaders = pair_rule.board3_pair_leaders(bars)
    triple_leaders = ladder_rule.high3_low_turnover(bars)
    triple = triple_leaders.get(pd.Timestamp(data_date))
    stats["eligible_universe"] = int(len(universe))

    mkt_prev = bars.loc[bars["trade_date"] == pd.Timestamp(data_date), "is_lim"].sum()
    stats["mkt_lim_tm1"] = int(mkt_prev)

    triple_code = str(triple["vt_symbol"]) if triple else None
    last = bars[(bars["trade_date"] == pd.Timestamp(data_date))
                & (bars["streak"].isin([2, 3]) | bars["vt_symbol"].eq(triple_code))]
    stats["pool_raw"] = int(len(last))

    ctx = make_ctx(bars)
    entries: list[dict[str, object]] = []
    n_actionable = 0
    for row in last.itertuples():
        i_last = int(row.Index)
        n_board = int(row.streak)
        rec = static_fields(ctx, i_last, n_board)
        if rec is None:
            continue
        yang = bool(rec["foundation_yang"])
        group4 = ((("二接三" if n_board == 2 else "三接四") if n_board in (2, 3)
                   else f"{n_board}接{n_board + 1}") + ("阳" if yang else "阴"))
        point = tag_point(group4, rec.get("b1_open"), rec.get("b2_open"),
                          rec.get("b3_open"), b2_turn=rec.get("b2_turn"),
                          b3_turn=rec.get("b3_turn"),
                          foundation_chg=rec.get("foundation_chg"),
                          pre10_pct=rec.get("pre10_pct"),
                          foundation_pose=rec.get("foundation_pose"),
                          anchor_pos=rec.get("anchor_pos"),
                          anchor_dist=rec.get("anchor_dist"), dist_ma10=rec.get("dist_ma10"),
                          b1_f_turn_ratio=rec.get("b1_f_turn_ratio"))
        avoid = static_avoid(point, group4, rec.get("b1_open"),
                             rec.get("b2_open"), rec.get("pre3_pct"),
                             buy_price=trigger_9pct(float(row.close_price)),
                             n_board=n_board,
                             b2_turn=rec.get("b2_turn"), b3_turn=rec.get("b3_turn"))
        triple_candidate = bool(triple and triple["vt_symbol"] == str(row.vt_symbol))
        if triple_candidate and not avoid and n_board == 3:
            avoid = static_avoid(
                ladder_rule.TRIPLE_POINT, group4, rec.get("b1_open"), rec.get("b2_open"),
                rec.get("pre3_pct"),
                buy_price=trigger_9pct(float(row.close_price)),
                n_board=n_board, b2_turn=rec.get("b2_turn"), b3_turn=rec.get("b3_turn"))
        actionable = point != "—" and not avoid
        n_actionable += int(actionable)
        # 候选=链条件已命中,今天开窗(竞价定型后对照;顶格≥9.5不命中)。
        # 多分支按链定位全部候选分支(曾按编号取首分支窗——冒泡转弱/
        # C2一字系/B3温开竞价门全错;且 C2×A3·B3、B1 转温链重叠票今开落次方案窗时
        # 被误判 skipped_auction)→ 竞价门=全部候选窗,出手条件=条件表
        branches = match_schemes(group4, rec.get("b1_open"), rec.get("b2_open"),
                                 rec.get("b3_open"), b2_turn=rec.get("b2_turn"),
                                 b3_turn=rec.get("b3_turn"),
                                 foundation_chg=rec.get("foundation_chg"),
                                 pre10_pct=rec.get("pre10_pct"),
                                 foundation_pose=rec.get("foundation_pose"),
                                 anchor_pos=rec.get("anchor_pos"),
                                 anchor_dist=rec.get("anchor_dist"), dist_ma10=rec.get("dist_ma10"),
                                 b1_f_turn_ratio=rec.get("b1_f_turn_ratio")) if point != "—" else []
        wins = [s["today"] for s in branches]
        gate = ",".join(_gate_token(s) for s in branches) or None
        # 弱市组候选(v7.1 动态口诀组):链级打标,当前组=weak/both 时才出手
        # (get_live/live_scan 按当前组过滤);竞价门=候选条目 today 并集
        weak_branches = match_weak_schemes(
            group4, rec.get("b1_open"), rec.get("b2_open"), rec.get("b3_open"),
            b1_turn=rec.get("b1_turn"), b2_turn=rec.get("b2_turn"),
            b3_turn=rec.get("b3_turn"), foundation_chg=rec.get("foundation_chg"),
            prev_wave60=rec.get("prev_wave60"), dist_h60=rec.get("dist_h60"),
            b1_type=rec.get("b1_type"), b2_type=rec.get("b2_type"),
            b3_type=rec.get("b3_type"), dist_ma10=rec.get("dist_ma10"),
            buy_price=trigger_9pct(float(row.close_price)),
            b1_f_turn_ratio=rec.get("b1_f_turn_ratio"))
        weak_point = str(weak_branches[0]["no"]) if weak_branches else "—"
        weak_wins: list[tuple[float, float]] = []
        for s in weak_branches:
            w = tuple(s["today"])  # type: ignore[arg-type]
            if w not in weak_wins:
                weak_wins.append(w)
        weak_gate = ",".join(f"today_{w[0]:g}_{w[1]:g}" for w in weak_wins) or None
        pair = pair_leaders.get(pd.Timestamp(data_date)) if n_board == 3 else None
        pair_candidate = bool(pair and pair["vt_symbol"] == str(row.vt_symbol))
        # S1 只在原强/弱口诀都未命中时占编号;原命中保留原编号,另带两票字段。
        pair_action_hint = None
        if pair_candidate and point == "—" and weak_point == "—":
            point = pair_rule.PAIR_POINT
            branches = []
            wins = [(pair_rule.PAIR_OPEN_LO, pair_rule.PAIR_OPEN_HI)]
            gate = f"today_{pair_rule.PAIR_OPEN_LO:g}_{pair_rule.PAIR_OPEN_HI:g}"
            pair_action_hint = pair_rule.pair_action_hint()
            actionable = not avoid
            n_actionable += int(actionable)
        if triple_candidate and point == "—" and weak_point == "—":
            point = ladder_rule.TRIPLE_POINT
            branches = []
            wins = [(ladder_rule.TRIPLE_OPEN_LO, ladder_rule.TRIPLE_OPEN_HI)]
            gate = f"today_{ladder_rule.TRIPLE_OPEN_LO:g}_{ladder_rule.TRIPLE_OPEN_HI:g}"
            pair_action_hint = "三高位一板换手最低;今开3~4.5且高于二板均开,涨幅>9%买"
            actionable = not avoid
            n_actionable += int(actionable)
        prev_close = float(row.close_price)
        entries.append({
            "vt_symbol": str(row.vt_symbol),
            "name": str(name_map.get(row.vt_symbol) or ""),
            "group4": group4,
            "n_board": n_board,
            "point": point,
            "level": contracts.POINT_LEVELS.get(point, "—"),
            "actionable": actionable,
            "avoid_static": avoid or None,
            "auction_gate": gate,
            "action_hint": pair_action_hint or action_hint(branches),
            "today_windows": [[w[0], w[1]] for w in wins],
            "weak_point": weak_point,
            "weak_label": contracts.WEAK_POINT_LABELS.get(weak_point, "—"),
            "weak_gate": weak_gate,
            "weak_hint": action_hint(weak_branches) if weak_branches else None,
            "weak_windows": [[w[0], w[1]] for w in weak_wins],
            "prev_close": prev_close,
            "limit_price": round(prev_close * 1.10 + 1e-9, 2),
            "foundation_yang": yang,
            "foundation_chg": rec["foundation_chg"],
            "dist_h60": rec["dist_h60"],
            "ma_state": rec["ma_state"],
            "dist_ma10": rec["dist_ma10"],
            "prior_height": rec["prior_height"],
            "prior_gap": rec["prior_gap"],
            "prev_wave60": rec["prev_wave60"],
            "prev_wave120": rec["prev_wave120"],
            "chain": rec["chain"],
            "b1_type": rec.get("b1_type"),
            "b2_type": rec.get("b2_type"),
            "b3_type": rec.get("b3_type"),
            "b1_open": rec.get("b1_open"),
            "b2_open": rec.get("b2_open"),
            "b3_open": rec.get("b3_open"),
            "b1_turn": rec.get("b1_turn"),
            "b2_turn": rec.get("b2_turn"),
            # v7.1 修存量缺列:盘中竞价复核(tag_point/tag_weak)三板换手窗要读它,
            # 此前池条目没存→C2/C3 复核时 vol3 拿不到被误判「—」
            "b3_turn": rec.get("b3_turn"),
            "turn_grad": rec["turn_grad"],
            "b1_f_turn_ratio": rec.get("b1_f_turn_ratio"),
            "pre3_pct": rec.get("pre3_pct"),
            "pre20_pct": rec.get("pre20_pct"),
            "pre10_pct": rec.get("pre10_pct"),
            "foundation_ma20_gap": rec.get("foundation_ma20_gap"),
            "foundation_pose": rec.get("foundation_pose"),
            "anchor_pos": rec.get("anchor_pos"),
            "anchor_dist": rec.get("anchor_dist"),
            "mkt_lim_tm1": int(mkt_prev),
            "pair_candidate": pair_candidate,
            "pair_gate": "today_0_4" if pair_candidate else None,
            "pair_other_vt_symbol": pair["other_vt_symbol"] if pair_candidate and pair else None,
            "pair_other_b1_turn": pair["other_b1_turn"] if pair_candidate and pair else None,
            "pair_b1_turn": pair["b1_turn"] if pair_candidate and pair else None,
            "triple_candidate": triple_candidate,
        })
    stats["actionable"] = n_actionable
    stats["pool_S1"] = sum(1 for e in entries if e["pair_candidate"])
    stats["act_S1"] = sum(1 for e in entries if e["point"] == pair_rule.PAIR_POINT and e["actionable"])
    stats["pool_S3"] = sum(1 for e in entries if e["triple_candidate"])
    stats["act_S3"] = sum(1 for e in entries
                          if e["point"] == ladder_rule.TRIPLE_POINT and e["actionable"])
    stats["weak_pool"] = sum(1 for e in entries if e["weak_point"] != "—")
    for pk in contracts.POINT_KEYS:
        stats[f"pool_{pk}"] = sum(1 for e in entries if e["point"] == pk)
        stats[f"act_{pk}"] = sum(1 for e in entries if e["point"] == pk and e["actionable"])
    entries.sort(key=lambda e: (str(e["group4"]), str(e["point"]), str(e["vt_symbol"])))
    return {
        "data_date": data_date.isoformat(),
        "exec_date": next_weekday(data_date).isoformat(),
        "rules_version": contracts.HPR_RULES_VERSION,
        "mkt_lim_tm1": int(mkt_prev),
        "entries": entries,
        "filter_stats": stats,
    }
