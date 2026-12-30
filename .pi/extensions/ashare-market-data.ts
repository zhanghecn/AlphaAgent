/**
 * A股龙头接力打板复盘 · 取数工具（只读，全部为免费公开接口）
 *
 * - lianban_review / sector_fund_flow → AlphaAgent 本地 API（默认 http://localhost:8080，可用环境变量 ALPHAAGENT_API_BASE 覆盖）
 * - limit_pools          → 东方财富 push2ex 涨停池 / 炸板池 / 跌停池 + 封板率 / 晋级率 / 昨日涨停溢价 / 两市成交额
 * - stock_bars           → 东方财富 push2his 不复权日K（失败回退腾讯 fqkline）+ 严格连板 / N天M板 / 反包结构 / 明日涨停价
 * - stock_quotes         → 腾讯 qt.gtimg.cn 批量实时行情
 * - stock_announcements  → 东方财富公告列表 + 风险关键词
 * - stock_lhb            → 东方财富龙虎榜
 * - stock_candidates     → 批量候选深查（≤12 只并发：日K结构 + 风险公告 + 龙虎榜摘要）
 * - pre_reversal_pool    → 本地预反包/预启动候选池（入口 B：D 日未涨停但近 N 日有涨停的主板非 ST 股企稳特征）
 * - news_search          → 东方财富资讯搜索（标题/来源/精确到秒发布时间/摘要，严格按 date 截断防未来函数）
 *
 * 本机 HTTP(S)_PROXY 对 push2his 不通、直连对 push2 不通；Node fetch 默认不走代理，因此这里直接 fetch 并按上表选源。
 * （push2his 偶发断连时自动回退腾讯 newfqkline 不复权日K，含成交额/换手率；两市成交额亦统一用腾讯口径。）
 */
import { Type } from "@earendil-works/pi-ai";
import { defineTool, type ExtensionAPI } from "@earendil-works/pi-coding-agent";

const API_BASE = (process.env.ALPHAAGENT_API_BASE ?? "http://localhost:8080").replace(/\/+$/, "");
const UA =
	"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36";
const TZ = "Asia/Shanghai";
const EM_UT = "7eea3edcaed734bea9cbfc24409ed989";

type Json = Record<string, any>;
interface Bar {
	d: string;
	o: number;
	c: number;
	h: number;
	l: number;
	vol: number;
	amt: number;
	amp: number;
	pct: number;
	to: number;
}

/* ---------- 通用 ---------- */
function ok(payload: unknown) {
	const text = typeof payload === "string" ? payload : JSON.stringify(payload);
	return { content: [{ type: "text" as const, text }], details: {} };
}
function missing(err: unknown) {
	const reason = err instanceof Error ? err.message : String(err);
	return ok({ error: "数据缺失", reason });
}
async function run<T>(fn: () => Promise<T>) {
	try {
		return ok(await fn());
	} catch (err) {
		return missing(err);
	}
}
function normalizeCutoffDate(input?: string | null): string | null {
	if (!input) return null;
	const clean = String(input).trim().replace(/(\d{4})(\d{2})(\d{2})/, "$1-$2-$3");
	if (!/^\d{4}-\d{2}-\d{2}$/.test(clean)) throw new Error(`复盘基准日格式无效: ${input}（应为 YYYY-MM-DD）`);
	return clean;
}

async function fetchJson(url: string, headers: Record<string, string> = {}, timeoutMs = 15000): Promise<any> {
	const body = await fetchText(url, "utf-8", headers, timeoutMs);
	return JSON.parse(body);
}
async function fetchText(
	url: string,
	encoding = "utf-8",
	headers: Record<string, string> = {},
	timeoutMs = 15000,
): Promise<string> {
	let lastErr: unknown;
	for (let attempt = 0; attempt < 3; attempt++) {
		try {
			const res = await fetch(url, {
				headers: { "User-Agent": UA, ...headers },
				signal: AbortSignal.timeout(timeoutMs),
			});
			if (!res.ok) throw new Error(`HTTP ${res.status} ${new URL(url).host}${new URL(url).pathname}`);
			return new TextDecoder(encoding).decode(await res.arrayBuffer());
		} catch (err) {
			lastErr = err;
			if (attempt < 2) await new Promise((r) => setTimeout(r, 400 * (attempt + 1)));
		}
	}
	throw lastErr instanceof Error ? lastErr : new Error(String(lastErr));
}
const r2 = (x: number) => Math.round(x * 100) / 100;
const num = (v?: string | number | null): number | null => {
	if (v == null || v === "") return null;
	const x = Number(v);
	return Number.isFinite(x) ? x : null;
};
const yi = (v?: number | null) => (v == null ? null : r2(v / 1e8));
const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
function median(xs: number[]): number | null {
	if (!xs.length) return null;
	const s = [...xs].sort((a, b) => a - b);
	const m = s.length >> 1;
	return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}
const rate = (promoted: number, base: number) => (base ? r2(promoted / base) : null);

/* ---------- 时间（Asia/Shanghai） ---------- */
const ymdFmt = new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" });
const timeFmt = new Intl.DateTimeFormat("en-GB", {
	timeZone: TZ,
	hour: "2-digit",
	minute: "2-digit",
	second: "2-digit",
	hour12: false,
});
const todayYmd = () => ymdFmt.format(new Date()).replace(/-/g, "");
const nowStamp = () => `${ymdFmt.format(new Date())} ${timeFmt.format(new Date())}`;
const isoDate = (ymd: string) => `${ymd.slice(0, 4)}-${ymd.slice(4, 6)}-${ymd.slice(6, 8)}`;
function toYmd(input?: string): string {
	if (!input) return todayYmd();
	const digits = input.replace(/\D/g, "");
	if (digits.length !== 8) throw new Error(`日期格式错误: ${input}（需 YYYYMMDD 或 YYYY-MM-DD）`);
	return digits;
}
const asUtc = (ymd: string) => new Date(`${isoDate(ymd)}T00:00:00Z`);
const weekdayOf = (ymd: string) => asUtc(ymd).getUTCDay();
function shiftYmd(ymd: string, delta: number): string {
	const d = asUtc(ymd);
	d.setUTCDate(d.getUTCDate() + delta);
	return d.toISOString().slice(0, 10).replace(/-/g, "");
}
function shiftTradingYmd(ymd: string): string {
	let cur = shiftYmd(ymd, -1);
	while (weekdayOf(cur) === 0 || weekdayOf(cur) === 6) cur = shiftYmd(cur, -1);
	return cur;
}
function isTradingNow(): boolean {
	const wd = weekdayOf(todayYmd());
	if (wd === 0 || wd === 6) return false;
	const [h, m] = timeFmt.format(new Date()).split(":").map(Number);
	const minutes = h * 60 + m;
	return minutes >= 9 * 60 + 30 && minutes <= 15 * 60;
}
function fmtClock(v?: number | null): string | null {
	if (v == null) return null;
	const s = String(v).padStart(6, "0");
	return `${s.slice(0, 2)}:${s.slice(2, 4)}:${s.slice(4, 6)}`;
}

