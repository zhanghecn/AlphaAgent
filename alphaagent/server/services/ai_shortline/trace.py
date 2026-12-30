"""pi --mode json 事件流的执行轨迹解析与落库（支持运行中增量追读）。"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import desc, select

from alphaagent.server.db import schema
from alphaagent.server.db.session import get_engine, session_scope

LOGGER = logging.getLogger(__name__)

MAX_THINKING_DETAIL = 6000
MAX_TEXT_DETAIL = 20000
MAX_TOOL_DETAIL = 6000
MAX_SUMMARY = 180


def _preview(text: str, limit: int = MAX_SUMMARY) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def _result_text(result: Any) -> tuple[str, bool]:
    """提取 pi 工具结果里的文本正文，返回 (text, is_error_hint)。"""
    if result is None:
        return "", False
    if isinstance(result, str):
        return result, False
    if isinstance(result, dict):
        content = result.get("content")
        if isinstance(content, list):
            parts = [
                str(c.get("text", "")) for c in content
                if isinstance(c, dict) and c.get("type") == "text"
            ]
            return "\n".join(p for p in parts if p), False
        return json.dumps(result, ensure_ascii=False), False
    return str(result), False


class TraceRecorder:
    """把一个 run 的 pi JSONL 增量写入 ai_shortline_run_events。"""

    def __init__(self, run_id: int) -> None:
        self.run_id = run_id
        self.turn = 0
        self.tool_count = 0
        self.thinking_count = 0
        self._offset = 0
        self._partial = ""
        self._pending_tool_rows: dict[str, int] = {}
        self._open_steps: dict[str, dict[str, Any]] = {}

    def flush_file(self, path: Path, *, final: bool = False) -> None:
        """从上次字节偏移继续读完整行；final=True 时也处理末尾无换行残留行。"""
        if not path.is_file():
            return
        with path.open("rb") as f:
            f.seek(self._offset)
            raw = f.read()
            self._offset = f.tell()
        text = self._partial + raw.decode("utf-8", errors="ignore")
        parts = text.split("\n")
        if final:
            lines = [p for p in parts if p.strip()]
            self._partial = ""
        else:
            lines = parts[:-1]
            self._partial = parts[-1]
        if lines:
            self.consume_lines(lines)

    def consume_lines(self, lines: list[str]) -> None:
        """解析一批完整 JSONL 行：同批开始+结束在内存合并成一条插入，跨批结束走 UPDATE。"""
        new_steps: list[dict[str, Any]] = []
        tool_updates: list[tuple[int, dict[str, Any]]] = []
        closed_in_batch: set[str] = set()

        for line in lines:
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            etype = ev.get("type")

            if etype == "turn_start":
                self.turn += 1
                continue

            if etype == "tool_execution_start":
                self.tool_count += 1
                args = ev.get("args") if isinstance(ev.get("args"), dict) else {}
                call_id = str(ev.get("toolCallId") or "")
                name = str(ev.get("toolName") or "tool")
                args_brief = _preview(json.dumps(args, ensure_ascii=False), 120)
                step: dict[str, Any] = {
                    "kind": "tool",
                    "title": f"工具调用 · {name}（执行中）",
                    "summary": f"入参 {args_brief}",
                    "detail": None,
                    "tool_call_id": call_id or None,
                    "tool_name": name,
                    "args_json": args,
                    "duration_ms": None,
                    "is_error": False,
                }
                new_steps.append(step)
                if call_id:
                    self._open_steps[call_id] = step
                continue

            if etype == "tool_execution_end":
                call_id = str(ev.get("toolCallId") or "")
                name = str(ev.get("toolName") or "tool")
                duration_ms = ev.get("durationMs")
                duration_ms = int(duration_ms) if isinstance(duration_ms, (int, float)) else None
                result_txt, hint_err = _result_text(ev.get("result"))
                is_err = bool(ev.get("isError")) or hint_err
                update = {
                    "title": f"工具调用 · {name}（{'失败' if is_err else f'{duration_ms} ms'}）" if duration_ms is not None else f"工具调用 · {name}（已返回）",
                    "summary": _preview(result_txt) or "（空返回）",
                    "detail": result_txt[:MAX_TOOL_DETAIL] + ("\n…（超长已截断）" if len(result_txt) > MAX_TOOL_DETAIL else ""),
                    "duration_ms": duration_ms,
                    "is_error": is_err,
                }
                if call_id and call_id in self._open_steps:
                    # 同一批内开始+结束：直接改内存里的 step 对象，稍后只插一条
                    self._open_steps.pop(call_id).update(update)
                    closed_in_batch.add(call_id)
                elif call_id and call_id in self._pending_tool_rows:
                    # 之前批次已插入过「执行中」行：按主键 UPDATE
                    row_id = self._pending_tool_rows.pop(call_id)
                    tool_updates.append((row_id, update))
                else:
                    new_steps.append({
                        "kind": "tool", "tool_call_id": call_id or None, "tool_name": name,
                        "args_json": None, **update,
                    })
                continue

            if etype == "message_end":
                msg = ev.get("message") or {}
                if msg.get("role") != "assistant":
                    continue
                if msg.get("errorMessage") or msg.get("stopReason") == "error":
                    err_txt = str(msg.get("errorMessage") or "模型请求异常终止")
                    new_steps.append({
                        "kind": "error", "title": f"模型异常（第 {self.turn or 1} 轮）",
                        "summary": _preview(err_txt), "detail": err_txt,
                        "tool_call_id": None, "tool_name": None, "args_json": None,
                        "duration_ms": msg.get("durationMs"), "is_error": True,
                    })
                for block in msg.get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "thinking":
                        t = str(block.get("thinking") or "").strip()
                        if t:
                            self.thinking_count += 1
                            new_steps.append({
                                "kind": "thinking",
                                "title": f"第 {self.turn or 1} 轮思考（{len(t)} 字）",
                                "summary": _preview(t),
                                "detail": t[:MAX_THINKING_DETAIL] + ("\n…（截断）" if len(t) > MAX_THINKING_DETAIL else ""),
                                "tool_call_id": None, "tool_name": None, "args_json": None,
                                "duration_ms": None, "is_error": False,
                            })
                    elif btype == "text":
                        t = str(block.get("text") or "").strip()
                        if t:
                            new_steps.append({
                                "kind": "text",
                                "title": f"正文输出（{len(t)} 字）",
                                "summary": _preview(t),
                                "detail": t[:MAX_TEXT_DETAIL] + ("\n…（正文过长，完整内容见报告页）" if len(t) > MAX_TEXT_DETAIL else ""),
                                "tool_call_id": None, "tool_name": None, "args_json": None,
                                "duration_ms": None, "is_error": False,
                            })

        if not new_steps and not tool_updates:
            return

        ev_table = schema.ai_shortline_run_events
        with session_scope() as session:
            for row_id, upd in tool_updates:
                session.execute(ev_table.update().where(ev_table.c.id == row_id).values(**upd))
            for s in new_steps:
                row_id = session.execute(
                    ev_table.insert().values(run_id=self.run_id, **s).returning(ev_table.c.id)
                ).scalar()
                cid = s.get("tool_call_id")
                if s["kind"] == "tool" and cid:
                    self._open_steps.pop(cid, None)
                    if cid not in closed_in_batch:
                        # 本批插入时仍未收到 tool_execution_end → 记录主键等待下批 UPDATE
                        self._pending_tool_rows[cid] = int(row_id)


# ── 运行记录 CRUD 与查询 ──


def create_run(trade_date: Any, source: str, model: str) -> int:
    schema.ensure_schema_once(get_engine())
    from datetime import datetime, timezone

    t = schema.ai_shortline_runs
    with session_scope() as session:
        run_id = session.execute(
            t.insert().values(trade_date=trade_date, status="running", source=source, model=model,
                              started_at=datetime.now(timezone.utc)).returning(t.c.id)
        ).scalar()
    return int(run_id)


def append_event(run_id: int, kind: str, title: str, summary: str | None = None, detail: str | None = None, is_error: bool = False) -> None:
    ev_table = schema.ai_shortline_run_events
    with session_scope() as session:
        session.execute(
            ev_table.insert().values(
                run_id=run_id, kind=kind, title=title, summary=summary,
                detail=detail, is_error=is_error,
            )
        )


def finish_run(
    run_id: int,
    *,
    status: str,
    return_code: int | None,
    duration_seconds: float,
    usage: dict[str, Any] | None,
    error: str | None,
) -> None:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    t = schema.ai_shortline_runs
    with session_scope() as session:
        session.execute(
            t.update().where(t.c.id == run_id).values(
                status=status, return_code=return_code, duration_seconds=round(duration_seconds, 1),
                usage=usage, error=(error[:2000] if error else None),
                finished_at=now,
            )
        )


def set_run_work_dir(run_id: int, work_dir: str) -> None:
    t = schema.ai_shortline_runs
    with session_scope() as session:
        session.execute(t.update().where(t.c.id == run_id).values(work_dir=work_dir))


def _serialize_run(row: Any) -> dict[str, Any]:
    m = row._mapping if hasattr(row, "_mapping") else dict(row)
    return {
        "id": m["id"],
        "trade_date": m["trade_date"].isoformat() if m.get("trade_date") else None,
        "status": m.get("status"),
        "source": m.get("source"),
        "model": m.get("model"),
        "return_code": m.get("return_code"),
        "duration_seconds": m.get("duration_seconds"),
        "usage": m.get("usage"),
        "error": m.get("error"),
        "work_dir": m.get("work_dir"),
        "started_at": m["started_at"].isoformat() if m.get("started_at") else None,
        "finished_at": m["finished_at"].isoformat() if m.get("finished_at") else None,
    }


def list_runs(limit: int = 30, trade_date: Any = None) -> list[dict[str, Any]]:
    schema.ensure_schema_once(get_engine())
    t = schema.ai_shortline_runs
    stmt = select(t).order_by(desc(t.c.id)).limit(max(1, min(int(limit), 100)))
    if trade_date is not None:
        stmt = select(t).where(t.c.trade_date == trade_date).order_by(desc(t.c.id)).limit(10)
    with session_scope() as session:
        rows = session.execute(stmt).all()
    return [_serialize_run(r) for r in rows]


def get_run(run_id: int) -> dict[str, Any] | None:
    schema.ensure_schema_once(get_engine())
    t = schema.ai_shortline_runs
    with session_scope() as session:
        row = session.execute(select(t).where(t.c.id == run_id)).first()
    return _serialize_run(row) if row else None


def get_run_events(run_id: int) -> list[dict[str, Any]]:
    schema.ensure_schema_once(get_engine())
    ev = schema.ai_shortline_run_events
    with session_scope() as session:
        rows = session.execute(select(ev).where(ev.c.run_id == run_id).order_by(ev.c.id)).all()
    out = []
    for r in rows:
        m = r._mapping
        out.append({
            "id": m["id"],
            "kind": m["kind"],
            "title": m["title"],
            "summary": m.get("summary"),
            "detail": m.get("detail"),
            "tool_name": m.get("tool_name"),
            "args_json": m.get("args_json"),
            "duration_ms": m.get("duration_ms"),
            "is_error": m.get("is_error"),
            "created_at": m["created_at"].isoformat() if m.get("created_at") else None,
        })
    return out
