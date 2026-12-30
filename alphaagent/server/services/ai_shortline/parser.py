"""从 pi 复盘 Markdown 正文中提取结构化推荐摘要（纯函数，无 IO）。"""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

REQUIRED_SECTIONS = tuple(f"## {i}." for i in range(1, 8))
RISK_DISCLAIMER_PREFIX = "以上是基于复盘数据的短线交易计划"


def validate_report_md(text: str) -> str | None:
    """返回错误原因；None 表示结构完整。"""
    stripped = (text or "").strip()
    if len(stripped) < 1200:
        return f"报告过短（{len(stripped)} 字），疑似被截断"
    if "数据截至" not in stripped[:120]:
        return "首行缺少「数据截至」"
    for heading in REQUIRED_SECTIONS:
        if heading not in stripped:
            return f"缺少章节标题 {heading}"
    if RISK_DISCLAIMER_PREFIX not in stripped:
        return "缺少固定风险提示尾句（可能被截断）"
    return None


def vt_symbol_of(code: str) -> str:
    if code.startswith(("6", "9")):
        return f"{code}.SSE"
    if code.startswith(("4", "8")):
        return f"{code}.BJSE"
    return f"{code}.SZSE"


def _strip_md(text: str) -> str:
    return re.sub(r"\*\*|__|`", "", text or "").strip()


def parse_report_summary(text: str) -> dict[str, Any]:
    """提取 as_of、一句话结论、情绪档位标签与第 4 节推荐个股列表。"""
    lines = text.splitlines()
    as_of_match = re.search(r"数据截至\s*([0-9]{4}-[0-9]{2}-[0-9]{2}\s+[0-9]{1,2}:[0-9]{2})", text[:300])
    as_of = as_of_match.group(1) if as_of_match else None

    summary = ""
    for line in lines[:40]:
        m = re.search(r"\*\*一句话结论\*\*[：:]\s*(.+)$", line) or re.search(r"一句话结论[：:]\s*(.+)$", line)
        if m:
            summary = _strip_md(m.group(1))
            break
    if not summary:
        # 模型有时不带「一句话结论：」标签直接写第 1 节要点，取前两条要点合并作为摘要
        sec1_start = text.find("\n## 1.")
        sec1_end = text.find("\n## 2.")
        sec1 = text[sec1_start:sec1_end] if sec1_start >= 0 and sec1_end > sec1_start else "\n".join(lines[:20])
        bullets = [_strip_md(l.lstrip("- ").strip()) for l in sec1.splitlines() if l.strip().startswith("- ")]
        bullets = [b for b in bullets if b]
        if bullets:
            summary = " ".join(bullets[:2])

    sentiment_gate = None
    bold_spans = re.findall(r"\*\*([^*]{1,32}档[^*]{0,24})\*\*", "\n".join(lines[:40]))
    if bold_spans:
        sentiment_gate = bold_spans[0].strip()
    else:
        gate_match = re.search(r"第\s*[123]\s*档", summary)
        if gate_match:
            sentiment_gate = gate_match.group(0)

    sec_start = text.find("\n## 4.")
    sec_end = text.find("\n## 5.")
    section = text[sec_start:sec_end] if sec_start >= 0 and sec_end > sec_start else ""
    picks: list[dict[str, Any]] = []
    seen: set[str] = set()
    price_col, auction_col = 3, 4

    for raw_line in section.splitlines():
        if not raw_line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in raw_line.strip().strip("|").split("|")]
        if not cells or set(cells[0]) <= set("-: "):
            continue
        if "明日涨停价" in raw_line:
            for idx, c in enumerate(cells):
                if "涨停价" in c or "打板价" in c:
                    price_col = idx
                if "竞价" in c or "买入触发" in c:
                    auction_col = idx
            continue
        first_clean = _strip_md(cells[0])
        if not ("主选" in first_clean or "替代" in first_clean):
            continue
        row_text = " | ".join(cells)
        code_match = re.search(r"[（(](\d{6})[)）]", first_clean) or re.search(r"(?<!\d)(\d{6})(?!\d)", row_text)
        if not code_match:
            continue
        code = code_match.group(1)
        if code in seen:
            continue
        seen.add(code)

        name_match = re.search(r"([一-龥A-Za-zＡ-Ｚａ-ｚ*][一-龥A-Za-zＡ-Ｚａ-ｚ*\s]{1,16})[（(]\d{6}[)）]", first_clean)
        if name_match:
            name = _strip_md(name_match.group(1)).split("：")[-1].replace(" ", "").strip()
        else:
            # 兜底从首列去标签与代码括号还原名称，绝不直接用股票代码冒充名称
            fallback_name = re.sub(r"[（(]\d{6}[)）]", "", first_clean)
            fallback_name = re.sub(r"^(主选\s*\d|主选|替代标的|替代)\s*[:：\-—]\s*", "", fallback_name)
            name = fallback_name.strip() or code
        kind = "替代标的" if "替代" in first_clean else ("主选 2" if "主选 2" in first_clean or "主选2" in first_clean else "主选 1")

        role_cell = cells[1] if len(cells) > 1 else ""
        score_match = re.search(r"(\d{1,3})\s*分", role_cell)
        score = int(score_match.group(1)) if score_match else None
        role_raw = role_cell[:score_match.start()] if score_match else role_cell
        role = _strip_md(re.split(r"[；;]", role_raw)[0]).strip(" 、，,")
        role = re.sub(r"[,，、]?\s*得分[（(]?\s*$", "", role).strip(" 、，,")

        price_cell = cells[price_col] if len(cells) > price_col else ""
        price_match = re.search(r"(\d+\.\d+)", price_cell)
        limit_price = float(price_match.group(1)) if price_match else None

        auction_cell = cells[auction_col] if len(cells) > auction_col else ""
        range_match = re.search(
            r"(\d+\.\d+\s*[～~—–-]\s*\d+\.\d+\s*元(?:\s*[（(][^）)]{1,24}[)）])?)",
            auction_cell,
        )
        auction_range = range_match.group(1).strip() if range_match else _strip_md(auction_cell).split("；")[0]
        entry_mode = "rebreak" if "回封触发" in auction_cell else "auction"

        picks.append({
            "kind": kind,
            "name": name,
            "code": code,
            "vt_symbol": vt_symbol_of(code),
            "role": role,
            "score": score,
            "limit_price": limit_price,
            "auction_range": auction_range,
            "entry_mode": entry_mode,
        })

    return {
        "as_of": as_of,
        "summary": summary or None,
        "sentiment_gate": sentiment_gate,
        "picks": picks,
    }


