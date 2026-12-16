"""热窗口片段仓储：SQLite 实现（演示最小集）。

seq 单调递增是前端断线补齐的前提，唯一索引 (session, branch, seq) 兜底。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text

from src.core import db
from src.core.schemas.segment import StoredSegment, segment_from_payload


class SqliteMemoryRepo:
    async def next_seq(self, session_id: str, branch_id: str = "main") -> int:
        # 必须同时看归档表：长跃迁硬重置会把热窗口搬进 segment_archive 并清空 hot_segment，
        # 只查热窗口会让重置后的第一轮又从 seq=1 开始，前端按 seq 合并时直接撞车。
        async with db.read_session() as s:
            r = await s.execute(
                text("SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM ("
                     "SELECT seq FROM hot_segment WHERE session_id = :sid AND branch_id = :bid "
                     "UNION ALL "
                     "SELECT seq FROM segment_archive WHERE session_id = :sid AND branch_id = :bid"
                     ")"),
                {"sid": session_id, "bid": branch_id},
            )
            return int(r.scalar_one())

    async def append_hot(self, segments: list[StoredSegment]) -> int:
        if not segments:
            return 0
        rows = [{
            "seg_id": seg.seg_id or f"seg_{uuid.uuid4().hex[:12]}",
            "sid": seg.session_id,
            "bid": seg.branch_id,
            "nid": seg.node_id,
            "seq": seg.seq,
            "min": seg.story_min,
            "type": seg.segment.type,
            "payload": json.dumps(seg.segment.model_dump(), ensure_ascii=False),
        } for seg in segments]

        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO hot_segment (seg_id, session_id, branch_id, node_id, seq, "
                    "story_min, type, payload) VALUES (:seg_id, :sid, :bid, :nid, :seq, :min, :type, :payload)"
                ),
                rows,
            )
        return len(rows)

    async def get_hot_segments(self, session_id: str, branch_id: str = "main",
                               since_min: int = 0, limit: int = 500) -> list[StoredSegment]:
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT seg_id, session_id, branch_id, node_id, seq, story_min, payload "
                    "FROM hot_segment WHERE session_id = :sid AND branch_id = :bid "
                    "AND story_min >= :since ORDER BY seq ASC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "since": since_min, "n": limit},
            )
            return [_row_to_segment(dict(x)) for x in r.mappings()]

    async def recent_segments(self, session_id: str, branch_id: str = "main",
                              limit: int = 12) -> list[StoredSegment]:
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT seg_id, session_id, branch_id, node_id, seq, story_min, payload "
                    "FROM hot_segment WHERE session_id = :sid AND branch_id = :bid "
                    "ORDER BY seq DESC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "n": limit},
            )
            rows = [_row_to_segment(dict(x)) for x in r.mappings()]
        return list(reversed(rows))

    async def clear_hot(self, session_id: str, branch_id: str = "main") -> int:
        async with db.write_session() as s:
            res = await s.execute(
                text("DELETE FROM hot_segment WHERE session_id = :sid AND branch_id = :bid"),
                {"sid": session_id, "bid": branch_id},
            )
            return int(res.rowcount or 0)

    async def count(self, session_id: str, branch_id: str = "main") -> int:
        async with db.read_session() as s:
            r = await s.execute(
                text("SELECT count(*) FROM hot_segment WHERE session_id = :sid AND branch_id = :bid"),
                {"sid": session_id, "bid": branch_id},
            )
            return int(r.scalar_one())

    # ---------------------------------------------------------------- 归档
    async def archive_hot(self, session_id: str, branch_id: str = "main") -> int:
        """把热窗口整批搬进 segment_archive（保留 seq，前端仍能补齐历史）。"""
        rows = await self._hot_rows(session_id, branch_id)
        if not rows:
            return 0
        payload = [{
            "seg_id": r["seg_id"], "sid": r["session_id"], "bid": r["branch_id"],
            "nid": r["node_id"], "seq": int(r["seq"]), "min": int(r["story_min"]),
            "type": r["type"], "payload": r["payload"],
        } for r in rows]

        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO segment_archive (seg_id, session_id, branch_id, seq, node_id, "
                    "story_min, type, payload) VALUES (:seg_id, :sid, :bid, :seq, :nid, :min, "
                    ":type, :payload) ON CONFLICT(seg_id) DO NOTHING"
                ),
                payload,
            )
        return len(payload)

    async def list_segments(self, session_id: str, branch_id: str = "main",
                            since_seq: int = 0, limit: int = 500) -> list[StoredSegment]:
        """热窗口 + 归档合并按 seq 排序；历史被重置过也不会缺块。"""
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT seg_id, session_id, branch_id, node_id, seq, story_min, payload "
                    "FROM hot_segment WHERE session_id = :sid AND branch_id = :bid "
                    "UNION ALL "
                    "SELECT seg_id, session_id, branch_id, node_id, seq, story_min, payload "
                    "FROM segment_archive WHERE session_id = :sid AND branch_id = :bid "
                    "ORDER BY seq ASC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "n": limit},
            )
            rows = [_row_to_segment(dict(x)) for x in r.mappings()]
        return [seg for seg in rows if seg.seq > since_seq]

    async def _hot_rows(self, session_id: str, branch_id: str) -> list[dict[str, Any]]:
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT seg_id, session_id, branch_id, node_id, seq, story_min, type, payload "
                    "FROM hot_segment WHERE session_id = :sid AND branch_id = :bid ORDER BY seq ASC"
                ),
                {"sid": session_id, "bid": branch_id},
            )
            return [dict(x) for x in r.mappings()]



def _row_to_segment(row: dict[str, Any]) -> StoredSegment:
    payload: dict = json.loads(row["payload"])
    return StoredSegment(
        seg_id=row["seg_id"],
        session_id=row["session_id"],
        branch_id=row["branch_id"],
        node_id=row["node_id"],
        seq=int(row["seq"]),
        story_min=int(row["story_min"]),
        segment=segment_from_payload(payload),
    )