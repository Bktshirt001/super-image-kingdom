"""事件记忆仓储：存取 + 关键词召回（FTS5 trigram 优先，缺失或词太短时回落 LIKE）。"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text

from src.core import db
from src.core.schemas.memory import EventMemory

FTS_MIN_CHARS = 3


def _fts_query(keyword: str) -> str:
    """把关键词包成 FTS5 短语并转义引号（trigram 分词要求关键词至少 3 个字符）。"""
    return '"' + keyword.replace('"', '""') + '"'


class SqliteEventRepo:
    async def upsert(self, event: EventMemory) -> str:
        event_id = event.event_id or f"evt_{uuid.uuid4().hex[:12]}"
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO event_memory (event_id, session_id, branch_id, time_mark, "
                    "participants, summary, importance, tags, memory_level, last_triggered_min, "
                    "trigger_count, status) VALUES (:eid, :sid, :bid, :tm, :parts, :summary, "
                    ":imp, :tags, :ml, :trig, :cnt, :status) "
                    "ON CONFLICT(event_id) DO UPDATE SET summary=:summary, importance=:imp, "
                    "tags=:tags, memory_level=:ml, status=:status"
                ),
                {
                    "eid": event_id, "sid": event.session_id, "bid": event.branch_id,
                    "tm": event.time_mark,
                    "parts": json.dumps(event.participants, ensure_ascii=False),
                    "summary": event.summary, "imp": event.importance,
                    "tags": json.dumps(event.tags, ensure_ascii=False),
                    "ml": event.memory_level, "trig": event.last_triggered_min,
                    "cnt": event.trigger_count, "status": event.status,
                },
            )
        return event_id

    async def recent(self, session_id: str, branch_id: str = "main",
                     limit: int = 30) -> list[EventMemory]:
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT event_id, session_id, branch_id, time_mark, participants, summary, "
                    "importance, tags, memory_level, last_triggered_min, trigger_count, status "
                    "FROM event_memory WHERE session_id = :sid AND branch_id = :bid "
                    "AND status != 'cold' ORDER BY time_mark DESC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "n": limit},
            )
            return [_row_to_event(dict(x)) for x in r.mappings()]

    async def list_until(self, session_id: str, branch_id: str = "main",
                         until_min: int = 1 << 30, limit: int = 500) -> list[EventMemory]:
        """分支拷贝用：只搬目标时刻之前的往事，之后的属于另一条时间线。"""
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT event_id, session_id, branch_id, time_mark, participants, summary, "
                    "importance, tags, memory_level, last_triggered_min, trigger_count, status "
                    "FROM event_memory WHERE session_id = :sid AND branch_id = :bid "
                    "AND time_mark <= :until ORDER BY time_mark ASC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "until": until_min, "n": limit},
            )
            return [_row_to_event(dict(x)) for x in r.mappings()]

    async def list_rumors(self, session_id: str, branch_id: str = "main",
                          limit: int = 2) -> list[EventMemory]:
        """不在场事件（tick 写入、tags 含 tick）且还没被「听说过」的，按时间从早到晚。"""
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT event_id, session_id, branch_id, time_mark, participants, summary, "
                    "importance, tags, memory_level, last_triggered_min, trigger_count, status "
                    "FROM event_memory WHERE session_id = :sid AND branch_id = :bid "
                    "AND status != 'cold' AND trigger_count = 0 AND tags LIKE '%\"tick\"%' "
                    "ORDER BY time_mark ASC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "n": limit},
            )
            return [_row_to_event(dict(x)) for x in r.mappings()]

    async def search(self, session_id: str, keyword: str, branch_id: str = "main",
                     limit: int = 10) -> list[EventMemory]:
        """关键词召回：FTS5(trigram) 命中优先；短词或没有 FTS 表时回落 LIKE。"""
        kw = (keyword or "").strip()
        if not kw:
            return []
        if len(kw) >= FTS_MIN_CHARS:
            rows = await self._search_fts(session_id, kw, branch_id, limit)
            if rows is not None:
                return rows
        return await self._search_like(session_id, kw, branch_id, limit)

    async def _search_fts(self, session_id: str, kw: str, branch_id: str,
                          limit: int) -> list[EventMemory] | None:
        """FTS5 路径；表/分词器不可用时返回 None，由调用方回落 LIKE。"""
        try:
            async with db.read_session() as s:
                r = await s.execute(
                    text(
                        "SELECT e.event_id, e.session_id, e.branch_id, e.time_mark, e.participants, "
                        "e.summary, e.importance, e.tags, e.memory_level, e.last_triggered_min, "
                        "e.trigger_count, e.status "
                        "FROM event_memory e JOIN event_fts ON event_fts.rowid = e.rowid "
                        "WHERE event_fts MATCH :q AND e.session_id = :sid AND e.branch_id = :bid "
                        "AND e.status != 'cold' "
                        "ORDER BY e.importance DESC, e.time_mark DESC LIMIT :n"
                    ),
                    {"q": _fts_query(kw), "sid": session_id, "bid": branch_id, "n": limit},
                )
                return [_row_to_event(dict(x)) for x in r.mappings()]
        except Exception:
            return None

    async def _search_like(self, session_id: str, kw: str, branch_id: str,
                           limit: int) -> list[EventMemory]:
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT event_id, session_id, branch_id, time_mark, participants, summary, "
                    "importance, tags, memory_level, last_triggered_min, trigger_count, status "
                    "FROM event_memory WHERE session_id = :sid AND branch_id = :bid "
                    "AND status != 'cold' AND summary LIKE :kw "
                    "ORDER BY importance DESC, time_mark DESC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "kw": f"%{kw}%", "n": limit},
            )
            return [_row_to_event(dict(x)) for x in r.mappings()]

    async def set_status(self, event_ids: list[str], status: str) -> int:
        if not event_ids:
            return 0
        async with db.write_session() as s:
            res = await s.execute(
                text("UPDATE event_memory SET status = :status WHERE event_id = :eid"),
                [{"status": status, "eid": eid} for eid in event_ids],
            )
            return int(res.rowcount or 0)

    async def touch(self, event_ids: list[str], now_min: int) -> int:
        if not event_ids:
            return 0
        async with db.write_session() as s:
            res = await s.execute(
                text("UPDATE event_memory SET last_triggered_min = :now, "
                     "trigger_count = trigger_count + 1 WHERE event_id = :eid"),
                [{"now": now_min, "eid": eid} for eid in event_ids],
            )
            return int(res.rowcount or 0)


def _row_to_event(row: dict[str, Any]) -> EventMemory:
    return EventMemory(
        event_id=row["event_id"],
        session_id=row["session_id"],
        branch_id=row["branch_id"] or "main",
        time_mark=int(row["time_mark"] or 0),
        participants=json.loads(row["participants"] or "[]"),
        summary=row["summary"] or "",
        importance=int(row["importance"] or 3),
        tags=json.loads(row["tags"] or "[]"),
        memory_level=row["memory_level"] or "L2",
        last_triggered_min=int(row["last_triggered_min"] or 0),
        trigger_count=int(row["trigger_count"] or 0),
        status=row["status"] or "active",
    )
