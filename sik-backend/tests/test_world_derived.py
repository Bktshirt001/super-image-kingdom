"""世界观自动衍生：仓储、仅 promoted 生效、任务解析去重、_derive_world、fork 复制与回溯失效。"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from src.core import db
from src.core.exceptions import AppError, NotFoundError
from src.core.schemas.common import StoryTime
from src.core.schemas.segment import NarrativeSegment
from src.core.schemas.timeline import TimelineNode
from src.core.schemas.world import WorldDerived
from src.llm.tasks import world_derive_task
from src.persistence.sqlite_character_repo import SqliteCharacterRepo
from src.persistence.sqlite_event_repo import SqliteEventRepo
from src.persistence.sqlite_memory_repo import SqliteMemoryRepo
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.persistence.sqlite_snapshot_repo import SqliteSnapshotRepo
from src.persistence.sqlite_space_repo import SqliteSpaceRepo
from src.persistence.sqlite_timeline_repo import SqliteTimelineRepo
from src.persistence.sqlite_world_derived_repo import SqliteWorldDerivedRepo
from src.services.narrative_service.service import NarrativeService
from src.services.snapshot_service.service import SnapshotService
from src.services.world_service.service import WorldService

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
        "derived": SqliteWorldDerivedRepo(),
    }
    try:
        yield parts
    finally:
        asyncio.run(db.dispose())


def _derived(
    *, wid: str = "", world_id: str = "w1", session_id: str = "sess_a",
    branch_id: str = "main", parent_topic: str = "旧矿",
    summary: str = "渡鸦坡的旧矿三年前就塌了。", importance: int = 3,
    confidence: float = 0.6, tags: list[str] | None = None,
    status: str = "pending_review", created_at_min: int = 0,
    source_node_id: str = "", source: str = "auto-derived",
) -> WorldDerived:
    return WorldDerived(
        wid=wid, world_id=world_id, session_id=session_id, branch_id=branch_id,
        parent_topic=parent_topic, summary=summary, confidence=confidence,
        source=source, importance=importance, tags=tags or [], status=status,
        created_at_min=created_at_min, source_node_id=source_node_id,
    )


class _Resp:
    def __init__(self, content: str) -> None:
        self.content = content


class FakeClient:
    provider = "openai_compat"
    model = "fake"

    def __init__(self, content: str) -> None:
        self.content = content
        self.prompts: list[str] = []

    async def chat_completion(self, messages, temperature=0.7, max_tokens=1024,
                              response_format="text", timeout_s=60.0):
        self.prompts.append("\n".join(m.content for m in messages))
        return _Resp(self.content)


class MockClient:
    provider = "mock"
    model = "mock"


def test_repo_save_list_review_and_reject_after(env) -> None:
    repo: SqliteWorldDerivedRepo = env["derived"]

    async def go():
        w1 = await repo.save(_derived(summary="渡鸦坡旧矿三年前塌了。", created_at_min=30,
                                      source_node_id="node_1"))
        w2 = await repo.save(_derived(summary="镇上多了个收税的税吏。", created_at_min=60,
                                      source_node_id="node_2"))
        other = await repo.save(_derived(session_id="sess_b", summary="别人的存档。",
                                         created_at_min=60))
        assert w1.startswith("wdr_") and w1 != w2
        assert (await repo.get(w1)).summary == "渡鸦坡旧矿三年前塌了。"

        rows = await repo.list_derived("w1", session_id="sess_a", branch_id="main")
        assert [r.wid for r in rows] == [w2, w1]
        assert any(w["wid"] == other for w in [r.model_dump() for r in
                                                await repo.list_derived("w1")])

        assert await repo.set_status(w1, "promoted") == 1
        promoted = await repo.list_derived("w1", session_id="sess_a", status="promoted")
        assert [r.wid for r in promoted] == [w1]

        until = await repo.list_until("sess_a", "main", 30)
        assert [r.wid for r in until] == [w1]

        assert await repo.reject_after("sess_a", "main", 30) == 1
        assert (await repo.get(w2)).status == "rejected"
        assert (await repo.get(w1)).status == "promoted"

    asyncio.run(go())


def test_world_service_only_promoted_derived_takes_effect(env, tmp_path: Path) -> None:
    repo: SqliteWorldDerivedRepo = env["derived"]

    async def go():
        promoted = await repo.save(_derived(
            status="promoted", summary="渡鸦坡的旧矿三年前塌了。", parent_topic="渡鸦坡",
            tags=["旧矿"], created_at_min=30,
        ))
        await repo.save(_derived(status="pending_review", summary="尚未确认的传闻。",
                                 parent_topic="传闻", created_at_min=40))
        await repo.save(_derived(status="rejected", summary="已被否定的说法。",
                                 parent_topic="否定", created_at_min=50))
        await repo.save(_derived(status="promoted", session_id="sess_b",
                                 summary="别人存档里确认的设定。", created_at_min=30))

        world = WorldService(worlds_dir=tmp_path / "worlds", derived_repo=repo)
        core = await world.load_core("w1", session_id="sess_a", branch_id="main")
        assert "渡鸦坡的旧矿三年前塌了。" in core
        assert "尚未确认的传闻" not in core
        assert "已被否定的说法" not in core
        assert "别人存档里确认的设定" not in core

        hits = await world.search("w1", "渡鸦坡 旧矿", limit=5,
                                  session_id="sess_a", branch_id="main")
        assert any(h.get("derived") and h["entry_id"] == promoted for h in hits)
        missed = await world.search("w1", "否定", limit=5,
                                    session_id="sess_a", branch_id="main")
        assert missed == []

        item = await world.review_derived("w1", promoted, action="pending")
        assert item.status == "pending_review"
        item = await world.review_derived("w1", promoted, action="adopt")
        assert item.status == "promoted"
        item = await world.review_derived("w1", promoted, action="reject")
        assert item.status == "rejected"

    asyncio.run(go())


def test_world_derive_task_parses_clamps_and_dedupes() -> None:
    payload = (
        '{"derived":['
        '{"parent_topic":"旧矿","summary":"渡鸦坡的旧矿三年前塌了，没人敢再下去。",'
        '"importance":9,"confidence":2,"tags":["传闻","旧矿","传闻","x"]},'
        '{"parent_topic":"已知","summary":"酒馆老板左手少一根小指。",'
        '"importance":3,"confidence":0.7,"tags":[]},'
        '{"parent_topic":"第三条","summary":"超过上限不该出现","importance":3,'
        '"confidence":0.5,"tags":[]}'
        ']}'
    )
    client = FakeClient(payload)
    items = asyncio.run(world_derive_task.run(
        client, transcript="酒馆里的人说起渡鸦坡的旧矿。",
        known=["酒馆老板左手少一根小指。"], core="世界背景", scene="酒馆",
    ))
    assert len(items) == 1
    first = items[0]
    assert first.parent_topic == "旧矿"
    assert first.importance == 5 and first.confidence == 1.0
    assert first.tags == ["传闻", "旧矿", "x"]
    assert first.wid == "" and first.status == "pending_review"
    assert "【task:world_derive】" in client.prompts[0]

    assert asyncio.run(world_derive_task.run(FakeClient(payload), transcript="  ")) == []
    bad = asyncio.run(world_derive_task.run(FakeClient("not json"), transcript="有剧情"))
    assert bad == []


def test_derive_world_writes_pending_and_skips_duplicates(env, tmp_path: Path) -> None:
    repo: SqliteWorldDerivedRepo = env["derived"]
    world = WorldService(worlds_dir=tmp_path / "worlds", derived_repo=repo)
    svc = NarrativeService.__new__(NarrativeService)
    svc._derived = repo
    svc._world = world

    payload = (
        '{"derived":['
        '{"parent_topic":"旧矿","summary":"渡鸦坡的旧矿三年前就塌了。",'
        '"importance":4,"confidence":0.8,"tags":["传闻"]},'
        '{"parent_topic":"旧矿","summary":"渡鸦坡的旧矿三年前就塌了。",'
        '"importance":4,"confidence":0.8,"tags":["传闻"]}'
        ']}'
    )
    client = FakeClient(payload)
    seg = [NarrativeSegment(content="酒馆里的人说起渡鸦坡的旧矿三年前塌了。")]

    got = asyncio.run(svc._derive_world(
        client, "sess_a", "main", seg, world_id="w1", node_id="node_1",
        story_min=90, scene="霜灯镇 · 三灯酒馆大堂", user_input="我向老板打听旧矿",
    ))
    assert len(got) == 1
    assert got[0]["wid"].startswith("wdr_") and got[0]["status"] == "pending_review"
    rows = asyncio.run(repo.list_derived("w1", session_id="sess_a", branch_id="main"))
    assert len(rows) == 1
    row = rows[0]
    assert row.source_node_id == "node_1" and row.created_at_min == 90
    assert row.source == "auto-derived" and row.world_id == "w1"

    again = asyncio.run(svc._derive_world(
        client, "sess_a", "main", seg, world_id="w1", node_id="node_2",
        story_min=120,
    ))
    assert again == []
    assert len(asyncio.run(repo.list_derived(
        "w1", session_id="sess_a", branch_id="main"))) == 1
    assert asyncio.run(svc._derive_world(
        MockClient(), "sess_a", "main", seg, world_id="w1", node_id="node_3",
        story_min=150,
    )) == []


def _node(node_id: str, minute: int, parent: str | None) -> TimelineNode:
    return TimelineNode(
        node_id=node_id, session_id="sess_a", parent_id=parent, branch_id="main",
        branch_root="node_1", story_time=StoryTime.from_minutes(minute),
        action_type="交谈", duration_min=30,
    )


def _snapshot_service(parts: dict) -> SnapshotService:
    return SnapshotService(
        parts["snapshots"],
        session_repo=parts["sessions"],
        timeline_repo=parts["timeline"],
        memory_repo=parts["memory"],
        character_repo=parts["characters"],
        space_repo=parts["space"],
        event_repo=parts["events"],
        derived_repo=parts["derived"],
    )


def test_fork_copies_derived_prefix_and_remaps_snapshot(env) -> None:
    parts = env
    repo: SqliteWorldDerivedRepo = parts["derived"]
    service = _snapshot_service(parts)

    async def go():
        await parts["sessions"].create("sess_a", "酒馆的一夜", "world_tavern", "player")
        await parts["timeline"].insert_node(_node("node_1", 30, None))
        await parts["timeline"].insert_node(_node("node_2", 60, "node_1"))
        await parts["timeline"].insert_node(_node("node_3", 90, "node_2"))
        w1 = await repo.save(_derived(summary="渡鸦坡旧矿塌了。", created_at_min=30,
                                      source_node_id="node_1"))
        w2 = await repo.save(_derived(summary="镇上多了个收税的税吏。", created_at_min=60,
                                      source_node_id="node_2"))
        w3 = await repo.save(_derived(summary="这是未来才发生的事。", created_at_min=90,
                                      source_node_id="node_3"))
        await service.capture(
            session_id="sess_a", branch_id="main", node_id="node_2",
            story_time=StoryTime.from_minutes(60), derived_world_ids=[w1, w2],
        )

        result = await service.fork("node_2", title="分叉")
        assert result["derived_copied"] == 2
        new_sid = result["session_id"]
        new_rows = await repo.list_derived("w1", session_id=new_sid, branch_id="main")
        assert len(new_rows) == 2
        assert {r.summary for r in new_rows} == {
            "渡鸦坡旧矿塌了。", "镇上多了个收税的税吏。",
        }
        assert {r.wid for r in new_rows}.isdisjoint({w1, w2, w3})
        new_nodes = await parts["timeline"].list_nodes(new_sid, limit=20)
        node_ids = {n.node_id for n in new_nodes}
        assert all(r.source_node_id in node_ids for r in new_rows)

        snap = await service.get(result["node_id"])
        assert set(snap.derived_world_ids) == {r.wid for r in new_rows}

        original = await repo.list_derived("w1", session_id="sess_a", branch_id="main")
        assert len(original) == 3
        original_snap = await service.get("node_2")
        assert original_snap.derived_world_ids == [w1, w2]

    asyncio.run(go())


def test_replay_rewind_rejects_later_derived(env) -> None:
    parts = env
    repo: SqliteWorldDerivedRepo = parts["derived"]
    service = _snapshot_service(parts)

    async def go():
        await parts["sessions"].create("sess_a", "酒馆的一夜", "world_tavern", "player")
        await parts["timeline"].insert_node(_node("node_1", 30, None))
        await parts["timeline"].insert_node(_node("node_2", 90, "node_1"))
        early = await repo.save(_derived(summary="早期设定。", created_at_min=30,
                                         source_node_id="node_1"))
        late = await repo.save(_derived(summary="后来才有的设定。", created_at_min=90,
                                        source_node_id="node_2"))
        await service.rewind("node_1", mode="replay")
        assert (await repo.get(early)).status == "pending_review"
        assert (await repo.get(late)).status == "rejected"

    asyncio.run(go())


def test_repo_filters_source_session_and_delete(env) -> None:
    repo: SqliteWorldDerivedRepo = env["derived"]

    async def go():
        auto = await repo.save(_derived(summary="自动设定。", source="auto-derived",
                                        session_id="sess_a"))
        manual = await repo.save(_derived(summary="手写设定。", source="manual",
                                          session_id="sess_b"))
        assert [r.wid for r in await repo.list_derived("w1", source="manual")] == [manual]
        assert [r.wid for r in await repo.list_derived("w1", source="auto-derived")] == [auto]
        assert [r.wid for r in await repo.list_derived(
            "w1", session_id="sess_b", source="manual")] == [manual]
        assert await repo.delete(manual) == 1
        assert await repo.get(manual) is None
        assert await repo.delete(manual) == 0

    asyncio.run(go())


def test_world_service_derived_filters_delete_and_writeback(env, tmp_path: Path) -> None:
    repo: SqliteWorldDerivedRepo = env["derived"]
    worlds_dir = tmp_path / "worlds"
    world = WorldService(worlds_dir=worlds_dir, derived_repo=repo)

    async def go():
        world.create_world("w1", "测试世界", "酒馆", "奇幻")
        auto_a = await repo.save(_derived(
            summary="渡鸦坡旧矿三年前塌了，矿道常年积雪。", status="promoted",
            parent_topic="旧矿", session_id="sess_a", source="auto-derived",
        ))
        manual = await repo.save(_derived(
            summary="镇上新来了个收信仰税的神父。", parent_topic="教会",
            session_id="sess_b", source="manual",
        ))
        assert [r.wid for r in await world.list_derived("w1", source="manual")] == [manual]
        assert [r.wid for r in await world.list_derived("w1", session_id="sess_a")] == [auto_a]

        row = await world.write_derived_to_md("w1", auto_a)
        assert row["file"] == "99-衍生设定.md" and row["title"] == "旧矿"
        text = (worlds_dir / "w1" / "99-衍生设定.md").read_text(encoding="utf-8")
        assert "## 旧矿" in text and "矿道常年积雪" in text
        assert await repo.get(auto_a) is None
        entries = world.list_entries("w1")
        assert any(e.title == "旧矿" for e in entries)
        hits = await world.search("w1", "旧矿", limit=5)
        assert any(h["title"] == "旧矿" for h in hits)

        dup = await repo.save(_derived(
            summary="另一条旧矿传闻。", parent_topic="旧矿", session_id="sess_a",
        ))
        row2 = await world.write_derived_to_md("w1", dup)
        assert row2["title"] == "旧矿（2）"
        text2 = (worlds_dir / "w1" / "99-衍生设定.md").read_text(encoding="utf-8")
        assert "## 旧矿（2）" in text2 and "另一条旧矿传闻。" in text2

        deleted = await world.delete_derived("w1", manual)
        assert deleted["deleted"] is True and await repo.get(manual) is None
        with pytest.raises(NotFoundError):
            await world.delete_derived("w1", manual)
        with pytest.raises(NotFoundError):
            await world.write_derived_to_md("w1", manual)

    asyncio.run(go())


def test_derived_routes_filter_writeback_and_delete(env, tmp_path: Path) -> None:
    from src.api.routes import world as world_routes

    repo: SqliteWorldDerivedRepo = env["derived"]
    world = WorldService(worlds_dir=tmp_path / "worlds", derived_repo=repo)

    class FakeContainer:
        def __init__(self, w) -> None:
            self.world = w

    async def go():
        world.create_world("w1", "测试世界", "酒馆", "奇幻")
        auto_a = await repo.save(_derived(world_id="w1", session_id="sess_a",
                                          summary="自动条目。"))
        manual = await repo.save(_derived(
            world_id="w1", session_id="sess_b", summary="手写条目。",
            parent_topic="教会", source="manual",
        ))
        c = FakeContainer(world)

        res = await world_routes.list_derived("w1", source="manual", c=c)
        assert res["count"] == 1 and res["items"][0]["wid"] == manual
        res = await world_routes.list_derived("w1", session_id="sess_a", c=c)
        assert [i["wid"] for i in res["items"]] == [auto_a]
        with pytest.raises(AppError):
            await world_routes.list_derived("w1", source="nope", c=c)

        wb = await world_routes.writeback_derived("w1", auto_a, c=c)
        assert wb["ok"] and wb["file"] == "99-衍生设定.md"
        assert await repo.get(auto_a) is None
        dl = await world_routes.delete_derived("w1", manual, c=c)
        assert dl["ok"] and dl["deleted"] is True
        assert await repo.get(manual) is None

    asyncio.run(go())
