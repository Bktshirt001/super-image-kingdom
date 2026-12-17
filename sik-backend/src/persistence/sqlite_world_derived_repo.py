"""世界观衍生仓储：world_derived 的存取（按世界/存档/分支隔离）。"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text

from src.core import db
from src.core.schemas.world import WorldDerived

_COLS = (
    "wid, world_id, session_id, branch_id, source_node_id, parent_topic, summary, "
    "confidence, source, importance, tags, conflict_check, status, created_at_min"
)


class SqliteWorldDerivedRepo:
    async def save(self, derived: WorldDerived) -> str:
        wid = derived.wid or f"wdr_{uuid.uuid4().hex[:12]}"
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO world_derived (wid, world_id, session_id, branch_id, "
                    "source_node_id, parent_topic, summary, confidence, source, importance, "
                    "tags, conflict_check, status, created_at_min) VALUES (:wid, :world_id, "
                    ":session_id, :branch_id, :source_node_id, :parent_topic, :summary, "
                    ":confidence, :source, :importance, :tags, :conflict_check, :status, "
                    ":created_at_min) ON CONFLICT(wid) DO UPDATE SET world_id=:world_id, "
                    "parent_topic=:parent_topic, summary=:summary, confidence=:confidence, "
                    "importance=:importance, tags=:tags, conflict_check=:conflict_check, "
                    "status=:status"
                ),
                {
                    "wid": wid, "world_id": derived.world_id,
                    "session_id": derived.session_id, "branch_id": derived.branch_id,
                    "source_node_id": derived.source_node_id,
                    "parent_topic": derived.parent_topic, "summary": derived.summary,
                    "confidence": float(derived.confidence), "source": derived.source,
                    "importance": int(derived.importance),
                    "tags": json.dumps(derived.tags, ensure_ascii=False),
                    "conflict_check": derived.conflict_check, "status": derived.status,
                    "created_at_min": int(derived.created_at_min),
                },
            )
        return wid

    async def get(self, wid: str) -> WorldDerived | None:
        async with db.read_session() as s:
            r = await s.execute(
                text(f"SELECT {_COLS} FROM world_derived WHERE wid = :wid"),
                {"wid": wid},
            )
            row = r.mappings().first()
            return _row_to_derived(dict(row)) if row else None

    async def list_by_ids(self, wids: list[str]) -> list[WorldDerived]:
        if not wids:
            return []
        rows: list[WorldDerived] = []
        async with db.read_session() as s:
            for wid in wids:
                r = await s.execute(
                    text(f"SELECT {_COLS} FROM world_derived WHERE wid = :wid"),
                    {"wid": wid},
                )
                row = r.mappings().first()
                if row:
                    rows.append(_row_to_derived(dict(row)))
        return rows

    async def list_derived(
        self,
        world_id: str | None = None,
        *,
        session_id: str | None = None,
        branch_id: str | None = None,
        status: str | None = None,
        source: str | None = None,
        limit: int = 100,
    ) -> list[WorldDerived]:
        where: list[str] = []
        params: dict[str, Any] = {"n": limit}
        if world_id is not None:
            where.append("world_id = :world_id")
            params["world_id"] = world_id
        if session_id is not None:
            where.append("session_id = :session_id")
            params["session_id"] = session_id
        if branch_id is not None:
            where.append("branch_id = :branch_id")
            params["branch_id"] = branch_id
        if status is not None:
            where.append("status = :status")
            params["status"] = status
        if source is not None:
            where.append("source = :source")
            params["source"] = source
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    f"SELECT {_COLS} FROM world_derived {clause} "
                    "ORDER BY created_at_min DESC, wid DESC LIMIT :n"
                ),
                params,
            )
            return [_row_to_derived(dict(x)) for x in r.mappings()]

    async def list_until(
        self,
        session_id: str,
        branch_id: str = "main",
        until_min: int = 1 << 30,
        limit: int = 500,
    ) -> list[WorldDerived]:
        """分叉拷贝：只搬目标时刻之前的衍生设定，之后的属于另一条时间线。"""
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    f"SELECT {_COLS} FROM world_derived WHERE session_id = :sid "
                    "AND branch_id = :bid AND created_at_min <= :until "
                    "ORDER BY created_at_min ASC, wid ASC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "until": until_min, "n": limit},
            )
            return [_row_to_derived(dict(x)) for x in r.mappings()]

    async def delete_world(self, world_id: str) -> int:
        """删除一个世界的全部衍生设定（删世界时调用）。"""
        async with db.write_session() as s:
            res = await s.execute(
                text("DELETE FROM world_derived WHERE world_id = :wid"),
                {"wid": world_id},
            )
            return int(res.rowcount or 0)

    async def delete(self, wid: str) -> int:
        """删除一条衍生设定（用户手动删除，或已写回世界书后收尾）。"""
        async with db.write_session() as s:
            res = await s.execute(
                text("DELETE FROM world_derived WHERE wid = :wid"),
                {"wid": wid},
            )
            return int(res.rowcount or 0)

    async def set_status(self, wid: str, status: str) -> int:
        async with db.write_session() as s:
            res = await s.execute(
                text("UPDATE world_derived SET status = :status WHERE wid = :wid"),
                {"status": status, "wid": wid},
            )
            return int(res.rowcount or 0)

    async def reject_after(
        self, session_id: str, branch_id: str, cutoff_min: int
    ) -> int:
        """回溯（replay）到某个时刻后：那一刻之后的衍生设定不再算数。"""
        async with db.write_session() as s:
            res = await s.execute(
                text(
                    "UPDATE world_derived SET status = 'rejected' WHERE session_id = :sid "
                    "AND branch_id = :bid AND created_at_min > :cutoff "
                    "AND status != 'rejected'"
                ),
                {"sid": session_id, "bid": branch_id, "cutoff": cutoff_min},
            )
            return int(res.rowcount or 0)


def _row_to_derived(row: dict[str, Any]) -> WorldDerived:
    tags = row.get("tags")
    if isinstance(tags, str):
        try:
            tags = json.loads(tags or "[]")
        except ValueError:
            tags = []
    return WorldDerived(
        wid=row["wid"],
        world_id=row["world_id"] or "",
        session_id=row.get("session_id") or "",
        branch_id=row.get("branch_id") or "main",
        source_node_id=row.get("source_node_id") or "",
        parent_topic=row["parent_topic"] or "",
        summary=row["summary"] or "",
        confidence=float(row["confidence"] or 0.0),
        source=row["source"] or "auto-derived",
        importance=int(row["importance"] or 3),
        tags=tags if isinstance(tags, list) else [],
        conflict_check=row["conflict_check"] or "none",
        status=row["status"] or "pending_review",
        created_at_min=int(row["created_at_min"] or 0),
    )