/* ---------- 代码 / 市场 ---------- */
function normCode(input: string): string {
	const m = input.replace(/\s/g, "").match(/\d{6}/);
	if (!m) throw new Error(`股票代码无效: ${input}`);
	return m[0];
}
const emSecid = (code: string) => (/^[69]/.test(code) ? `1.${code}` : `0.${code}`);
const tcSymbol = (code: string) => (/^[69]/.test(code) ? `sh${code}` : `sz${code}`);
function boardOf(code: string, name: string): string {
	const st = /ST/.test(name ?? "") ? "ST" : "";
	if (/^30/.test(code)) return st || "创业板(20cm)";
	if (/^68/.test(code)) return st || "科创板(20cm)";
	if (/^[48]/.test(code)) return st || "北交所(30cm)";
	if (/^00/.test(code)) return `${st || "深主板"}(${st ? "5%" : "10%"})`;
	if (/^60/.test(code)) return `${st || "沪主板"}(${st ? "5%" : "10%"})`;
	return "其他";
}
// 精确到整数分的四舍五入（避免 2.675*1.1 之类浮点误差及银行家舍入）
const roundLimit = (price: number, ratioTenths: number) =>
	Math.floor((Math.round(price * 100) * ratioTenths) / 10 + 0.5) / 100;
const limitUpPrice = (prevClose: number, name: string) =>
	roundLimit(prevClose, /ST/.test(name ?? "") ? 10.5 : 11);
const limitDownPrice = (close: number, name: string) =>
	roundLimit(close, /ST/.test(name ?? "") ? 9.5 : 9);

/* ---------- 东方财富：涨停 / 炸板 / 跌停池 ---------- */
async function emPool(kind: "ZTPool" | "ZBPool" | "DTPool", ymd: string): Promise<Json[]> {
	const sort = kind === "DTPool" ? "fund" : "fbt";
	const url = `https://push2ex.eastmoney.com/getTopic${kind}?ut=${EM_UT}&dpt=wz.ztzt&Pageindex=0&pagesize=320&sort=${sort}%3Aasc&date=${ymd}&_=${Date.now()}`;
	const d = await fetchJson(url, { Referer: "https://quote.eastmoney.com/ztb/detail" });
	return d?.data?.pool ?? [];
}
const ARCHIVE_CACHE = new Map<string, Json[]>();

async function localArchivePool(kind: "ZTPool" | "ZBPool" | "DTPool", ymd: string): Promise<Json[]> {
	const key = `${kind}:${ymd}`;
	if (ARCHIVE_CACHE.has(key)) return ARCHIVE_CACHE.get(key)!;
	try {
		const d = await fetchJson(`${API_BASE}/api/lianban/pool-archive?date=${isoDate(ymd)}`, {}, 15000);
		const rows: Json[] = d?.data?.pools?.[kind] ?? [];
		ARCHIVE_CACHE.set(key, rows);
		return rows;
	} catch {
		return [];
	}
}

async function poolRows(kind: "ZTPool" | "ZBPool" | "DTPool", ymd: string): Promise<Json[]> {
	const online = await emPool(kind, ymd).catch(() => []);
	if (online.length) return online;
	return localArchivePool(kind, ymd);
}

async function resolveTradingYmd(ymd: string, explicit: boolean): Promise<{ ymd: string; note?: string }> {
	let cur = ymd;
	for (let i = 0; i < 10; i++) {
		if ((await poolRows("ZTPool", cur)).length) {
			const note = cur === ymd ? undefined : `${isoDate(ymd)} 无涨停池数据（非交易日或未开盘），已回退到最近交易日 ${isoDate(cur)}`;
			return { ymd: cur, note };
		}
		if (explicit) throw new Error(`${isoDate(ymd)} 无涨停池数据（非交易日，东财在线池与本地归档池均无）`);
		cur = shiftTradingYmd(cur);
	}
	throw new Error("近 10 个交易日内未找到涨停池数据");
}
async function prevTradingYmd(ymd: string): Promise<string> {
	let cur = ymd;
	for (let i = 0; i < 10; i++) {
		cur = shiftTradingYmd(cur);
		if ((await poolRows("ZTPool", cur)).length) return cur;
	}
	throw new Error("未找到上一交易日涨停池");
}

/* ---------- 腾讯：批量实时行情（GBK） ---------- */
async function tcFields(symbols: string[]): Promise<Map<string, string[]>> {
	const out = new Map<string, string[]>();
	for (let i = 0; i < symbols.length; i += 50) {
		const chunk = symbols.slice(i, i + 50);
		const body = await fetchText(`https://qt.gtimg.cn/q=${chunk.join(",")}`, "gbk", {
			Referer: "https://gu.qq.com/",
		});
		for (const line of body.split("\n")) {
			const m = line.match(/v_(\w+)="([^"]*)"/);
			if (m) out.set(m[1], m[2].split("~"));
		}
	}
	return out;
}
function parseStockQuote(f: string[]): Json {
	return {
		c: f[2],
		n: f[1],
		price: num(f[3]),
		pct: num(f[32]),
		open: num(f[5]),
		high: num(f[33]),
		low: num(f[34]),
		prev_close: num(f[4]),
		amt_yi: num(f[37]) != null ? r2(Number(f[37]) / 1e4) : null,
		turnover: num(f[38]),
		ltsz_yi: num(f[44]),
		mcap_yi: num(f[45]),
		pe: num(f[39]),
		pb: num(f[46]),
		limit_up: num(f[47]),
		limit_down: num(f[48]),
		vol_ratio: num(f[49]),
		time: f[30] ?? null,
	};
}
async function indexTurnover(targetYmd?: string): Promise<{ today_yi: number | null; avg5_yi: number | null }> {
	const targetIso = targetYmd ? isoDate(targetYmd) : null;
	let today: number | null = null;
	try {
		if (targetIso) {
			const hist = await historicalIndexAmounts(45);
			today = hist.get(targetIso) != null ? r2(hist.get(targetIso)!) : null;
		} else {
			const f = (await tcFields(["sh000001", "sz399106"])).values();
			let sum = 0;
			for (const row of f) {
				const amt = num(row[37]);
				if (amt == null) throw new Error("指数成交额字段为空");
				sum += amt / 1e4;
			}
			today = r2(sum);
		}
	} catch {
		today = null;
	}
	let avg5: number | null = null;
	try {
		const perDay = await historicalIndexAmounts(targetIso ? 45 : 8);
		const cutoffUpper = targetIso ?? isoDate(todayYmd());
		const days = [...perDay.keys()].filter((day) => day < cutoffUpper).sort();
		const prev5 = days.slice(-5).map((day) => perDay.get(day)!);
		avg5 = prev5.length === 5 ? r2(mean(prev5)!) : null;
	} catch {
		avg5 = null;
	}
	return { today_yi: today, avg5_yi: avg5 };
}