def expected_limit_price(prev_close: float) -> float:
    return float((Decimal(str(prev_close)) * Decimal("1.10")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def validate_picks_hard_rules(
    report_md: str,
    parsed: dict[str, Any],
    d_close_map: dict[str, float],
) -> list[str]:
    """用确定性代码复核模型给出的 picks（比让模型自查可靠）；返回错误列表，空列表=通过。"""
    del report_md
    errors: list[str] = []
    picks = parsed.get("picks") or []
    summary = parsed.get("summary") or ""

    if len(picks) > 3:
        errors.append(f"推荐标的共 {len(picks)} 只，超过主选+替代上限 3 只")

    if picks and re.search(r"(开关关闭|明日空仓|今日空仓|主选为空仓|计划空仓|空仓观望)", summary):
        errors.append(f"一句话结论判定空仓/开关关闭，但名单仍给出 {len(picks)} 只推荐标的：{summary[:80]}")

    for p in picks:
        code = str(p.get("code") or "")
        name = str(p.get("name") or "")
        vt = str(p.get("vt_symbol") or "")
        if not re.match(r"^(60|00)\d{4}$", code):
            errors.append(f"{name}({code}) 非沪深主板 10% 代码（仅允许 60/00 开头）")
        if re.search(r"ST", name, re.I) or "退" in name:
            errors.append(f"{name}({code}) 疑似 ST/退市风险股，违反非 ST 纪律")

        score = p.get("score")
        if score is not None and float(score) < 80:
            errors.append(f"{name}({code}) 评分 {score} 低于 80 分入选线")

        limit_price = p.get("limit_price")
        d_close = d_close_map.get(vt)
        if d_close is not None and limit_price is not None:
            exp_b = expected_limit_price(d_close)
            if abs(float(limit_price) - exp_b) > 0.005:
                errors.append(f"{name}({code}) 打板价 {limit_price} 错误：D 收 {d_close}×1.10 四舍五入应为 {exp_b:.2f} 元")
    return errors


def parse_main_line(report_md: str) -> str:
    """从第 3 节提取主线方向；无明确主线时返回「轮动/无明确达标主线」（绝不返回「绝对主线」「无」等残词）。"""
    a = report_md.find("\n## 3.")
    b = report_md.find("\n## 4.")
    sec = report_md[a:b] if a >= 0 and b > a else report_md[:5000]

    def _trim_tail(text: str) -> str:
        t = text.split("。")[0].split("；")[0].split(";")[0].strip(" 、,")
        # 主词已含组合符或描述括号时裁掉括号备注；主词较泛（如「大科技方向」）保留短括号名单
        if "（" in t:
            head, rest = t.split("（", 1)
            if any(k in head for k in ("/", "＋", "+", "、", "方向")) or any(k in rest for k in ("为", "含", "非", "核心")) or len(head + rest) > 34:
                t = head.strip()
            else:
                t = (head + "（" + rest).strip("）")
        return t.strip(" 、/")

    for line in sec.splitlines():
        if "主线" not in line or line.strip().startswith("#"):
            continue
        plain = _strip_md(line).strip()
        m = re.match(r"^[-\s]*(?:无达标)?(?:相对)?(?:绝对)?主线(?:（[^）]*）|\([^)]*\))?\s*[：:]\s*(.+)$", plain)
        if not m:
            continue
        tail = m.group(1).strip()
        cand = _trim_tail(tail)
        bad_cand = (
            not cand
            or cand.startswith("无")
            or cand.startswith("冰点")
            or bool(re.match(r"^\d", cand))
            or len(cand) < 2
        )
        if bad_cand:
            # 尝试从本行其余粗体短语找回具体板块名（如「无达到标准的绝对主线；相对最强仅列为**并购重组/地产链弱主线**」）
            for btxt in re.findall(r"\*\*([^*]{2,30})\*\*", line)[1:]:
                bt = _strip_md(btxt)
                if "：" in bt and "主线" in bt:
                    bt = bt.split("：", 1)[1]
                bt = bt.split("（")[0].replace("弱主线", "").strip(" 。")
                if bt and not bt.startswith("无") and not re.match(r"^\d", bt) and 2 <= len(bt) <= 24:
                    return bt
            continue
        return cand[:32]

    # 常见「- **主线**：xxx」格式在剥离 ** 后冒号前是「主线」已覆盖；再兼容「主线方向/方向：XX」
    for line in sec.splitlines()[:4]:
        plain = _strip_md(line)
        m = re.search(r"(?:主线方向|核心方向|活跃方向)\s*[：:]\s*([^，。；\n]{2,24})", plain)
        if m:
            cand = m.group(1).split("（")[0].strip()
            if not cand.startswith("无") and not re.match(r"^\d", cand):
                return cand[:30]
    return "轮动/无明确达标主线"
