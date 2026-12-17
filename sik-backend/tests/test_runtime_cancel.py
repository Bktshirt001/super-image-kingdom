"""运行时控制：取消注册表、可取消等待与生成中的停止。"""

from __future__ import annotations

import asyncio
import json
import pytest

from src.core.exceptions import AppError, E_TURN_CANCELLED
from src.core.schemas.character import CharacterState
from src.services.attention_service.service import AttentionService
from src.services.character_service.service import CharacterService
from src.services.memory_service.service import MemoryService
from src.services.narrative_service import cancel
from src.services.narrative_service import service as narrative_module
from src.services.narrative_service.service import (
    NarrativeService,
    _await_cancellable,
    _raise_if_cancelled,
)
from src.services.timeline_service.service import TimelineService
from src.services.world_service.service import WorldService


# ---------------------------------------------------------------- fakes


class FakeSessions:
    def __init__(self) -> None:
        self.session = {
            "session_id": "sess_stream", "title": "取消测试", "world_id": "demo",
            "protagonist_id": "hero", "story_min": 0, "branch_id": "main",
            "state": "idle", "created_at": "", "updated_at": "",
        }

    async def get(self, session_id: str):
        return dict(self.session) if session_id == self.session["session_id"] else None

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


class FakeMemoryRepo:
    def __init__(self) -> None:
        self.hot: list = []

    async def next_seq(self, session_id: str, branch_id: str = "main") -> int:
        return max((s.seq for s in self.hot), default=0) + 1

    async def append_hot(self, segments) -> int:
        self.hot.extend(segments)
        return len(segments)

    async def recent_segments(self, session_id: str, branch_id: str = "main", limit: int = 12):
        return sorted(self.hot, key=lambda s: s.seq)[-limit:]

    async def count(self, session_id: str, branch_id: str = "main") -> int:
        return len(self.hot)


class FakeEventRepo:
    async def recent(self, session_id: str, branch_id: str = "main", limit: int = 100):
        return []

    async def search(self, session_id: str, keyword: str, branch_id: str = "main", limit: int = 100):
        return []

    async def set_status(self, ids, status: str) -> None:
        return None

    async def touch(self, ids, now_min: int) -> None:
        return None


class FakeCharacterRepo:
    def __init__(self, states: list[CharacterState]) -> None:
        self.states = {s.char_id: s for s in states}

    async def list_active(self, session_id: str, branch_id: str = "main", limit: int = 50):
        return list(self.states.values())[:limit]

    async def get(self, session_id: str, branch_id: str, char_id: str):
        return self.states.get(char_id)

    async def touch_speech(self, session_id: str, branch_id: str, char_id: str, now_min: int) -> None:
        return None


class SlowClient:
    """一被调用就卡住，直到被取消。"""

    provider = "openai_compat"

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.calls = 0

    async def chat_completion(self, messages, **kwargs):
        self.calls += 1
        self.started.set()
        await asyncio.sleep(30)
        return None


def _service(tmp_path, states: list[CharacterState] | None = None):
    sessions = FakeSessions()
    timeline_repo = FakeTimelineRepo()
    mem_repo = FakeMemoryRepo()
    characters = CharacterService(FakeCharacterRepo(states or []))
    service = NarrativeService(
        sessions=sessions,
        timeline=TimelineService(sessions, timeline_repo),
        memory=MemoryService(mem_repo, FakeEventRepo()),
        memory_repo=mem_repo,
        characters=characters,
        world=WorldService(worlds_dir=tmp_path / "worlds"),
        attention=AttentionService(characters),
    )
    return service, sessions, timeline_repo


# ---------------------------------------------------------------- tests


def test_cancel_registry_begin_end_and_cancel() -> None:
    event = cancel.begin("sess_cancel_reg")
    assert event is not None and not event.is_set()
    assert cancel.cancel("sess_cancel_reg") is True
    assert event.is_set()
    assert cancel.cancel("sess_cancel_reg") is False  # 已置位不再重复返回 True
    cancel.end("sess_cancel_reg", event)
    assert cancel.cancel("sess_cancel_reg") is False  # 已登记结束

    newer = cancel.begin("sess_cancel_reg")
    cancel.end("sess_cancel_reg", event)  # 旧的 end 不应清掉新的登记
    assert cancel.cancel("sess_cancel_reg") is True
    assert newer.is_set()
    cancel.end("sess_cancel_reg", newer)


def test_await_cancellable_result_cancel_and_raise_if_cancelled() -> None:
    async def scenario() -> None:
        event = asyncio.Event()

        async def quick() -> str:
            await asyncio.sleep(0)
            return "done"

        assert await _await_cancellable(quick(), event) == "done"
        assert await _await_cancellable(quick(), None) == "done"

        _raise_if_cancelled(None)
        _raise_if_cancelled(event)
        event.set()
        with pytest.raises(AppError) as info:
            _raise_if_cancelled(event)
        assert info.value.code == E_TURN_CANCELLED

        async def slow() -> str:
            await asyncio.sleep(30)
            return "never"

        task = asyncio.ensure_future(_await_cancellable(slow(), event))
        await asyncio.sleep(0)
        with pytest.raises(AppError) as info2:
            await asyncio.wait_for(task, timeout=5)
        assert info2.value.code == E_TURN_CANCELLED
        assert info2.value.status == 409

    asyncio.run(scenario())


def test_produce_turn_cancelled_while_estimating_duration(tmp_path, monkeypatch) -> None:
    service, sessions, _ = _service(tmp_path)
    client = SlowClient()
    monkeypatch.setattr(narrative_module.LLMFactory, "get", lambda profile: client)
    event = asyncio.Event()

    async def scenario() -> None:
        task = asyncio.create_task(service.produce_turn(
            "sess_stream", "我向老板打听镇上的怪事", scene="酒馆", cancel_event=event,
        ))
        await asyncio.wait_for(client.started.wait(), timeout=5)
        event.set()
        with pytest.raises(AppError) as info:
            await asyncio.wait_for(task, timeout=5)
        assert info.value.code == E_TURN_CANCELLED
        assert info.value.status == 409

    asyncio.run(scenario())
    assert sessions.session["story_min"] == 0
    assert client.calls >= 1


def test_produce_tick_cancelled_while_generating(tmp_path, monkeypatch) -> None:
    state = CharacterState(
        char_id="npc_a", session_id="sess_stream", name="老巴尔特",
        tier="supporting", memory_level="L2",
        notes=json.dumps({"talkativeness": 2, "roles": ["innkeeper"],
                          "interest_tags": ["酒", "打听"]}, ensure_ascii=False),
    )
    service, sessions, timeline_repo = _service(tmp_path, [state])
    client = SlowClient()
    monkeypatch.setattr(narrative_module.LLMFactory, "get", lambda profile: client)
    event = asyncio.Event()

    async def scenario() -> None:
        task = asyncio.create_task(service.produce_tick(
            "sess_stream", minutes=30, scene="酒馆", cancel_event=event,
        ))
        await asyncio.wait_for(client.started.wait(), timeout=5)
        event.set()
        with pytest.raises(AppError) as info:
            await asyncio.wait_for(task, timeout=5)
        assert info.value.code == E_TURN_CANCELLED

    asyncio.run(scenario())
    assert sessions.session["state"] == "idle"
    assert len(timeline_repo.nodes) == 1  # 取消前已落盘的时间轴节点保留
