"""流式输出：部分 JSON 扫描、流式回调、失败回落与 produce_turn 的 draft 事件。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from src.core.schemas.character import CharacterState
from src.core.schemas.common import StoryTime
from src.core.schemas.llm_common import ChatMessage
from src.llm.streaming import complete_json
from src.llm.tasks import narrative_task
from src.services.attention_service.service import AttentionService
from src.services.character_service.service import CharacterService
from src.services.memory_service.service import MemoryService
from src.services.narrative_service.service import NarrativeService
from src.services.timeline_service.service import TimelineService
from src.services.world_service.service import WorldService
from src.utils.json_partial import scan_segments


# ---------------------------------------------------------------- 部分 JSON 扫描


def test_scan_segments_reads_partial_content() -> None:
    buf = '{"segments":[{"type":"narrative","content":"雨还在下'
    items = scan_segments(buf)
    assert items == [{"type": "narrative", "content": "雨还在下"}]


def test_scan_segments_multiple_and_escapes() -> None:
    buf = (
        '{"segments":['
        '{"type":"narrative","content":"他说：\\"走\\"\\n然后","duration":3},'
        '{"type":"speech","char_id":"a","name":"莉娜","action":"低声","text":"别出声'
    )
    items = scan_segments(buf)
    assert len(items) == 2
    assert items[0]["content"] == '他说："走"\n然后'
    assert items[0]["duration"] == 3
    assert items[1]["text"] == "别出声"
    assert items[1]["char_id"] == "a"


def test_scan_segments_full_and_empty() -> None:
    full = json.dumps({"segments": [
        {"type": "narrative", "content": "灯灭了。"},
        {"type": "speech", "char_id": "a", "text": "谁？"},
    ]}, ensure_ascii=False)
    assert [i.get("content") or i.get("text") for i in scan_segments(full)] == ["灯灭了。", "谁？"]
    assert scan_segments("") == []
    assert scan_segments('{"segments":[]}') == []
    assert scan_segments('{"other":1}') == []


# ---------------------------------------------------------------- complete_json


class StreamClient:
    def __init__(self, payload: str, chunk: int = 5) -> None:
        self.payload = payload
        self.chunk = chunk
        self.chat_calls = 0
        self.stream_calls = 0

    async def chat_completion(self, messages, **kwargs):
        self.chat_calls += 1
        return SimpleNamespace(content=self.payload)

    async def stream_completion(self, messages, temperature=0.7, max_tokens=1024,
                                response_format="text"):
        self.stream_calls += 1
        for i in range(0, len(self.payload), self.chunk):
            yield self.payload[i:i + self.chunk]


class BrokenStreamClient(StreamClient):
    async def stream_completion(self, messages, temperature=0.7, max_tokens=1024,
                                response_format="text"):
        self.stream_calls += 1
        raise RuntimeError("stream down")
        yield ""  # pragma: no cover


def test_complete_json_with_partial_streams() -> None:
    payload = json.dumps({"segments": [
        {"type": "narrative", "content": "雨小了。", "duration": 3},
    ]}, ensure_ascii=False)
    seen: list[list[dict]] = []

    async def on_partial(items: list[dict]) -> None:
        seen.append(items)

    client = StreamClient(payload, chunk=4)
    text = asyncio.run(complete_json(
        client, [ChatMessage(role="user", content="x")],
        temperature=0.5, max_tokens=100, on_partial=on_partial,
    ))
    assert text == payload
    assert client.stream_calls == 1 and client.chat_calls == 0
    assert seen, "应该至少收到一次部分内容的更新"
    # 多次回调，且第一次回调时 content 还没写完（真的边收边显示）
    assert len(seen) >= 2
    assert seen[0][0].get("content", "") != "雨小了。"
    assert seen[-1][0]["content"] == "雨小了。"


def test_complete_json_without_partial_uses_blocking_call() -> None:
    payload = '{"segments":[{"type":"narrative","content":"好。"}]}'
    client = StreamClient(payload)
    text = asyncio.run(complete_json(
        client, [ChatMessage(role="user", content="x")],
        temperature=0.5, max_tokens=100,
    ))
    assert text == payload
    assert client.chat_calls == 1 and client.stream_calls == 0


def test_complete_json_falls_back_on_stream_error() -> None:
    payload = '{"segments":[{"type":"narrative","content":"回落成功。"}]}'
    client = BrokenStreamClient(payload)
    seen: list = []

    async def on_partial(items):
        seen.append(items)

    text = asyncio.run(complete_json(
        client, [ChatMessage(role="user", content="x")],
        temperature=0.5, max_tokens=100, on_partial=on_partial,
    ))
    assert text == payload
    assert client.chat_calls == 1 and client.stream_calls == 1
    assert seen == []


def test_narrative_task_streams_partial() -> None:
    payload = json.dumps({"segments": [
        {"type": "narrative", "content": "窗外的雨停了。", "duration": 3},
    ]}, ensure_ascii=False)
    seen: list = []

    async def on_partial(items):
        seen.append(items)

    client = StreamClient(payload, chunk=3)
    segs = asyncio.run(narrative_task.run(
        client, ctx_text="", core="低魔", scene="酒馆",
        story_time=StoryTime.from_minutes(0), user_input="我坐下",
        on_partial=on_partial,
    ))
    assert [s.content for s in segs] == ["窗外的雨停了。"]
    assert seen and seen[-1][0]["content"] == "窗外的雨停了。"


# ---------------------------------------------------------------- produce_turn 发 draft 事件


class FakeSessions:
    def __init__(self) -> None:
        self.session = {
            "session_id": "sess_stream", "title": "流式测试", "world_id": "demo",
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


def test_produce_turn_emits_draft_events(tmp_path) -> None:
    state = CharacterState(
        char_id="npc_a", session_id="sess_stream", name="老巴尔特",
        tier="supporting", memory_level="L2",
        notes=json.dumps({"talkativeness": 2, "roles": ["innkeeper"],
                          "interest_tags": ["酒", "打听"]}, ensure_ascii=False),
    )
    sessions = FakeSessions()
    timeline_repo = FakeTimelineRepo()
    mem_repo = FakeMemoryRepo()
    characters = CharacterService(FakeCharacterRepo([state]))
    service = NarrativeService(
        sessions=sessions,
        timeline=TimelineService(sessions, timeline_repo),
        memory=MemoryService(mem_repo, FakeEventRepo()),
        memory_repo=mem_repo,
        characters=characters,
        world=WorldService(worlds_dir=tmp_path / "worlds"),
        attention=AttentionService(characters),
    )

    events: list[dict] = []

    async def on_event(event: dict) -> None:
        events.append(event)

    result = asyncio.run(service.produce_turn(
        "sess_stream", "我向老板打听镇上的怪事", scene="酒馆", profile=None,
        on_event=on_event,
    ))

    drafts = [e for e in events if e["type"] == "draft"]
    assert drafts, "应收到 draft 事件"
    kinds = {e["kind"] for e in drafts}
    assert "narrative" in kinds
    assert all(e["round"] == 1 for e in drafts)
    assert all(isinstance(e["items"], list) for e in drafts)
    assert result["segments"]
