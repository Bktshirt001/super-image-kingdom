"""节点快照仓储：SQLite 实现。

快照是「回到某个节点」的唯一依据：记忆摘要、角色状态、位置、区域图版本、热窗口尾巴
都存在这一行里。回溯分叉时不需要重放剧情，只要按快照重建即可。

归档片段（segment_archive）也归这里：长跃迁硬重置会把热窗口整批搬进归档，
两份数据必须一起看才不会缺块。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import bindparam, text

from src.core import db
from src.core.abstractions.snapshot_repo import SnapshotRepo
from src.core.schemas.common import StoryTime
from src.core.schemas.segment import StoredSegment, segment_from_payload
from src.core.schemas.timeline import NodeSnapshot

_COLS = ("node_id, story_min, memory_digest, event_ids, char_states, char_areas, "
         "area_graph_ver, derived_ids, hot_tail, created_at")


class SqliteSnapshotRepo(SnapshotRepo):
    async def save(self, snapshot: NodeSnapshot) -> None:
        payload = {
            "nid": snapshot.node_id,
            "min": snapshot.story_time.total_minutes,
            "digest": snapshot.memory_digest,
            "events": json.dumps(snapshot.event_ids, ensure_ascii=False),
            "chars": json.dumps(snapshot.character_states, ensure_ascii=False),
            "areas": json.dumps(snapshot.character_areas, ensure_ascii=False),
            "ver": snapshot.area_graph_version,
            "derived": json.dumps(snapshot.derived_world_ids, ensure_ascii=False),
            "tail": json.dumps(snapshot.hot_tail, ensure_ascii=False),
            "at": snapshot.created_at or _now(),
        }
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO node_snapshot (node_id, story_min, memory_digest, event_ids, "
                    "char_states, char_areas, area_graph_ver, derived_ids, hot_tail, created_at) "
                    "VALUES (:nid, :min, :digest, :events, :chars, :areas, :ver, :derived, :tail, :at) "
                    "ON CONFLICT(node_id) DO UPDATE SET story_min=:min, memory_digest=:digest, "
                    "event_ids=:events, char_states=:chars, char_areas=:areas, "
                    "area_graph_ver=:ver, derived_ids=:derived, hot_tail=:tail, created_at=:at"
                ),
                payload,
            )

    async def get(self, node_id: str) -> NodeSnapshot | None:
        async with db.read_session() as s:
            r = await s.execute(
                text(f"SELECT {_COLS} FROM node_snapshot WHERE node_id = :nid"),  # noqa: S608
                {"nid": node_id},
            )
            row = r.mappings().first()
            return _row_to_snapshot(dict(row)) if row else None

    async def list_for_nodes(self, node_ids: list[str]) -> list[NodeSnapshot]:
        """按节点 id 批量取（时间轴页一次要展示整条线，别逐条查）。"""
        if not node_ids:
            return []
        stmt = text(
            f"SELECT {_COLS} FROM node_snapshot WHERE node_id IN :ids"  # noqa: S608
        ).bindparams(bindparam("ids", expanding=True))
        async with db.read_session() as s:
            r = await s.execute(stmt, {"ids": node_ids})
            return [_row_to_snapshot(dict(x)) for x in r.mappings()]

    async def clone(self, src_node_id: str, dst_node_id: str) -> NodeSnapshot | None:
        snap = await self.get(src_node_id)
        if snap is None:
            return None
        dup = snap.model_copy(update={"node_id": dst_node_id, "created_at": _now()})
        await self.save(dup)
        return dup

    # ------------------------------------------------------------ 归档片段
    async def archive_segments(self, segments: list[StoredSegment]) -> int:
        if not segments:
            return 0
        rows = [{
            "seg_id": seg.seg_id,
            "sid": seg.session_id,
            "bid": seg.branch_id,
            "seq": seg.seq,
            "nid": seg.node_id,
            "min": seg.story_min,
            "type": seg.segment.type,
            "payload": json.dumps(seg.segment.model_dump(), ensure_ascii=False),
        } for seg in segments]
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO segment_archive (seg_id, session_id, branch_id, seq, node_id, "
                    "story_min, type, payload) VALUES (:seg_id, :sid, :bid, :seq, :nid, :min, "
                    ":type, :payload) ON CONFLICT(seg_id) DO NOTHING"
                ),
                rows,
            )
        return len(rows)

    async def list_archive(self, session_id: str, branch_id: str,
                           since_min: int = 0, limit: int = 500) -> list[StoredSegment]:
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT seg_id, session_id, branch_id, node_id, seq, story_min, payload "
                    "FROM segment_archive WHERE session_id = :sid AND branch_id = :bid "
                    "AND story_min >= :since ORDER BY seq ASC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "since": since_min, "n": limit},
            )
            return [_row_to_segment(dict(x)) for x in r.mappings()]


def _row_to_snapshot(row: dict[str, Any]) -> NodeSnapshot:
    return NodeSnapshot(
        node_id=row["node_id"],
        story_time=StoryTime.from_minutes(int(row["story_min"] or 0)),
        memory_digest=row["memory_digest"] or "",
        event_ids=_json_list(row["event_ids"]),
        character_states=_json_list(row["char_states"]),
        character_areas=_json_dict(row["char_areas"]),
        area_graph_version=row["area_graph_ver"],
        derived_world_ids=_json_list(row["derived_ids"]),
        hot_tail=_json_list(row["hot_tail"]),
        created_at=row["created_at"] or "",
    )


def _row_to_segment(row: dict[str, Any]) -> StoredSegment:
    return StoredSegment(
        seg_id=row["seg_id"],
        session_id=row["session_id"],
        branch_id=row["branch_id"],
        node_id=row["node_id"],
        seq=int(row["seq"]),
        story_min=int(row["story_min"]),
        segment=segment_from_payload(json.loads(row["payload"])),
    )


def _json_list(raw: Any) -> list:
    if not raw:
        return []
    try:
        data = json.loads(raw) if isinstance(raw, str) else list(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _json_dict(raw: Any) -> dict[str, str]:
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
