"""记忆 / 传闻接口：事件列表的 offscreen 标记与关键词检索。"""

from __future__ import annotations

import asyncio

from src.api.routes.session import list_events
from src.core.schemas.memory import EventMemory


class FakeSessionRepo:
    async def get(self, session_id: str):
        return {"session_id": session_id, "branch_id": "main"}


class FakeEventRepo:
    def __init__(self, events: list[EventMemory]) -> None:
        self.events = events
        self.search_calls: list[str] = []

    async def recent(self, session_id: str, branch_id: str = "main", limit: int = 30):
        return self.events[:limit]

    async def search(self, session_id: str, keyword: str, branch_id: str = "main",
                     limit: int = 10):
        self.search_calls.append(keyword)
        return [e for e in self.events if keyword in e.summary][:limit]


class FakeContainer:
    def __init__(self, events: list[EventMemory]) -> None:
        self.session_repo = FakeSessionRepo()
        self.event_repo = FakeEventRepo(events)


def _events() -> list[EventMemory]:
    return [
        EventMemory(
            event_id="evt_1", session_id="sess_e", time_mark=120,
            summary="后厨里莉娜收走空杯，动作有点慌。", importance=3,
            tags=["tick", "back_room"], participants=["maid_lina"],
        ),
        EventMemory(
            event_id="evt_2", session_id="sess_e", time_mark=30,
            summary="老巴尔特拒绝谈论夜蔷薇。", importance=2, tags=[],
        ),
    ]


def test_events_lists_offscreen_flag_and_time_label() -> None:
    c = FakeContainer(_events())
    res = asyncio.run(list_events("sess_e", "", 100, c=c))
    assert res["ok"] is True and res["count"] == 2
    first = res["items"][0]
    assert first["event_id"] == "evt_1"
    assert first["offscreen"] is True
    assert first["story_label"] == "第1天 02:00"
    assert first["tags"] == ["tick", "back_room"]
    assert res["items"][1]["offscreen"] is False


def test_events_keyword_uses_search() -> None:
    c = FakeContainer(_events())
    res = asyncio.run(list_events("sess_e", " 夜蔷薇 ", 100, c=c))
    assert c.event_repo.search_calls == ["夜蔷薇"]
    assert [x["event_id"] for x in res["items"]] == ["evt_2"]
    assert res["count"] == 1
