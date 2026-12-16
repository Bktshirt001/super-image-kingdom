"""实体语义去重：LLM 判断新提及是否指向已有角色（别名/外号/身份一致）。"""

from __future__ import annotations

import asyncio
import json

from src.core.schemas.character import CharacterState, Mention
from src.core.schemas.llm_common import ChatMessage
from src.core.schemas.segment import NarrativeSegment
from src.llm.providers.mock_adapter import MockAdapter
from src.llm.tasks import entity_match_task
from src.services.character_service.service import CharacterService
from src.services.narrative_service.service import NarrativeService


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


class SeqClient(FakeClient):
    def __init__(self, contents: list[str]) -> None:
        super().__init__("")
        self.contents = list(contents)

    async def chat_completion(self, messages, temperature=0.7, max_tokens=1024,
                              response_format="text", timeout_s=60.0):
        self.prompts.append("\n".join(m.content for m in messages))
        index = min(len(self.prompts) - 1, len(self.contents) - 1)
        if index >= len(self.contents):
            raise RuntimeError("no more canned responses")
        return _Resp(self.contents[index])


class RaisingSecondClient(FakeClient):
    async def chat_completion(self, messages, temperature=0.7, max_tokens=1024,
                              response_format="text", timeout_s=60.0):
        self.prompts.append("\n".join(m.content for m in messages))
        if len(self.prompts) == 1:
            return _Resp(self.content)
        raise RuntimeError("match failed")


class FakeRepo:
    def __init__(self, states: list[CharacterState] | None = None) -> None:
        self.states = {s.char_id: s for s in (states or [])}
        self.upserted: list[CharacterState] = []

    async def list_active(self, session_id, branch_id="main", limit=50):
        return list(self.states.values())[:limit]

    async def get(self, session_id, branch_id, char_id):
        return self.states.get(char_id)

    async def touch_speech(self, session_id, branch_id, char_id, now_min):
        return None

    async def upsert(self, state: CharacterState) -> None:
        self.states[state.char_id] = state
        self.upserted.append(state)


def _keeper() -> CharacterState:
    return CharacterState(
        char_id="keeper_hog", session_id="sess_e", name="老霍格",
        tier="supporting", memory_level="L2",
        notes=json.dumps(
            {"identity": "三灯酒馆的老掌柜", "personality": "半眯着眼，话不多"},
            ensure_ascii=False,
        ),
    )


def test_entity_match_task_filters_and_validates() -> None:
    mentions = [
        Mention(name="铁匠巴顿", identity="镇上的铁匠"),
        Mention(name="白衣女人"),
    ]
    known = [{"name": "老霍格", "identity": "三灯酒馆的老掌柜", "personality": "半眯着眼"}]
    payload = (
        '{"matches":['
        '{"mention":"铁匠巴顿","existing":"老霍格"},'
        '{"mention":"白衣女人","existing":"不存在的人"},'
        '{"mention":"没出现的人","existing":"老霍格"}'
        ']}'
    )
    client = FakeClient(payload)
    matched = asyncio.run(entity_match_task.run(client, mentions=mentions, known=known))
    assert matched == ["铁匠巴顿"]
    prompt = client.prompts[0]
    assert "task:entity_match" in prompt
    assert "老霍格" in prompt
    assert "三灯酒馆的老掌柜" in prompt
    assert "铁匠巴顿" in prompt
    assert "白衣女人" in prompt


def test_entity_match_task_safe_failures() -> None:
    mentions = [Mention(name="铁匠巴顿")]
    known = [{"name": "老霍格"}]
    assert asyncio.run(entity_match_task.run(FakeClient("oops"), mentions=mentions, known=known)) == []
    assert asyncio.run(entity_match_task.run(
        FakeClient('{"matches":"不是列表"}'), mentions=mentions, known=known,
    )) == []
    assert asyncio.run(entity_match_task.run(FakeClient('{"matches":[]}'), mentions=[], known=known)) == []
    assert asyncio.run(entity_match_task.run(FakeClient('{"matches":[]}'), mentions=mentions, known=[])) == []


def test_mock_adapter_entity_match_branch() -> None:
    adapter = MockAdapter()
    raw = asyncio.run(adapter.chat_completion(
        [ChatMessage(role="user", content="【task:entity_match】请判断")]
    ))
    assert json.loads(raw.content) == {"matches": []}


def test_scan_entities_semantic_match_skips_creation() -> None:
    repo = FakeRepo([_keeper()])
    service = NarrativeService.__new__(NarrativeService)
    service._characters = CharacterService(repo)
    scan = '{"mentions":[{"name":"铁匠巴顿","identity":"镇上的铁匠","tier_hint":"supporting"}]}'
    match = '{"matches":[{"mention":"铁匠巴顿","existing":"老霍格"}]}'
    client = SeqClient([scan, match])
    created = asyncio.run(service._scan_entities(
        client, "sess_e", "main", [NarrativeSegment(content="巴顿在门口敲了两下铁砧。")],
        states=[_keeper()], story_min=30,
    ))
    assert created == []
    assert repo.upserted == []
    assert len(client.prompts) == 2
    assert "task:entity_scan" in client.prompts[0]
    assert "task:entity_match" in client.prompts[1]
    assert "三灯酒馆的老掌柜" in client.prompts[1]


def test_scan_entities_unmatched_mention_still_creates() -> None:
    repo = FakeRepo([_keeper()])
    service = NarrativeService.__new__(NarrativeService)
    service._characters = CharacterService(repo)
    scan = '{"mentions":[{"name":"老铁匠","identity":"镇上的铁匠","tier_hint":"supporting"}]}'
    match = '{"matches":[{"mention":"另一个人","existing":"老霍格"}]}'  # 不在候选名单里，忽略
    client = SeqClient([scan, match])
    created = asyncio.run(service._scan_entities(
        client, "sess_e", "main", [NarrativeSegment(content="一个驼背老人走了进来。")],
        states=[_keeper()], story_min=30,
    ))
    assert [c["name"] for c in created] == ["老铁匠"]
    assert created[0]["identity"] == "镇上的铁匠"
    assert len(repo.upserted) == 1


def test_scan_entities_match_failure_falls_back_to_creating() -> None:
    repo = FakeRepo([_keeper()])
    service = NarrativeService.__new__(NarrativeService)
    service._characters = CharacterService(repo)
    client = RaisingSecondClient(
        '{"mentions":[{"name":"白衣女人","identity":"街口卖药的","tier_hint":"extra"}]}'
    )
    created = asyncio.run(service._scan_entities(
        client, "sess_e", "main", [NarrativeSegment(content="门口走进来一个白衣女人。")],
        states=[_keeper()], story_min=30,
    ))
    # 语义去重这一步失败时不能拦掉建档
    assert [c["name"] for c in created] == ["白衣女人"]
    assert len(repo.upserted) == 1