async function historicalIndexAmounts(lmt: number): Promise<Map<string, number>> {
	// 上证指数(sh000001)+深证综指(sz399106)成交额合计（腾讯 newfqkline 第 8 列，单位万元→亿元），按日聚合
	const perDay = new Map<string, number>();
	for (const sym of ["sh000001", "sz399106"]) {
		const body = await fetchText(
			`https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get?param=${sym},day,,,${lmt},`,
			"utf-8",
			{ Referer: "https://gu.qq.com/" },
		);
		const rows: any[][] = JSON.parse(body)?.data?.[sym]?.day ?? [];
		if (!rows.length) throw new Error(`腾讯指数日K无数据: ${sym}`);
		for (const r of rows) {
			const day = String(r[0]);
			const amtWan = num(r[8]);
			if (day && amtWan != null) perDay.set(day, (perDay.get(day) ?? 0) + amtWan / 1e4);
		}
	}
	return perDay;
}

/* ---------- 东方财富 / 腾讯：不复权日K ---------- */
async function emKline(code: string, days: number): Promise<{ name: string; dktotal: number | null; bars: Bar[]; source: string }> {
	const url = `https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=${emSecid(code)}&ut=${EM_UT}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61&klt=101&fqt=0&beg=0&end=20500101&lmt=${days}&_=${Date.now()}`;
	const d = await fetchJson(url, { Referer: "https://quote.eastmoney.com/" });
	const data = d?.data;
	if (!data?.klines?.length) throw new Error("东财日K无数据");
	const bars: Bar[] = data.klines.map((k: string) => {
		const p = k.split(",");
		return { d: p[0], o: +p[1], c: +p[2], h: +p[3], l: +p[4], vol: +p[5], amt: +p[6], amp: +p[7], pct: +p[8], to: +p[10] };
	});
	return { name: data.name ?? code, dktotal: data.dktotal ?? null, bars, source: "东方财富 push2his 不复权(fqt=0)" };
}
async function tcKline(code: string, days: number): Promise<{ name: string; dktotal: number | null; bars: Bar[]; source: string }> {
	const sym = tcSymbol(code);
	const body = await fetchText(`https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get?param=${sym},day,,,${days + 2},`, "utf-8", {
		Referer: "https://gu.qq.com/",
	});
	const d = JSON.parse(body)?.data?.[sym];
	const rows: any[][] = d?.day ?? d?.qfqday ?? [];
	if (!rows.length) throw new Error("腾讯日K无数据");
	const all: Bar[] = rows.map((p, i) => {
		const prev = i > 0 ? Number(rows[i - 1][2]) : NaN;
		const c = Number(p[2]);
		const h = Number(p[3]);
		const l = Number(p[4]);
		const amtWan = num(p[8]);
		return {
			d: p[0],
			o: +p[1],
			c,
			h,
			l,
			vol: +p[5],
			amt: amtWan != null ? amtWan * 1e4 : NaN,
			amp: prev > 0 ? r2(((h - l) / prev) * 100) : NaN,
			pct: prev > 0 ? r2((c / prev - 1) * 100) : NaN,
			to: num(p[7]) ?? NaN,
		};
	});
	const bars = all.slice(-days);
	return { name: d?.qt?.[sym]?.[1] ?? code, dktotal: null, bars, source: "腾讯 newfqkline 不复权" };
}

/** 严格连板、近10日 N天M板、反包结构（以最后一根K为"今日"）。 */
function analyzeStructure(bars: Bar[], name: string) {
	const n = bars.length;
	if (n < 2) throw new Error("日K不足两根");
	const isLu = (i: number) => i >= 1 && bars[i].c >= limitUpPrice(bars[i - 1].c, name) - 1e-6;
	const lastIsLu = isLu(n - 1);
	let lbc = 0;
	for (let i = n - 1; i >= 1 && isLu(i); i--) lbc++;
	let lbcPrev = 0;
	for (let i = n - 2; i >= 1 && isLu(i); i--) lbcPrev++;
	const winStart = Math.max(1, n - 10);
	const luIdx: number[] = [];
	for (let i = winStart; i < n; i++) if (isLu(i)) luIdx.push(i);
	const stat10 =
		luIdx.length >= 2
			? `${luIdx[luIdx.length - 1] - luIdx[0] + 1}天${luIdx.length}板`
			: luIdx.length === 1
				? "近10日仅1板"
				: "近10日无涨停";
	const prev = bars[n - 2];
	const pp = bars[n - 3];
	const prevIsLu = isLu(n - 2);
	let recentLu = false;
	for (let i = Math.max(1, n - 11); i <= n - 2; i++) if (isLu(i)) recentLu = true;
	const last = bars[n - 1];
	// 反包只对"昨日未涨停"有意义；昨日一字/涨停后今日再板属于连板接力，不算反包。
	const fanbao = {
		今日涨停: lastIsLu,
		昨日涨停: prevIsLu,
		实体反包: lastIsLu && !prevIsLu && prev.c < prev.o && last.c > prev.o,
		全反包: lastIsLu && !prevIsLu && last.c >= prev.h,
		断板反包: lastIsLu && !prevIsLu && recentLu,
		炸板反包: lastIsLu && !prevIsLu && !!pp && prev.h >= limitUpPrice(pp.c, name) && last.c > prev.h,
	};
	return {
		lbc,
		lbc_as_of_prev_close: lbcPrev,
		last_bar_is_limit_up: lastIsLu,
		stat_10d: stat10,
		fanbao,
		levels: {
			close: last.c,
			open: last.o,
			high: last.h,
			low: last.l,
			prev_close: prev.c,
			prev_open: prev.o,
			prev_high: prev.h,
			prev_low: prev.l,
			limit_up_today: limitUpPrice(prev.c, name),
			limit_up_next: limitUpPrice(last.c, name),
			limit_down_next: limitDownPrice(last.c, name),
		},
	};
}

