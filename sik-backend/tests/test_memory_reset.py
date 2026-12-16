"""记忆服务行为单测：长跃迁硬重置的「宁可不清空」约束（backend-doc/02）。"""

from __future__ import annotations

import asyncio

import pytest

from src.core.schemas.memory import EventMemory
from src.core.schemas.segment import NarrativeSegment, StoredSegment
from src.services.memory_service.service import MemoryService


# ---------------------------------------------------------------- 假实现
class FakeMemoryRepo:
    def __init__(self) -> None:
        self.hot: list[StoredSegment] = []
        self.archived: list[StoredSegment] = []

    async def count(self, session_id: str, branch_id: str = "main") -> int:
        return len(self.hot)

    async def recent_segments(self, session_id: str, branch_id: str = "main",
                              limit: int = 12) -> list[StoredSegment]:
        return self.hot[-limit:]

    async def append_hot(self, segments: list[StoredSegment]) -> int:
        self.hot.extend(segments)
        return len(segments)

    async def archive_hot(self, session_id: str, branch_id: str = "main") -> int:
        self.archived.extend(self.hot)
        return len(self.hot)

    async def clear_hot(self, session_id: str, branch_id: str = "main") -> int:
        n = len(self.hot)
        self.hot.clear()
        return n


class FakeEventRepo:
    def __init__(self) -> None:
        self.events: list[EventMemory] = []
        self.statuses: dict[str, str] = {}

    async def upsert(self, event: EventMemory) -> str:
        self.events.append(event)
        return f"evt_{len(self.events)}"

    async def recent(self, session_id: str, branch_id: str = "main",
                     limit: int = 30) -> list[EventMemory]:
        return self.events[-limit:]

    async def search(self, session_id: str, keyword: str, branch_id: str = "main",
                     limit: int = 10) -> list[EventMemory]:
        return [e for e in self.events if keyword and keyword in e.summary][:limit]

    async def set_status(self, event_ids: list[str], status: str) -> int:
        for eid in event_ids:
            self.statuses[eid] = status
        return len(event_ids)

    async def touch(self, event_ids: list[str], now_min: int) -> int:
        return len(event_ids)


class FakeClient:
    provider = "openai_compat"
    model = "fake"

    def __init__(self, payload: str = '{"summary": "两人在酒馆交换了情报", "importance": 4, '
                                       '"tags": ["酒馆", "情报"]}') -> None:
        self.payload = payload

    async def chat_completion(self, messages, **kwargs):  # noqa: ANN001, ANN003
        class _R:
            content = self.payload
        return _R()


class BrokenClient(FakeClient):
    async def chat_completion(self, messages, **kwargs):  # noqa: ANN001, ANN003
        raise RuntimeError("upstream 502")


def _seg(seq: int, text: str = "旁白") -> StoredSegment:
    return StoredSegment(
        seg_id=f"seg_{seq}", session_id="s", branch_id="main", node_id="node_1",
        seq=seq, story_min=seq * 30, segment=NarrativeSegment(content=text),
    )


def _service(repo: FakeMemoryRepo, events: FakeEventRepo) -> MemoryService:
    return MemoryService(repo, events)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 长跃迁
def test_short_gap_does_not_touch_hot_window() -> None:
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    repo.hot = [_seg(1)]
    svc = _service(repo, events)
    out = asyncio.run(svc.maybe_reset_on_long_jump(
        "s", "main", duration_min=30, story_min=30, client=FakeClient()))
    assert out == {"reset": False, "reason": "short_gap", "event_id": ""}
    assert len(repo.hot) == 1


def test_mock_provider_keeps_hot_window() -> None:
    """演示模型不会摘要：按「摘要失败宁可不重置」处理。"""
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    repo.hot = [_seg(1)]
    client = FakeClient()
    client.provider = "mock"
    out = asyncio.run(_service(repo, events).maybe_reset_on_long_jump(
        "s", "main", duration_min=480, story_min=480, client=client))
    assert out["reset"] is False
    assert out["reason"] == "summarize_unavailable"
    assert len(repo.hot) == 1
    assert events.events == []


