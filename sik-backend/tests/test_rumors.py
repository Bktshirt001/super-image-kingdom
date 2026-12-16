"""不在场事件「传闻回灌」（B6）：list_rumors 过滤/排序、take_rumors 只回灌一次、turn 上下文注入。"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from src.core import db
from src.core.schemas.llm_common import ChatResult, Usage
from src.core.schemas.memory import EventMemory
from src.persistence.sqlite_character_repo import SqliteCharacterRepo
from src.persistence.sqlite_event_repo import SqliteEventRepo
from src.persistence.sqlite_memory_repo import SqliteMemoryRepo
from src.persistence.sqlite_timeline_repo import SqliteTimelineRepo
from src.services.attention_service.service import AttentionService
from src.services.character_service.service import CharacterService
from src.services.memory_service.service import MemoryService
from src.services.narrative_service.service import NarrativeService
from src.services.timeline_service.service import TimelineService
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
    repo = SqliteEventRepo()
    memory = MemoryService(SqliteMemoryRepo(), repo)
    try:
        yield repo, memory
    finally:
        asyncio.run(db.dispose())


def _event(event_id: str, *, summary: str, time_mark: int = 0, tags: list[str] | None = None,
           status: str = "active", trigger_count: int = 0) -> EventMemory:
    return EventMemory(
        event_id=event_id, session_id="sess_r", branch_id="main",
        time_mark=time_mark, summary=summary, importance=3,
        tags=tags if tags is not None else [], status=status,
        trigger_count=trigger_count,
    )


def _seed(repo: SqliteEventRepo) -> None:
    async def seed() -> None:
        await repo.upsert(_event("old", summary="后厨里莉娜收走了空杯。", time_mark=60,
                                 tags=["tick", "back_room"]))
        await repo.upsert(_event("new", summary="后门被推开，雪灌了进来。", time_mark=180,
                                 tags=["tick"]))
        await repo.upsert(_event("seen", summary="早就听说了。", time_mark=30,
                                 tags=["tick"], trigger_count=1))
        await repo.upsert(_event("chat", summary="当面对话里说过的。", time_mark=90, tags=[]))
        await repo.upsert(_event("cold", summary="已经冷掉的旧事。", time_mark=10, tags=["tick"],
                                 status="cold"))
    asyncio.run(seed())


def test_list_rumors_only_unheard_offscreen_in_time_order(env) -> None:
    repo, _ = env
    _seed(repo)
    got = asyncio.run(repo.list_rumors("sess_r", limit=10))
    assert [e.event_id for e in got] == ["old", "new"]
    assert [e.summary for e in got] == ["后厨里莉娜收走了空杯。", "后门被推开，雪灌了进来。"]


def test_take_rumors_marks_once_but_events_text_still_recalls(env) -> None:
    repo, memory = env
    _seed(repo)
    first = asyncio.run(memory.take_rumors("sess_r", now_min=300))
    assert [e.event_id for e in first] == ["old", "new"]
    assert asyncio.run(memory.take_rumors("sess_r", now_min=330)) == []
    # 事件本身没被删，正文召回仍能命中
    text = asyncio.run(memory.events_text("sess_r", keyword="后厨"))
    assert "后厨里莉娜收走了空杯。" in text
    # touch 生效：trigger_count +1、last_triggered_min 更新
    recent = asyncio.run(repo.recent("sess_r", limit=10))
    touched = next(e for e in recent if e.event_id == "old")
    assert touched.trigger_count == 1
    assert touched.last_triggered_min == 300


def test_take_rumors_respects_limit_and_order(env) -> None:
    repo, memory = env

    async def seed() -> None:
        await repo.upsert(_event("e1", summary="第一件。", time_mark=10, tags=["tick"]))
        await repo.upsert(_event("e2", summary="第二件。", time_mark=20, tags=["tick"]))
        await repo.upsert(_event("e3", summary="第三件。", time_mark=30, tags=["tick"]))

    asyncio.run(seed())
    first = asyncio.run(memory.take_rumors("sess_r", limit=1))
    assert [e.event_id for e in first] == ["e1"]
    second = asyncio.run(memory.take_rumors("sess_r", limit=2))
    assert [e.event_id for e in second] == ["e2", "e3"]


class FakeSessions:
    def __init__(self) -> None:
        self.session = {
            "session_id": "sess_r", "title": "传闻测试", "world_id": "demo",
            "protagonist_id": "hero", "story_min": 0, "branch_id": "main",
            "state": "idle", "created_at": "", "updated_at": "",
        }

    async def get(self, session_id: str):
        return dict(self.session) if session_id == "sess_r" else None

    async def update(self, session_id: str, **fields):
        self.session.update(fields)
        return dict(self.session)


class FakeTimelineRepo:
    def __init__(self) -> None:
        self.nodes: list = []

    async def get_head(self, session_id: str):
        return self.nodes[-1] if self.nodes else None

    async def insert_node(self, node) -> None:
        self.nodes.append(node)

    async def list_nodes(self, session_id: str, branch_id=None, limit: int = 500):
        return list(self.nodes)


class RecordingLLM:
    provider = "mock"  # material: 跳过成长/实体扫描，但聊天调用由这个假 client 接管并可记录
    model = "fake"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def chat_completion(self, messages, **kwargs):
        self.prompts.append("\n".join(m.content for m in messages))
        return ChatResult(
            content='{"segments":[]}', raw_json={},
            usage=Usage(prompt_tokens=1, completion_tokens=1),
            provider="mock", model="fake",
        )


def test_produce_turn_injects_rumors_into_context(env, tmp_path, monkeypatch) -> None:
    repo, memory = env
    _seed(repo)
    llm = RecordingLLM()
    import src.services.narrative_service.service as narrative_module

    monkeypatch.setattr(
        narrative_module.LLMFactory, "get",
        staticmethod(lambda profile=None: llm),
    )

    sessions = FakeSessions()
    timeline_repo = FakeTimelineRepo()
    service = NarrativeService(
        sessions=sessions,
        timeline=TimelineService(sessions, timeline_repo),
        memory=memory,
        memory_repo=SqliteMemoryRepo(),
        characters=CharacterService(SqliteCharacterRepo()),
        world=WorldService(worlds_dir=tmp_path / "worlds"),
        attention=AttentionService(CharacterService(SqliteCharacterRepo())),
    )
    result = asyncio.run(service.produce_turn(
        "sess_r", "我问老板，昨天后厨是不是出了事。", scene="酒馆", profile=None,
    ))
    assert result["rumors"] == ["后厨里莉娜收走了空杯。", "后门被推开，雪灌了进来。"]
    joined = "\n".join(llm.prompts)
    assert "你后来听人说起" in joined
    assert "后厨里莉娜收走了空杯。" in joined
    # 传闻只回灌一次：同一会话再跑一轮，prompt 里不再带这段
    llm.prompts.clear()
    again = asyncio.run(service.produce_turn(
        "sess_r", "我低头喝了口酒。", scene="酒馆", profile=None,
    ))
    assert again["rumors"] == []
    joined2 = "\n".join(llm.prompts)
    # 传闻块只出现一次（事件本身仍在事件记忆里，仍可被 events_text 当作往事召回）
    assert "你当时不在场" not in joined2