/* ---------- 东方财富：公告 / 龙虎榜 ---------- */
const RISK_WORDS = ["减持", "解禁", "问询", "关注函", "监管", "立案", "处罚", "澄清", "异动", "亏损", "预亏", "退市", "停牌", "核查", "警示", "诉讼", "冻结", "质押"];
function parseDisplayTime(raw: unknown, fallbackDate: string): string {
	const s = String(raw ?? "").trim();
	// 东财格式 "2026-12-28 18:03:46:821" → 取到分钟 "2026-12-28 18:03"
	const m = s.match(/(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})/);
	if (m) return `${m[1]} ${m[2]}`;
	return `${fallbackDate} 00:00`;
}
async function emAnnouncements(code: string, days: number, winStartIso?: string, endIso?: string) {
	// 有窗口时服务端按 [winStart-1, end+1] 拉公告（前后放宽1天覆盖跨日落款偏移），再用 display_time 精确过滤 [winStart 00:00, end 23:59]
	let extra = "";
	if (winStartIso && endIso) {
		const b = isoDate(shiftYmd(winStartIso.replace(/-/g, ""), -1));
		const e = isoDate(shiftYmd(endIso.replace(/-/g, ""), 1));
		extra = `&begin_time=${b}&end_time=${e}`;
	}
	const url = `https://np-anotice-stock.eastmoney.com/api/security/ann?sr=-1&page_size=100&page_index=1&ann_type=A&client_source=web&stock_list=${code}${extra}`;
	const d = await fetchJson(url, { Referer: "https://data.eastmoney.com/" });
	const cutoffLower = winStartIso ? `${winStartIso} 00:00` : `${isoDate(shiftYmd(todayYmd(), -days))} 00:00`;
	const cutoffUpper = endIso ? `${endIso} 23:59` : nowStamp();
	const items = ((d?.data?.list ?? []) as Json[])
		.map((x) => {
			const date = String(x.notice_date ?? "").slice(0, 10);
			const publish_time = parseDisplayTime(x.display_time, date);
			const title = String(x.title ?? "");
			return { publish_time, date, title, risk: RISK_WORDS.filter((w) => title.includes(w)) };
		})
		.filter((x) => x.publish_time >= cutoffLower && x.publish_time <= cutoffUpper)
		.sort((a, b) => (a.publish_time < b.publish_time ? 1 : -1));
	return {
		code, window_days: days,
		basis: "publish_time（东财 display_time 实际发布时间，非次日落款日期）",
		has_risk: items.some((x) => x.risk.length), items,
	};
}
async function emLhb(code: string, days: number) {
	const from = isoDate(shiftYmd(todayYmd(), -days));
	const to = isoDate(todayYmd());
	const filter = encodeURIComponent(`(SECURITY_CODE="${code}")(TRADE_DATE>='${from}')(TRADE_DATE<='${to}')`);
	const url = `https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_DAILYBILLBOARD_DETAILSNEW&columns=SECURITY_CODE,SECURITY_NAME_ABBR,TRADE_DATE,EXPLANATION,CLOSE_PRICE,CHANGE_RATE,BILLBOARD_NET_AMT,BILLBOARD_BUY_AMT,BILLBOARD_SELL_AMT&filter=${filter}&pageSize=50&sortColumns=TRADE_DATE&sortTypes=-1&_=${Date.now()}`;
	const d = await fetchJson(url, { Referer: "https://data.eastmoney.com/" });
	const rows = ((d?.result?.data ?? []) as Json[]).filter((x) => String(x.SECURITY_CODE ?? "") === code);
	const byDate = new Map<string, Json>();
	for (const x of rows) {
		const day = String(x.TRADE_DATE).slice(0, 10);
		const cur = byDate.get(day) ?? {
			date: day,
			name: x.SECURITY_NAME_ABBR,
			close: x.CLOSE_PRICE,
			pct: x.CHANGE_RATE,
			net_yi: yi(x.BILLBOARD_NET_AMT),
			buy_yi: yi(x.BILLBOARD_BUY_AMT),
			sell_yi: yi(x.BILLBOARD_SELL_AMT),
			reasons: [] as string[],
		};
		const reason = String(x.EXPLANATION ?? "");
		if (reason && !cur.reasons.includes(reason)) cur.reasons.push(reason);
		byDate.set(day, cur);
	}
	return { code, window_days: days, items: [...byDate.values()], note: byDate.size ? undefined : `近 ${days} 天未上龙虎榜` };
}

/* ---------- 本地 AlphaAgent API ---------- */
function compactLadderStock(s: Json): string {
	return [
		`${s.name}(${normCode(String(s.vt_symbol))}) ${s.limit_up_count}板`,
		s.limit_stat_days != null && s.limit_stat_boards != null ? `${s.limit_stat_days}天${s.limit_stat_boards}板` : null,
		s.first_limit_time ? `首封${s.first_limit_time}` : null,
		s.last_limit_time ? `末封${s.last_limit_time}` : null,
		s.break_count != null ? `炸${s.break_count}次` : null,
		s.limit_amount != null ? `封单${yi(s.limit_amount)}亿` : null,
		s.is_reverse ? "反包" : null,
		s.is_one_word ? "一字" : null,
		s.close_price != null ? `收${s.close_price}` : null,
		s.change_pct != null ? `(${r2(s.change_pct)}%)` : null,
		s.industry ?? null,
	]
		.filter(Boolean)
		.join(" ");
}
async function lianbanReview(date?: string) {
	const day = isoDate(toYmd(date));
	const d = await fetchJson(`${API_BASE}/api/lianban/review?date=${day}`, {}, 30000);
	if (!d?.data) throw new Error(d?.error ?? `本地 API 无数据（${API_BASE} 未启动？docker compose 8080）`);
	const r = d.data as Json;
	return {
		trade_date: r.trade_date,
		mode: r.mode,
		ladder_source: r.ladder?.source ?? null,
		indices: r.indices,
		stats: r.stats,
		sentiment: r.sentiment,
		promotion: r.promotion,
		relay: r.relay,
		ladder: (r.ladder?.tiers ?? []).map((t: Json) => ({
			streak: t.streak,
			count: t.count,
			today_promotion: t.today_promotion ?? null,
			stocks: (t.stocks ?? []).map(compactLadderStock),
		})),
		themes: (r.themes ?? []).slice(0, 15).map((t: Json) => ({
			name: t.name,
			kind: t.kind,
			count: t.count,
			leader: t.leader ? `${t.leader.name}(${normCode(String(t.leader.vt_symbol))}) ${t.leader.limit_up_count}板` : null,
			stocks: (t.stocks ?? []).map(
				(s: Json) =>
					`${s.name}(${normCode(String(s.vt_symbol))}) ${s.limit_up_count}板 ${s.first_limit_time ?? ""}${s.is_reverse ? " 反包" : ""}`,
			),
		})),
		broken_list: (r.broken_list ?? []).map(
			(b: Json) => `${b.name}(${normCode(String(b.vt_symbol))}) 首封${b.first_limit_time ?? "?"} 炸${b.break_count ?? "?"}次 ${b.industry ?? ""}`,
		),
	};
}
async function sectorFundFlow(type: "concept" | "industry", topN: number, date?: string) {
	const cleanDate = date ? normalizeCutoffDate(date) : null;
	const qDate = cleanDate ? `&date=${encodeURIComponent(cleanDate)}` : "";
	const d = await fetchJson(`${API_BASE}/api/market/fund-flow?sector_type=${type}&top_n=${topN}${qDate}`, {}, 30000);
	const items = ((d?.items ?? []) as Json[]).map((x) => ({
		name: x.name,
		code: x.code,
		change_pct: x.change_pct,
		main_net_inflow_yi: yi(x.main_net_inflow),
		main_net_inflow_ratio: x.main_net_inflow_ratio,
	}));
	if (!items.length && !cleanDate) throw new Error("本地板块资金流无数据");
	return {
		sector_type: d.sector_type ?? type,
		trade_date: d.trade_date ?? (cleanDate ?? null),
		updated_at: d.updated_at ?? null,
		data_origin: d.data_origin ?? null,
		fallback_used: d.fallback_used ?? null,
		note: items.length ? undefined : (d.note ?? "该日期无历史资金流归档快照，未回退到其它日期（防未来函数）"),
		items,
	};
}