def test_summarize_failure_keeps_hot_window() -> None:
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    repo.hot = [_seg(1)]
    out = asyncio.run(_service(repo, events).maybe_reset_on_long_jump(
        "s", "main", duration_min=480, story_min=480, client=BrokenClient()))
    assert out["reset"] is False
    assert out["reason"] == "summarize_failed"
    assert len(repo.hot) == 1


def test_empty_summary_keeps_hot_window() -> None:
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    repo.hot = [_seg(1)]
    out = asyncio.run(_service(repo, events).maybe_reset_on_long_jump(
        "s", "main", duration_min=480, story_min=480,
        client=FakeClient(payload='{"summary": ""}')))
    assert out["reset"] is False
    assert len(repo.hot) == 1


def test_long_jump_archives_then_clears() -> None:
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    repo.hot = [_seg(1, "你住了一晚"), _seg(2, "天亮时雨停了")]
    svc = _service(repo, events)
    out = asyncio.run(svc.maybe_reset_on_long_jump(
        "s", "main", duration_min=480, story_min=480, client=FakeClient(),
        participants=["酒馆老板"]))
    assert out["reset"] is True
    assert out["reason"] == "long_jump"
    assert repo.hot == []
    assert len(repo.archived) == 2          # 原文先归档，前端还能翻到
    assert len(events.events) == 1
    saved = events.events[0]
    assert saved.summary.startswith("两人在酒馆")
    assert saved.importance == 4
    assert saved.participants == ["酒馆老板"]
    assert saved.time_mark == 480


def test_empty_hot_window_skips_reset() -> None:
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    out = asyncio.run(_service(repo, events).maybe_reset_on_long_jump(
        "s", "main", duration_min=480, story_min=480, client=FakeClient()))
    assert out["reason"] == "empty_hot"


# ---------------------------------------------------------------- 事件老化
def test_age_events_downgrades_and_colds() -> None:
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    events.events = [
        EventMemory(event_id="fresh", session_id="s", time_mark=1000, summary="新"),
        EventMemory(event_id="mid", session_id="s", time_mark=-20000, summary="中"),
        EventMemory(event_id="old", session_id="s", time_mark=-40000, summary="老"),
    ]
    out = asyncio.run(_service(repo, events).age_events("s", "main", now_min=1000))
    assert "fresh" in out.kept
    assert events.statuses.get("mid") == "archived"
    assert events.statuses.get("old") == "cold"
    assert set(out.downgraded) == {"mid"}
    assert set(out.dropped) == {"old"}


def test_age_events_without_repo_is_noop() -> None:
    svc = MemoryService(FakeMemoryRepo())  # type: ignore[arg-type]
    out = asyncio.run(svc.age_events("s", "main", now_min=1000))
    assert out.kept == [] and out.dropped == []


# ---------------------------------------------------------------- 事件召回
def test_events_text_prefers_keyword_hits() -> None:
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    events.events = [
        EventMemory(event_id="a", session_id="s", time_mark=10, summary="老板提到矿洞塌方"),
        EventMemory(event_id="b", session_id="s", time_mark=20, summary="你买了一块面包"),
    ]
    text = asyncio.run(_service(repo, events).events_text("s", "main", keyword="矿洞"))
    assert "矿洞" in text
    assert text.startswith("- ")


def test_events_text_empty_when_no_history() -> None:
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    assert asyncio.run(_service(repo, events).events_text("s", "main")) == ""


def test_events_text_respects_inject_max() -> None:
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    events.events = [EventMemory(event_id=f"e{i}", session_id="s", time_mark=i,
                                summary=f"往事{i}") for i in range(10)]
    text = asyncio.run(_service(repo, events).events_text("s", "main"))
    assert len([ln for ln in text.splitlines() if ln.startswith("- ")]) <= 6


@pytest.mark.parametrize("payload", ['{"summary": "   "}', 'not json at all'])
def test_bad_summary_payload_keeps_hot(payload: str) -> None:
    repo, events = FakeMemoryRepo(), FakeEventRepo()
    repo.hot = [_seg(1)]
    out = asyncio.run(_service(repo, events).maybe_reset_on_long_jump(
        "s", "main", duration_min=480, story_min=480, client=FakeClient(payload=payload)))
    assert out["reset"] is False
    assert len(repo.hot) == 1
