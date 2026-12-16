"""推荐回答项：任务解析 + mock 分支 + 路由。"""

from __future__ import annotations

import asyncio
import json

from src.api.routes.game import SuggestIn, suggest_replies
from src.core.schemas.common import StoryTime
from src.core.schemas.llm_common import ChatMessage, ChatResult, Usage
from src.llm.providers.mock_adapter import MockAdapter
from src.llm.tasks import suggest_task


class FakeClient:
    provider = "openai_compat"

    def __init__(self, payload: str) -> None:
        self.payload = payload

    async def chat_completion(
        self, messages, temperature=0.7, max_tokens=1024,
        response_format="text", timeout_s=60.0,
    ) -> ChatResult:
        return ChatResult(
            content=self.payload, raw_json={},
            usage=Usage(prompt_tokens=1, completion_tokens=1),
            provider="openai_compat", model="fake",
        )


def test_suggest_task_parses_filters_and_caps():
    payload = json.dumps({
        "suggestions": [
            " 我向老板打听消息。 ", "", "我向老板打听消息。",
            "我扫了一眼大堂。", "我坐下喝酒。", "第四条",
        ]
    }, ensure_ascii=False)
    items = asyncio.run(suggest_task.run(
        FakeClient(payload), core="核心", scene="酒馆",
        story_time=StoryTime.from_minutes(90), ctx_text="（无）",
    ))
    assert items == ["我向老板打听消息。", "我扫了一眼大堂。", "我坐下喝酒。"]


def test_suggest_task_bad_json_returns_empty():
    items = asyncio.run(suggest_task.run(
        FakeClient("not json"), core="核心", scene="酒馆",
        story_time=StoryTime.from_minutes(0), ctx_text="",
    ))
    assert items == []


def test_mock_adapter_suggest_branch():
    adapter = MockAdapter()
    raw = asyncio.run(adapter.chat_completion(
        [ChatMessage(role="user", content="【task:suggest】请给建议")]
    ))
    data = json.loads(raw.content)
    assert len(data["suggestions"]) == 3
    assert all(s.startswith("我") for s in data["suggestions"])


class FakeNarrative:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def suggest_replies(self, session_id, *, scene="", profile=None, branch_id="main"):
        self.calls.append((session_id, scene, branch_id))
        return ["一", "二", "三"]


class FakeSessionRepo:
    async def get(self, session_id):
        return {"session_id": session_id, "branch_id": "main"} if session_id == "sess_ok" else None


class FakeContainer:
    def __init__(self) -> None:
        self.session_repo = FakeSessionRepo()
        self.narrative = FakeNarrative()

    async def llm_profile(self):
        return None


def test_suggestions_route_returns_items():
    c = FakeContainer()
    result = asyncio.run(suggest_replies("sess_ok", SuggestIn(), c=c))
    assert result == {"ok": True, "items": ["一", "二", "三"]}
    # 不传 scene 时路由只把空字符串交给服务层，由服务层用世界默认场景
    assert c.narrative.calls == [("sess_ok", "", "main")]
    asyncio.run(suggest_replies("sess_ok", SuggestIn(scene="任意场景"), c=c))
    assert c.narrative.calls[-1] == ("sess_ok", "任意场景", "main")


def test_suggestions_route_404_for_unknown_session():
    c = FakeContainer()
    try:
        asyncio.run(suggest_replies("sess_missing", SuggestIn(), c=c))
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, "code", "") == "E_SESSION_NOT_FOUND"
    else:
        raise AssertionError("should raise")