function dedupePool(rows: Json[]): Json[] {
	const m = new Map<string, Json>();
	for (const r of rows) {
		const c = String(r.c);
		const prev = m.get(c);
		if (!prev || Number(r.lbc ?? 0) > Number(prev.lbc ?? 0)) m.set(c, r);
	}
	return [...m.values()];
}
/* ---------- 涨停 / 炸板 / 跌停池 + 情绪指标 ---------- */
async function limitPools(date?: string) {
	const explicit = !!date;
	const { ymd, note } = await resolveTradingYmd(toYmd(date), explicit);
	const [ztRaw, zbRaw, dtRaw] = await Promise.all([poolRows("ZTPool", ymd), poolRows("ZBPool", ymd), poolRows("DTPool", ymd)]);
	const prevYmd = await prevTradingYmd(ymd);
	const [zt, zb, dt, prevZt] = [dedupePool(ztRaw), dedupePool(zbRaw), dedupePool(dtRaw), dedupePool(await poolRows("ZTPool", prevYmd))];

	const todayByCode = new Map(zt.map((s) => [String(s.c), s]));
	const ladder: Record<string, number> = {};
	for (const s of zt) ladder[String(s.lbc ?? 0)] = (ladder[String(s.lbc ?? 0)] ?? 0) + 1;
	const maxStreak = Math.max(0, ...zt.map((s) => Number(s.lbc ?? 0)));
	const industry = new Map<string, { hy: string; zt: number; lianban: number }>();
	for (const s of zt) {
		const key = String(s.hybk ?? "未知");
		const cur = industry.get(key) ?? { hy: key, zt: 0, lianban: 0 };
		cur.zt += 1;
		if (Number(s.lbc ?? 0) >= 2) cur.lianban += 1;
		industry.set(key, cur);
	}
	const lianbanPrev = prevZt.filter((s) => Number(s.lbc ?? 0) >= 2);
	const firstPrev = prevZt.filter((s) => Number(s.lbc ?? 0) === 1);
	const lianbanPromoted = lianbanPrev.filter((s) => Number(todayByCode.get(String(s.c))?.lbc) === Number(s.lbc) + 1).length;
	const firstPromoted = firstPrev.filter((s) => Number(todayByCode.get(String(s.c))?.lbc) === 2).length;

	const dIso = isoDate(ymd);
	const isHistorical = ymd < todayYmd();
	let prevQuotes: Map<string, { pct: number | null; high: number | null; prev_close: number | null }>;
	if (isHistorical) {
		// 历史基准日 D：用 D 日真实日K逐股取 D 日表现；拉取根数按距今天数动态放大，严禁拿 D 日涨停池 zdp 做幸存者填充
		const map = new Map<string, { pct: number | null; high: number | null; prev_close: number | null }>();
		const queue = [...prevZt];
		const daysAgo = Math.max(25, Math.ceil((Date.parse(isoDate(todayYmd())) - Date.parse(dIso)) / 86400000) + 15);
		const needBars = Math.min(260, daysAgo);
		const worker = async () => {
			while (queue.length) {
				const s0 = queue.shift()!;
				const code = String(s0.c);
				try {
					const k = await tcKline(code, needBars);
					const idx = k.bars.findIndex((b) => b.d === dIso);
					if (idx >= 1) {
						const b = k.bars[idx];
						const pc = k.bars[idx - 1].c;
						map.set(code, { pct: b.pct, high: b.h, prev_close: pc });
						continue;
					}
				} catch {
					// 数据缺失保持 null，绝不伪造
				}
				map.set(code, { pct: null, high: null, prev_close: null });
			}
		};
		await Promise.all(Array.from({ length: Math.min(8, queue.length) }, () => worker()));
		prevQuotes = map;
	} else {
		const prevQuoteMap = await tcFields(prevZt.map((s) => tcSymbol(String(s.c))));
		prevQuotes = new Map(
			prevZt.map((s) => {
				const f = prevQuoteMap.get(tcSymbol(String(s.c)));
				const q = f ? parseStockQuote(f) : null;
				return [String(s.c), q ? { pct: q.pct, high: q.high, prev_close: q.prev_close } : null] as const;
			}),
		);
	}
	const pcts = [...prevQuotes.values()].map((q) => q?.pct).filter((x): x is number => x != null);
	const lianbanBroken = lianbanPrev
		.filter((s) => !todayByCode.has(String(s.c)))
		.map((s) => {
			const q = prevQuotes.get(String(s.c));
			const pct = q?.pct ?? null;
			const upFromPrev = q?.high != null && q?.prev_close ? (q.high / q.prev_close - 1) * 100 : null;
			const limitDown = pct != null && pct <= -9.8;
			// 大面：盘中最高较昨收曾 ≥8%，现价较昨收 <0%
			const daMian = upFromPrev != null && upFromPrev >= 8 && pct != null && pct < 0;
			return {
				c: s.c,
				n: s.n,
				prev_lbc: s.lbc,
				pct,
				up_from_prev_high_pct: upFromPrev != null ? r2(upFromPrev) : null,
				limit_down: limitDown,
				da_mian: daMian,
			};
		})
		.sort((a, b) => (a.pct ?? 0) - (b.pct ?? 0));
	const turnover = await indexTurnover(isHistorical ? ymd : undefined);

	const ztRows = [...zt]
		.sort((a, b) => Number(b.lbc) - Number(a.lbc) || Number(b.fund) - Number(a.fund))
		.map((s) => ({
			c: s.c,
			n: s.n,
			lbc: s.lbc,
			stat: s.zttj ? `${s.zttj.days}天${s.zttj.ct}板` : null,
			price: r2(Number(s.p) / 1000),
			zdp: r2(Number(s.zdp)),
			fbt: fmtClock(s.fbt),
			lbt: fmtClock(s.lbt),
			zbc: s.zbc,
			fund_yi: yi(s.fund),
			hs: r2(Number(s.hs)),
			amt_yi: yi(s.amount),
			ltsz_yi: yi(s.ltsz),
			hy: s.hybk ?? null,
		}));
	const zbRows = zb.map((s) => ({
		c: s.c,
		n: s.n,
		price: r2(Number(s.p) / 1000),
		ztp: r2(Number(s.ztp) / 1000),
		zdp: r2(Number(s.zdp)),
		fbt: fmtClock(s.fbt),
		zbc: s.zbc,
		stat: s.zttj ? `${s.zttj.days}天${s.zttj.ct}板` : null,
		hs: r2(Number(s.hs)),
		amt_yi: yi(s.amount),
		ltsz_yi: yi(s.ltsz),
		hy: s.hybk ?? null,
	}));
	const dtRows = dt.map((s) => ({
		c: s.c,
		n: s.n,
		zdp: r2(Number(s.zdp)),
		days: s.days ?? null,
		open_count: s.oc ?? null,
		fund_yi: yi(s.fund),
		lbt: fmtClock(s.lbt),
		hs: r2(Number(s.hs)),
		ltsz_yi: yi(s.ltsz),
		hy: s.hybk ?? null,
	}));

	return {
		date: isoDate(ymd),
		as_of: nowStamp(),
		is_trading_hours: isTradingNow(),
		note,
		overview: {
			limit_up: zt.length,
			broken: zb.length,
			limit_down: dt.length,
			seal_rate: zt.length + zb.length ? r2(zt.length / (zt.length + zb.length)) : null,
			max_streak: maxStreak,
			ladder_by_streak: ladder,
			prev_date: isoDate(prevYmd),
			prev_limit_up_count: prevZt.length,
			prev_lu_avg_pct: pcts.length ? r2(mean(pcts)!) : null,
			prev_lu_median_pct: pcts.length ? r2(median(pcts)!) : null,
			prev_lu_rise_ratio: pcts.length ? r2(pcts.filter((x) => x > 0).length / pcts.length) : null,
			prev_lu_valid_count: pcts.length,
			prev_lu_stats_note: pcts.length < prevZt.length ? `昨日涨停共 ${prevZt.length} 只，其中 ${pcts.length} 只取得 D 日日K纳入统计（其余缺失未伪造）` : null,
			prev_lu_limit_down_today: pcts.filter((x) => x <= -9.9).length,
			prev_lianban_broken: {
				count: lianbanBroken.length,
				limit_down_count: lianbanBroken.filter((x) => x.limit_down).length,
				da_mian_count: lianbanBroken.filter((x) => x.da_mian).length,
				worst: lianbanBroken.slice(0, 8),
			},
			lianban_promotion: { base: lianbanPrev.length, promoted: lianbanPromoted, rate: rate(lianbanPromoted, lianbanPrev.length) },
			first_board_promotion: { base: firstPrev.length, promoted: firstPromoted, rate: rate(firstPromoted, firstPrev.length) },
			turnover_sh_sz: {
				today_yi: turnover.today_yi,
				avg5_yi: turnover.avg5_yi,
				vs_avg5: turnover.today_yi != null && turnover.avg5_yi ? `${r2((turnover.today_yi / turnover.avg5_yi - 1) * 100)}%` : "数据缺失",
				note: isHistorical ? `按指定复盘日 D=${dIso} 的日线成交额统计；avg5_yi 为 D 之前 5 个交易日全天均值（不含 D）` : "上证指数(sh000001)+深证综指(sz399106)成交额合计（腾讯口径）；avg5_yi 为不含今日的前 5 个交易日全天均值（若当前仍在盘中，today_yi 为截至当前累计额，不可直接与全天均值比）",
			},
		},
		industry_ranking: [...industry.values()].sort((a, b) => b.zt - a.zt).slice(0, 15),
		limit_up_pool: ztRows,
		broken_pool: zbRows,
		limit_down_pool: dtRows,
	};
}

