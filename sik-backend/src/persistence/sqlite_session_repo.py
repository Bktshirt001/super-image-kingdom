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
        async with db.write_session() as s:
            res = await s.execute(
                text("DELETE FROM session WHERE session_id = :sid"), {"sid": session_id}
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