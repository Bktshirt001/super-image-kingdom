"""时间轴仓储：SQLite 实现（演示最小集）。

children 不单独建表，用 parent_id 反查，避免两处真值。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import bindparam, text

from src.core import db
from src.core.schemas.common import StoryTime
from src.core.schemas.timeline import TimelineNode


class SqliteTimelineRepo:
    async def insert_node(self, node: TimelineNode, user_input: str = "") -> None:
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO timeline_node (node_id, session_id, parent_id, branch_id, "
                    "branch_root, story_min, action_type, duration_min, location, status) "
                    "VALUES (:nid, :sid, :pid, :bid, :root, :min, :atype, :dur, :loc, :status)"
                ),
                {
                    "nid": node.node_id, "sid": node.session_id, "pid": node.parent_id,
                    "bid": node.branch_id, "root": node.branch_root,
                    "min": node.story_time.total_minutes, "atype": node.action_type,
                    "dur": node.duration_min, "loc": node.location, "status": node.status,
                },
            )

    async def get_head(self, session_id: str, branch_id: str = "main") -> TimelineNode | None:
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT node_id, session_id, parent_id, branch_id, branch_root, story_min, "
                    "action_type, duration_min, location, status FROM timeline_node "
                    "WHERE session_id = :sid AND branch_id = :bid ORDER BY rowid DESC LIMIT 1"
                ),
                {"sid": session_id, "bid": branch_id},
            )
            row = r.mappings().first()
            return _row_to_node(dict(row)) if row else None

    async def get_node(self, node_id: str) -> TimelineNode | None:
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT node_id, session_id, parent_id, branch_id, branch_root, story_min, "
                    "action_type, duration_min, location, status FROM timeline_node "
                    "WHERE node_id = :nid"
                ),
                {"nid": node_id},
            )
            row = r.mappings().first()
            return _row_to_node(dict(row)) if row else None

    async def set_status(self, node_ids: list[str], status: str) -> int:
        """批量改节点状态：回溯重写把目标之后的节点标 deprecated（不删除，可恢复）。"""
        if not node_ids:
            return 0
        stmt = text(
            "UPDATE timeline_node SET status = :status WHERE node_id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        async with db.write_session() as s:
            res = await s.execute(stmt, {"status": status, "ids": node_ids})
            return int(res.rowcount or 0)

    async def list_nodes(self, session_id: str, branch_id: str | None = None,
                         limit: int = 500) -> list[TimelineNode]:
        sql = ("SELECT node_id, session_id, parent_id, branch_id, branch_root, story_min, "
               "action_type, duration_min, location, status FROM timeline_node WHERE session_id = :sid")
        params: dict[str, Any] = {"sid": session_id, "n": limit}
        if branch_id:
            sql += " AND branch_id = :bid"
            params["bid"] = branch_id
        sql += " ORDER BY story_min ASC, rowid ASC LIMIT :n"
        async with db.read_session() as s:
            r = await s.execute(text(sql), params)
            return [_row_to_node(dict(x)) for x in r.mappings()]


def _row_to_node(row: dict[str, Any]) -> TimelineNode:
    return TimelineNode(
        node_id=row["node_id"],
        session_id=row["session_id"],
        parent_id=row["parent_id"],
        branch_id=row["branch_id"],
        branch_root=row["branch_root"],
        story_time=StoryTime.from_minutes(int(row["story_min"] or 0)),
        action_type=row["action_type"] or "交谈",
        duration_min=int(row["duration_min"] or 0),
        location=row["location"],
        status=row["status"] or "active",
    )