/* ---------- 工具注册 ---------- */
export default function (pi: ExtensionAPI) {
	pi.registerTool(
		defineTool({
			name: "lianban_review",
			label: "连板复盘(本地)",
			description:
				"读取 AlphaAgent 本地连板复盘：情绪阶段/封板率/昨日涨停溢价/晋级率/连板梯队(封单、首封末封时间、炸板次数、N天M板、反包)/题材涨停家数与龙头/炸板断板名单。date 格式 YYYY-MM-DD，默认今天；盘中为实时快照，收盘后为终态。",
			parameters: Type.Object({
				date: Type.Optional(Type.String({ description: "YYYY-MM-DD，默认今天" })),
			}),
			async execute(_id, params) {
				return run(() => lianbanReview(params.date));
			},
		}),
	);
	pi.registerTool(
		defineTool({
			name: "limit_pools",
			label: "涨停/炸板/跌停池",
			description:
				"东方财富涨停池/炸板池/跌停池明细(封板时间、炸板次数、封单额、换手、成交额、流通市值、行业、连板数、N天M板) + 封板率、最高连板、梯队分布、昨日连板/首板晋级率、昨日涨停股今日平均涨幅、两市成交额 vs 5日均。date 格式 YYYYMMDD，默认最近交易日。",
			parameters: Type.Object({
				date: Type.Optional(Type.String({ description: "YYYYMMDD 或 YYYY-MM-DD，默认最近交易日" })),
			}),
			async execute(_id, params) {
				return run(() => limitPools(params.date));
			},
		}),
	);
	pi.registerTool(
		defineTool({
			name: "stock_bars",
			label: "个股日K+结构",
			description:
				"不复权日K(东方财富，失败回退腾讯)并计算：严格连板数 lbc、近10日 N天M板、实体/全/断板/炸板反包、关键价位(今开高低收、昨高低开收、今日涨停价、明日涨停价 limit_up_next=今收×1.1 四舍五入)。盘中最后一根K为实时未收盘。",
			parameters: Type.Object({
				code: Type.String({ description: "6位股票代码，如 002212" }),
				days: Type.Optional(Type.Number({ minimum: 12, maximum: 250, description: "取多少根日K，默认 60" })),
				date: Type.Optional(Type.String({ description: "复盘基准日 D(YYYY-MM-DD)；传入后只用 D 及之前日K计算结构与涨停价，历史复盘无未来函数" })),
			}),
			async execute(_id, params) {
				return run(async () => {
					const code = normCode(params.code);
					const days = params.days ?? 60;
					let k: Awaited<ReturnType<typeof emKline>>;
					try {
						k = await emKline(code, days);
					} catch (err) {
						k = await tcKline(code, days);
						(k as any).note = `东财日K失败(${err instanceof Error ? err.message : err})，已回退腾讯`;
					}
					const cutoff = normalizeCutoffDate(params.date);
					const bars = cutoff ? k.bars.filter((b) => b.d <= cutoff) : k.bars;
					if (!bars.length) throw new Error(`基准日 ${cutoff} 之前无可用日K`);
					const structure = analyzeStructure(bars, k.name);
					const last = bars[bars.length - 1];
					return {
						code,
						name: k.name,
						board: boardOf(code, k.name),
						is_main_board: /^(60|00)/.test(code) && !/ST/.test(k.name),
						list_trading_days: k.dktotal,
						source: k.source,
						note: cutoff ? `已按指定基准日 ${cutoff} 截断日K（最后交易日 ${last.d}，不含 D 之后行情），limit_up_next 为 D收×1.1` : (k as any).note,
						last_bar_date: last.d,
						last_bar_intraday: cutoff ? false : last.d.replace(/-/g, "") === todayYmd() && isTradingNow(),
						structure,
						recent_bars: bars.slice(-15).map((b) => [b.d.slice(5), b.o, b.c, b.h, b.l, Number.isFinite(b.amt) ? yi(b.amt) : null, Number.isFinite(b.to) ? b.to : null]),
					};
				});
			},
		}),
	);
	pi.registerTool(
		defineTool({
			name: "stock_quotes",
			label: "个股实时行情",
			description: "腾讯批量实时行情（仅反映当前现价，历史基准日复盘请勿用它当 D 价）：现价、涨跌幅、开高低、昨收、成交额(亿)、换手、流通/总市值、PE、PB、涨停价、跌停价、量比。最多 60 只。",
			parameters: Type.Object({
				codes: Type.Array(Type.String(), { maxItems: 60, description: "股票代码列表，如 [\"002212\",\"600533\"]" }),
			}),
			async execute(_id, params) {
				return run(async () => {
					const codes = params.codes.map(normCode);
					const fields = await tcFields(codes.map(tcSymbol));
					return { as_of: nowStamp(), quotes: codes.map((c) => fields.get(tcSymbol(c))).filter(Boolean).map(parseStockQuote) };
				});
			},
		}),
	);
	pi.registerTool(
		defineTool({
			name: "stock_announcements",
			label: "个股公告风控",
			description: "东方财富最近 N 天公告标题并标记风险关键词(减持/解禁/问询/关注函/监管/立案/澄清/异动/亏损/退市/停牌等)。",
			parameters: Type.Object({
				code: Type.String({ description: "6位股票代码" }),
				days: Type.Optional(Type.Number({ minimum: 1, maximum: 30, description: "回看天数，默认 5" })),
			}),
			async execute(_id, params) {
				return run(() => emAnnouncements(normCode(params.code), params.days ?? 5));
			},
		}),
	);
	pi.registerTool(
		defineTool({
			name: "stock_lhb",
			label: "龙虎榜",
			description: "东方财富龙虎榜：近 N 天按交易日汇总净买入/买入/卖出额(亿)与上榜原因。",
			parameters: Type.Object({
				code: Type.String({ description: "6位股票代码" }),
				days: Type.Optional(Type.Number({ minimum: 1, maximum: 30, description: "回看天数，默认 5" })),
			}),
			async execute(_id, params) {
				return run(() => emLhb(normCode(params.code), params.days ?? 5));
			},
		}),
	);
	pi.registerTool(
		defineTool({
			name: "stock_candidates",
			label: "候选股批量核查(并发)",
			description:
				"一次并发拉取最多 12 只候选股的：主板/上市天数、lbc 与反包结构及明日涨停价、实时行情(换手/成交额/流通市值/PE)、近 N 天风险公告、近 N 天龙虎榜净买卖。优先用它替代逐股多次调用，避免多轮往返。",
			parameters: Type.Object({
				codes: Type.Array(Type.String(), { minItems: 1, maxItems: 12, description: "6位股票代码列表，最多 12 只" }),
				days: Type.Optional(Type.Number({ minimum: 3, maximum: 15, description: "公告与龙虎榜回看自然日数，默认 5（约覆盖近 3 个交易日）" })),
				date: Type.Optional(Type.String({ description: "复盘基准日 D(YYYY-MM-DD)：K线结构/lbc/明日涨停价只算到 D，公告与龙虎榜窗口相对 D 且不超 D，历史模式不返回当前实时价" })),
			}),
			async execute(_id, params) {
				return run(async () => {
					const codes = [...new Set(params.codes.map(normCode))].slice(0, 12);
					const days = params.days ?? 5;
					const cutoff = normalizeCutoffDate(params.date);
					const todayIso = isoDate(todayYmd());
					const isHistorical = Boolean(cutoff && cutoff < todayIso);
					const daysDiff = cutoff ? Math.max(0, Math.round((Date.parse(todayIso) - Date.parse(cutoff)) / 86400000)) : 0;
					const fetchDays = Math.min(30, days + daysDiff + 5);
					const winStart = cutoff ? isoDate(shiftYmd(cutoff.replace(/-/g, ""), -days)) : null;
					const fields = isHistorical ? new Map<string, string[]>() : await tcFields(codes.map(tcSymbol)).catch(() => new Map<string, string[]>());
					const items = await Promise.all(
						codes.map(async (code) => {
							const f = fields.get(tcSymbol(code));
							const q = f ? parseStockQuote(f) : null;
							const kPromise = emKline(code, cutoff ? 90 : 30).catch(() => tcKline(code, cutoff ? 90 : 30));
							const [kRes, annRes, lhbRes] = await Promise.allSettled([
								kPromise,
								cutoff && winStart ? emAnnouncements(code, fetchDays, winStart, cutoff) : emAnnouncements(code, days),
								emLhb(code, cutoff ? fetchDays : days),
							]);
							const item: Json = {
								code,
								quote: isHistorical ? null : q,
								quote_note: isHistorical ? "历史基准日模式：不提供当前实时行情（防把 D 之后现价当 D 价）；D 收盘价/换手/成交额请以 limit_pools(date=D) 池数据与 D 收为准" : undefined,
							};
							if (kRes.status === "fulfilled") {
								const k = kRes.value;
								const bars = cutoff ? k.bars.filter((b) => b.d <= cutoff) : k.bars;
								if (!bars.length) throw new Error(`基准日 ${cutoff} 之前无日K`);
								const st = analyzeStructure(bars, k.name);
								const last = bars[bars.length - 1];
								item.name = k.name;
								item.board = boardOf(code, k.name);
								item.is_main_board = /^(60|00)/.test(code) && !/ST/.test(k.name);
								item.list_trading_days = k.dktotal;
								item.last_bar_date = last.d;
								item.last_bar_intraday = cutoff ? false : last.d.replace(/-/g, "") === todayYmd() && isTradingNow();
								item.structure = st;
								item.last_5_bars = bars.slice(-5).map((b) => [b.d.slice(5), b.o, b.c, b.h, b.l, b.to]);
								if (cutoff) item.d_turnover_pct = Number.isFinite(last.to) ? last.to : null;
							} else {
								item.bars_error = String(kRes.reason?.message ?? kRes.reason);
							}
							const annItems = annRes.status === "fulfilled"
								? (cutoff ? annRes.value.items.filter((x) => x.publish_time.slice(0, 10) >= (winStart ?? "") && x.publish_time.slice(0, 10) <= cutoff) : annRes.value.items)
								: null;
							item.announcements =
								annItems !== null
									? {
											has_risk_keyword: annItems.some((x) => x.risk.length),
											note: cutoff
												? `按实际发布时间 publish_time 限定在 [${winStart} 00:00, ${cutoff} 23:59] 内（含 D 日晚间已发公告、修正次日落款偏移，防未来函数）；括号外第二项若为落款日期可能晚于发布时间属正常。公告只有标题无正文，风险词命中仅作复核提示，勿臆测正文股数`
												: "按实际发布时间排序，关键词仅作初筛；区分实质利空（减持计划/立案/警示函/监管处罚）与模板异动公告",
											items: annItems.slice(0, 10).map((x) => `${x.publish_time} ${x.title}${x.risk.length ? " [词:" + x.risk.join("/") + "]" : ""}`),
										}
									: { error: "公告数据缺失" };
							const lhbItems = lhbRes.status === "fulfilled"
								? (cutoff ? lhbRes.value.items.filter((x) => x.date >= (winStart ?? "") && x.date <= cutoff) : lhbRes.value.items)
								: null;
							item.lhb =
								lhbItems !== null
									? lhbItems.slice(0, 3).map((x) => `${x.date} 净${x.net_yi}亿(买${x.buy_yi}/卖${x.sell_yi}) ${x.reasons.join("；").slice(0, 80)}`)
									: ["龙虎榜数据缺失"];
							return item;
						}),
					);
					return { as_of: nowStamp(), trade_date_cutoff: cutoff ?? null, count: items.length, items };
				});
			},
		}),
	);
	pi.registerTool(
		defineTool({
			name: "sector_fund_flow",
			label: "板块主力资金(本地)",
			description: "AlphaAgent 本地板块主力净流入快照(概念/行业)；传 date(YYYY-MM-DD) 时只返回 D 日历史资金流，无归档则返回空绝不混入其它日期（防未来函数）。",
			parameters: Type.Object({
				type: Type.Optional(Type.Union([Type.Literal("concept"), Type.Literal("industry")], { description: "默认 concept" })),
				top_n: Type.Optional(Type.Number({ minimum: 5, maximum: 50, description: "默认 15" })),
				date: Type.Optional(Type.String({ description: "复盘基准日 D(YYYY-MM-DD)；历史复盘必传，只读 D 日归档资金流" })),
			}),
			async execute(_id, params) {
				return run(() => sectorFundFlow(params.type ?? "concept", params.top_n ?? 15, params.date));
			},
		}),
	);
	pi.registerTool(
		defineTool({
			name: "pre_reversal_pool",
			label: "预反包候选池(入口B)",
			description: "预反包/预启动观察池（入口 B 数据源）：近 N 日有过涨停、但 D 日未涨停的沪深主板非 ST 股票，附 D 日收盘截面换手/成交额/是否站上5日线/近5日涨幅/近期涨停次数。严格只用 <= date 的数据，历史复盘必传 date=D。",
			parameters: Type.Object({
				date: Type.Optional(Type.String({ description: "复盘基准日 D(YYYY-MM-DD)；历史复盘必传，未传默认本地最近归档日" })),
				limit: Type.Optional(Type.Number({ minimum: 10, maximum: 120, description: "返回条数上限，默认 40" })),
				recent_days: Type.Optional(Type.Number({ minimum: 3, maximum: 20, description: "近几日有过涨停的回看交易日数，默认 10" })),
			}),
			async execute(_id, params) {
				return run(async () => {
					const qDate = params.date ? normalizeCutoffDate(params.date) : isoDate(todayYmd());
					const lim = Math.round(params.limit ?? 40);
					const rd = Math.round(params.recent_days ?? 10);
					const d = await fetchJson(`${API_BASE}/api/lianban/pre-reversal-pool?date=${qDate}&limit=${lim}&recent_days=${rd}`, {}, 30000);
					const data = d?.data ?? d;
					return {
						date: data?.date ?? qDate, resolved_date: data?.resolved_date ?? null,
						recent_days: rd, count: data?.count ?? 0,
						as_of: nowStamp(), note: data?.note ?? null,
						items: data?.items ?? [],
					};
				});
			},
		}),
	);
	pi.registerTool(
		defineTool({
			name: "news_search",
			label: "催化资讯搜索(东财)",
			description: "按关键词（政策主题/概念簇名/个股名）搜索东方财富资讯，返回精确到秒的发布时间、来源媒体、标题与摘要。传 date=D 时严格只保留实际发布时间 ≤ D 23:59 且在窗口内的资讯（防未来函数）；若空则注明未检索到窗口内资讯，严禁编造来源。",
			parameters: Type.Object({
				keyword: Type.String({ description: "搜索关键词，如「网络安全」「预制菜」「数据安全」或个股名" }),
				date: Type.Optional(Type.String({ description: "复盘基准日 D(YYYY-MM-DD)，历史复盘必传；只保留 ≤ D 23:59 发布的资讯" })),
				days: Type.Optional(Type.Number({ minimum: 1, maximum: 15, description: "回看天数窗口，默认 5 天" })),
				max_n: Type.Optional(Type.Number({ minimum: 3, maximum: 30, description: "最多返回条数，默认 12" })),
			}),
			async execute(_id, params) {
				return run(async () => {
					const kw = String(params.keyword ?? "").trim();
					if (!kw) throw new Error("keyword 不能为空");
					const days = Math.max(1, Math.min(15, Math.round(params.days ?? 5)));
					const maxN = Math.max(3, Math.min(30, Math.round(params.max_n ?? 12)));
					const cutoffDay = params.date ? normalizeCutoffDate(params.date) : isoDate(todayYmd());
					const cutoffUpper = params.date ? `${cutoffDay} 23:59:59` : nowStamp();
					const winStart = `${isoDate(shiftYmd(cutoffDay.replace(/-/g, ""), -days))} 00:00:00`;

					const pages = [1, 2, 3, 4];
					const bodies = await Promise.all(pages.map((pg) => {
						const param = {
							uid: "", keyword: kw, type: ["cmsArticleWebOld"], client: "web", clientType: "web", clientVersion: "curr",
							param: { cmsArticleWebOld: { searchScope: "default", sort: "time", pageIndex: pg, pageSize: 50, preTag: "", postTag: "" } },
						};
						const url = `https://search-api-web.eastmoney.com/search/jsonp?cb=cb&param=${encodeURIComponent(JSON.stringify(param))}`;
						return fetchText(url, "utf-8", { Referer: "https://so.eastmoney.com/" }, 12000).catch(() => "");
					}));
					const seen = new Set<string>();
					const clean = (t: unknown) => String(t ?? "").replace(/<[^>]*>/g, "").replace(/\s+/g, " ").trim();
					const items: { publish_time: string; source: string; title: string; summary: string }[] = [];
					for (const body of bodies) {
						if (!body) continue;
						const l = body.indexOf("("), r = body.lastIndexOf(")");
						if (l < 0 || r <= l) continue;
						try {
							const j = JSON.parse(body.slice(l + 1, r));
							const arts = (j?.result?.cmsArticleWebOld ?? []) as Json[];
							if (!Array.isArray(arts)) continue;
							for (const a of arts) {
								if (!a || typeof a !== "object") continue;
								const pt = String(a.date ?? "").slice(0, 19);
								const title = clean(a.title);
								if (!pt || !title || pt < winStart || pt > cutoffUpper) continue;
								const key = `${pt}|${title}`;
								if (seen.has(key)) continue;
								seen.add(key);
								items.push({ publish_time: pt.slice(0, 16), source: String(a.mediaName ?? ""), title, summary: clean(a.content).slice(0, 140) });
							}
						} catch { /* 单页解析失败忽略 */ }
					}
					items.sort((a, b) => (a.publish_time < b.publish_time ? 1 : -1));
					const out = items.slice(0, maxN);
					return {
						keyword: kw, cutoff: cutoffUpper, window_start: winStart, count: out.length, as_of: nowStamp(),
						note: out.length
							? "全部为窗口内已实际发布的资讯（按发布时间倒序），摘要供核对催化逻辑，勿把旧闻当当日新增催化。"
							: "未检索到窗口内资讯（免费搜索按时间倒序拉前 200 条，若 D 日较早可能超出回溯深度）。请写明「催化来源未检索到，按盘面梯队判断」，严禁编造政策来源与日期。",
						items: out,
					};
				});
			},
		}),
	);
}
