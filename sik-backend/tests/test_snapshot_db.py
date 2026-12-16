"""快照与分叉回溯集成测试：真实 SQLite + 全部迁移。

要证明的三件事：
1. fork 出来的新会话是一份**独立副本**（节点 id 全换、seq 连续、角色/位置/快照都在），
   且原会话一个字节都没动；
2. replay 回溯把目标之后的节点标 deprecated 但不删除（可恢复），会话时钟回拨；
3. view 是只读，不写任何状态。
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from src.core import db
from src.core.schemas.character import CharacterState
from src.core.schemas.common import StoryTime
from src.core.schemas.memory import EventMemory
from src.core.schemas.segment import NarrativeSegment, SpeechSegment, StoredSegment
from src.core.schemas.timeline import TimelineNode
from src.persistence.sqlite_character_repo import SqliteCharacterRepo
from src.persistence.sqlite_event_repo import SqliteEventRepo
from src.persistence.sqlite_memory_repo import SqliteMemoryRepo
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.persistence.sqlite_snapshot_repo import SqliteSnapshotRepo
from src.persistence.sqlite_space_repo import SqliteSpaceRepo
from src.persistence.sqlite_timeline_repo import SqliteTimelineRepo
from src.services.snapshot_service.service import SnapshotService

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


@pytest.fixture()
def env(tmp_path: Path):
    db_path = tmp_path / "sik.db"
    conn = sqlite3.connect(db_path)
    try:
        for sql_file in sorted(MIGRATIONS.glob("*.sql")):
            conn.executescript(sql_file.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()

    db.init_engine(db_path)
    parts = {
        "sessions": SqliteSessionRepo(),
        "timeline": SqliteTimelineRepo(),
        "memory": SqliteMemoryRepo(),
        "characters": SqliteCharacterRepo(),
        "space": SqliteSpaceRepo(),
        "snapshots": SqliteSnapshotRepo(),
        "events": SqliteEventRepo(),
    }
    service = SnapshotService(
        parts["snapshots"],
        session_repo=parts["sessions"],
        timeline_repo=parts["timeline"],
        memory_repo=parts["memory"],
        character_repo=parts["characters"],
        space_repo=parts["space"],
        event_repo=parts["events"],
    )
    try:
        yield parts, service
    finally:
        asyncio.run(db.dispose())


def _node(node_id: str, minute: int, parent: str | None) -> TimelineNode:
    return TimelineNode(
        node_id=node_id, session_id="sess_a", parent_id=parent, branch_id="main",
        branch_root="node_1", story_time=StoryTime.from_minutes(minute),
        action_type="交谈", duration_min=30,
    )


def _seg(seg_id: str, node_id: str, seq: int, minute: int, text: str) -> StoredSegment:
    return StoredSegment(
        seg_id=seg_id, session_id="sess_a", branch_id="main", node_id=node_id,
        seq=seq, story_min=minute, segment=NarrativeSegment(content=text),
    )


async def _seed(parts: dict, service: SnapshotService) -> None:
    await parts["sessions"].create("sess_a", "酒馆的一夜", "world_tavern", "player")
    await parts["timeline"].insert_node(_node("node_1", 30, None))
    await parts["timeline"].insert_node(_node("node_2", 60, "node_1"))
    await parts["timeline"].insert_node(_node("node_3", 90, "node_2"))
    await parts["memory"].append_hot([
        _seg("seg_1", "node_1", 1, 30, "你推门走进酒馆。"),
        _seg("seg_2", "node_1", 2, 30, "老板抬头看了你一眼。"),
        _seg("seg_3", "node_2", 3, 60, "你要了一杯麦酒。"),
        StoredSegment(seg_id="seg_4", session_id="sess_a", branch_id="main", node_id="node_2",
                      seq=4, story_min=60,
                      segment=SpeechSegment(char_id="innkeeper", name="酒馆老板", text="打听点啥？")),
        _seg("seg_5", "node_3", 5, 90, "酒馆外的雨声大了些。"),
        _seg("seg_6", "node_3", 6, 90, "角落里有人低声争论。"),
    ])
    await parts["characters"].upsert(CharacterState(
        char_id="innkeeper", session_id="sess_a", branch_id="main", name="酒馆老板",
        tier="supporting", area_id="bar", weight=4, appear_count=2,
        notes='{"talkativeness": 2}',
    ))
    await parts["space"].restore_areas("sess_a", "main",
                                       {"player": "main_hall", "innkeeper": "bar"})
    # 往事：目标节点之前一条（应被搬走），之后一条（属于另一条时间线，不该跟过去）
    await parts["events"].upsert(EventMemory(
        event_id="evt_before", session_id="sess_a", time_mark=30,
        summary="老板说镇上最近不太平。", importance=4, tags=["镇上"],
    ))
    await parts["events"].upsert(EventMemory(
        event_id="evt_after", session_id="sess_a", time_mark=90,
        summary="你答应替佣兵带话。", importance=3,
    ))
    await service.capture(
        session_id="sess_a", branch_id="main", node_id="node_2",
        story_time=StoryTime.from_minutes(60),
        memory_digest="老板提到镇上最近不太平。",
        positions={"player": "main_hall", "innkeeper": "bar"},
        graph_version="v1",
        hot_tail=[{"type": "speech", "text": "打听点啥？"}],
    )


def test_fork_copies_prefix_and_keeps_original(env) -> None:
    parts, service = env

    async def flow() -> dict:
        await _seed(parts, service)
        return await service.fork("node_2", title="酒馆的一夜 · 分支")

    result = asyncio.run(flow())
    assert result["nodes_copied"] == 2
    assert result["segments_copied"] == 4      # 只搬到目标节点为止，node_3 的两段不跟过来
    assert result["characters_copied"] == 1
    assert result["events_copied"] == 1        # 只有 30 分钟那条往事跟过来
    assert result["node_id"] != "node_2"

    async def verify() -> None:
        new_sid = result["session_id"]
        sess = await parts["sessions"].get(new_sid)
        assert sess is not None and sess["story_min"] == 60
        assert sess["protagonist_id"] == "player"

        nodes = await parts["timeline"].list_nodes(new_sid, "main")
        assert len(nodes) == 2
        assert nodes[0].parent_id is None and nodes[1].parent_id == nodes[0].node_id
        assert all(n.branch_root == nodes[0].node_id for n in nodes)
        # 旧 id「node_1」不是孤立含义：新会话里不能出现原节点 id
        assert not ({n.node_id for n in nodes} & {"node_1", "node_2"})

        segs = await parts["memory"].list_segments(new_sid, "main")
        assert [s.seq for s in segs] == [1, 2, 3, 4]
        assert segs[-1].segment.type == "speech"
        assert segs[-1].segment.text == "打听点啥？"

        states = await parts["characters"].list_all(new_sid, "main")
        assert [s.char_id for s in states] == ["innkeeper"]
        assert states[0].appear_count == 2

        areas = await parts["space"].get_areas(new_sid, "main")
        assert areas == {"player": "main_hall", "innkeeper": "bar"}

        events = await parts["events"].list_until(new_sid, "main", 10**9)
        assert [e.summary for e in events] == ["老板说镇上最近不太平。"]
        assert all(e.session_id == new_sid for e in events)

        snap = await parts["snapshots"].get(result["node_id"])
        assert snap is not None
        assert snap.memory_digest.startswith("老板提到镇上")
        assert snap.area_graph_version == "v1"
        assert len(snap.character_states) == 1

        # 原会话没被动过
        src_nodes = await parts["timeline"].list_nodes("sess_a", "main")
        assert [n.node_id for n in src_nodes] == ["node_1", "node_2", "node_3"]
        src_segs = await parts["memory"].list_segments("sess_a", "main")
        assert len(src_segs) == 6
        assert (await parts["sessions"].get("sess_a"))["story_min"] == 0

    asyncio.run(verify())


def test_replay_rewind_deprecates_later_nodes(env) -> None:
    parts, service = env

    async def flow():
        await _seed(parts, service)
        return await service.rewind("node_1", mode="replay")

    jump = asyncio.run(flow())
    assert jump.mode == "replay"
    assert jump.deprecated_count == 2

    async def verify() -> None:
        nodes = await parts["timeline"].list_nodes("sess_a", "main")
        by_id = {n.node_id: n for n in nodes}
        assert by_id["node_1"].status == "active"
        assert by_id["node_2"].status == "deprecated"
        assert by_id["node_3"].status == "deprecated"
        assert (await parts["sessions"].get("sess_a"))["story_min"] == 30
        # 片段保留：回溯不是删除，历史仍可回看
        assert len(await parts["memory"].list_segments("sess_a", "main")) == 6

    asyncio.run(verify())


def test_view_rewind_is_read_only(env) -> None:
    parts, service = env

    async def flow():
        await _seed(parts, service)
        return await service.rewind("node_1", mode="view")

    jump = asyncio.run(flow())
    assert jump.mode == "view" and jump.deprecated_count == 0

    async def verify() -> None:
        nodes = await parts["timeline"].list_nodes("sess_a", "main")
        assert all(n.status == "active" for n in nodes)
        assert (await parts["sessions"].get("sess_a"))["story_min"] == 0

    asyncio.run(verify())


def test_list_for_session_reports_snapshot_presence(env) -> None:
    parts, service = env

    async def flow():
        await _seed(parts, service)
        return await service.list_for_session("sess_a")

    items = asyncio.run(flow())
    assert [i["node_id"] for i in items] == ["node_1", "node_2", "node_3"]
    assert [i["has_snapshot"] for i in items] == [False, True, False]
    assert items[1]["character_count"] == 1

def test_fork_clones_every_prefix_snapshot(env) -> None:
    """前缀里每个有快照的节点都要跟着搬家，否则回溯到中途会变成空白点。"""
    parts, service = env

    async def flow() -> tuple[dict, list[str], dict]:
        await _seed(parts, service)
        await service.capture(
            session_id="sess_a", branch_id="main", node_id="node_1",
            story_time=StoryTime.from_minutes(30), memory_digest="开场：推门进酒馆",
        )
        result = await service.fork("node_2")
        nodes = await parts["timeline"].list_nodes(result["session_id"], "main")
        snaps = await parts["snapshots"].list_for_nodes([n.node_id for n in nodes])
        sess = await parts["sessions"].get(result["session_id"])
        return result, [s.node_id for s in snaps], sess or {}

    result, snap_nodes, sess = asyncio.run(flow())
    assert len(snap_nodes) == 2                      # node_1 + node_2 的快照都被克隆
    assert "node_1" not in snap_nodes                # 挂在新节点 id 上，不是复用旧主键
    assert sess.get("branch_id") == "main"           # create() 不带 branch，fork 必须补
    assert sess.get("state") == "idle"
    assert sess.get("protagonist_id") == "player"