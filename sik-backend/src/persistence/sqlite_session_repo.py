"""会话仓储：SQLite 实现（演示最小集）。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from src.core import db

_COLS = ("session_id, title, world_id, protagonist_id, story_min, branch_id, "
         "cover, state, created_at, updated_at")


class SqliteSessionRepo:
    async def create(self, session_id: str, title: str, world_id: str | None = None,
                     protagonist_id: str | None = None) -> dict[str, Any]:
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO session (session_id, title, world_id, protagonist_id) "
                    "VALUES (:sid, :title, :world, :proto)"
                ),
                {"sid": session_id, "title": title, "world": world_id, "proto": protagonist_id},
            )
        row = await self.get(session_id)
        assert row is not None
        return row

    async def get(self, session_id: str) -> dict[str, Any] | None:
        async with db.read_session() as s:
            r = await s.execute(
                text(f"SELECT {_COLS} FROM session WHERE session_id = :sid"),  # noqa: S608
                {"sid": session_id},
            )
            row = r.mappings().first()
            return dict(row) if row else None

    async def list(self, limit: int = 100, world_id: str | None = None) -> list[dict[str, Any]]:
        sql = f"SELECT {_COLS} FROM session"  # noqa: S608
        params: dict[str, Any] = {"n": max(1, min(limit, 500))}
        if world_id:
            sql += " WHERE world_id = :wid"
            params["wid"] = world_id
        sql += " ORDER BY updated_at DESC LIMIT :n"
        async with db.read_session() as s:
            r = await s.execute(text(sql), params)
            return [dict(x) for x in r.mappings()]

    async def delete(self, session_id: str) -> bool:
        """删除会话及其全部附属数据（片段、归档、事件、角色、位置、衍生、时间轴与快照）。"""
        params = {"sid": session_id}
        async with db.write_session() as s:
            for sql in (
                "DELETE FROM hot_segment WHERE session_id = :sid",
                "DELETE FROM segment_archive WHERE session_id = :sid",
                "DELETE FROM event_memory WHERE session_id = :sid",
                "DELETE FROM character_state WHERE session_id = :sid",
                "DELETE FROM character_area WHERE session_id = :sid",
                "DELETE FROM world_derived WHERE session_id = :sid",
                "DELETE FROM embedding_cache WHERE session_id = :sid",
                "DELETE FROM node_snapshot WHERE node_id IN "
                "(SELECT node_id FROM timeline_node WHERE session_id = :sid)",
                "DELETE FROM timeline_node WHERE session_id = :sid",
            ):
                await s.execute(text(sql), params)
            res = await s.execute(
                text("DELETE FROM session WHERE session_id = :sid"), params
            )
            return bool(res.rowcount)

    async def update(self, session_id: str, **fields: Any) -> None:
        allowed = {"title", "world_id", "protagonist_id", "story_min", "branch_id", "state", "cover"}
        patch = {k: v for k, v in fields.items() if k in allowed}
        if not patch:
            return
        sets = ", ".join(f"{k} = :{k}" for k in patch)
        patch["sid"] = session_id
        async with db.write_session() as s:
            await s.execute(
                text(f"UPDATE session SET {sets}, updated_at = datetime('now') "  # noqa: S608
                     "WHERE session_id = :sid"),
                patch,
            )