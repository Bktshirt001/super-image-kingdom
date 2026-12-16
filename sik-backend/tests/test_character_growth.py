"""角色成长：关系 / 情绪 / 持有物的规则写回与抽取任务。"""

from __future__ import annotations

import asyncio

from src.core.schemas.character import CharacterState, CharacterUpdate
from src.llm.tasks import character_update_task
from src.services.character_service.growth import (
    apply_character_update,
    is_changed,
    update_summary,
)
from src.services.character_service.service import CharacterService
from src.services.narrative_service.service import NarrativeService


def _state(**kw) -> CharacterState:
    base = {
        "char_id": "npc_a", "session_id": "sess_g", "name": "老巴尔特",
        "tier": "supporting", "memory_level": "L2",
    }
    base.update(kw)
    return CharacterState(**base)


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
        self.prompts.append(messages[0].content)
        return _Resp(self.content)


class FakeRepo:
    def __init__(self, states: list[CharacterState]) -> None:
        self.states = {s.char_id: s for s in states}
        self.upserted: list[CharacterState] = []

    async def list_active(self, session_id: str, branch_id: str = "main", limit: int = 50):
        return list(self.states.values())[:limit]

    async def get(self, session_id: str, branch_id: str, char_id: str):
        return self.states.get(char_id)

    async def touch_speech(self, session_id: str, branch_id: str, char_id: str, now_min: int):
        return None

    async def upsert(self, state: CharacterState) -> None:
        self.states[state.char_id] = state
        self.upserted.append(state)


# ---------------------------------------------------------------- 纯规则


def test_relation_clamps_to_range() -> None:
    high = _state(relation_score=2)
    low = _state(relation_score=-2)
    assert apply_character_update(high, CharacterUpdate(char_id="npc_a", relation_delta=1)).relation_score == 2
    assert apply_character_update(low, CharacterUpdate(char_id="npc_a", relation_delta=-1)).relation_score == -2

    mid = _state(relation_score=0)
    up = apply_character_update(mid, CharacterUpdate(char_id="npc_a", relation_delta=1))
    down = apply_character_update(mid, CharacterUpdate(char_id="npc_a", relation_delta=-1))
    assert up.relation_score == 1
    assert down.relation_score == -1


def test_mood_trims_and_falls_back() -> None:
    state = _state(mood="平静")
    assert apply_character_update(state, CharacterUpdate(char_id="npc_a", mood="  警惕  ")).mood == "警惕"
    assert apply_character_update(state, CharacterUpdate(char_id="npc_a", mood="   ")).mood == "平静"
    long_mood = apply_character_update(state, CharacterUpdate(char_id="npc_a", mood="非常非常非常非常非常警惕")).mood
    assert len(long_mood) == 12


def test_holdings_add_remove_dedupe_and_cap() -> None:
    state = _state(holdings=["银币", "旧剑"])
    upd = CharacterUpdate(
        char_id="npc_a", holdings_add=["铜币", "银币"], holdings_remove=["旧剑"],
    )
    out = apply_character_update(state, upd)
    assert out.holdings == ["银币", "铜币"]

    many = CharacterUpdate(char_id="npc_a", holdings_add=[f"物品{i}" for i in range(12)])
    capped = apply_character_update(state, many)
    assert len(capped.holdings) <= 8
    assert "物品0" in capped.holdings


def test_no_change_is_not_changed() -> None:
    state = _state(relation_score=1, mood="平静", holdings=["银币"])
    same = apply_character_update(state, CharacterUpdate(char_id="npc_a", mood="平静"))
    assert not is_changed(state, same)


# ---------------------------------------------------------------- 抽取任务


def test_task_filters_unknown_and_invalid_updates() -> None:
    payload = (
        '{"updates":['
        '{"char_id":"npc_a","relation_delta":1,"mood":"警惕","holdings_add":["铜币"]},'
        '{"char_id":"ghost","relation_delta":1},'
        '{"char_id":"npc_b","relation_delta":5},'
        '{"char_id":"npc_b","relation_delta":0,"holdings_remove":["银币"]}'
        ']}'
    )
    client = FakeClient(payload)
    updates = asyncio.run(character_update_task.run(
        client,
        transcript="玩家：把铜币推过去。 老巴尔特：收下。",
        participants=[
            {"char_id": "npc_a", "name": "老巴尔特", "relation_score": 0, "mood": "未知", "holdings": []},
            {"char_id": "npc_b", "name": "莉娜", "relation_score": 0, "mood": "平静", "holdings": ["银币"]},
        ],
    ))
    assert [u.char_id for u in updates] == ["npc_a", "npc_b"]
    assert updates[0].mood == "警惕"
    assert updates[1].holdings_remove == ["银币"]
    assert "char_id=npc_a" in client.prompts[0]


def test_task_returns_empty_without_input() -> None:
    client = FakeClient("{}")
    assert asyncio.run(character_update_task.run(client, transcript=" ", participants=[{"char_id": "a"}])) == []
    assert asyncio.run(character_update_task.run(client, transcript="剧情", participants=[])) == []


# ---------------------------------------------------------------- 服务与回写


def test_service_apply_updates_writes_changes() -> None:
    repo = FakeRepo([_state(relation_score=0, mood="未知")])
    service = CharacterService(repo)
    states = asyncio.run(service.list_states("sess_g"))
    updates = [CharacterUpdate(char_id="npc_a", relation_delta=1, mood="警惕", holdings_add=["铜币"])]
    summary = asyncio.run(service.apply_updates(states, updates))
    assert summary == [{
        "char_id": "npc_a", "name": "老巴尔特", "relation_score": 1,
        "relation_delta": 1, "mood": "警惕", "holdings": ["铜币"],
    }]
    assert repo.upserted and repo.states["npc_a"].mood == "警惕"


def test_service_apply_updates_skips_noop_and_unknown() -> None:
    repo = FakeRepo([_state()])
    service = CharacterService(repo)
    states = asyncio.run(service.list_states("sess_g"))
    assert asyncio.run(service.apply_updates(states, [
        CharacterUpdate(char_id="ghost", relation_delta=1),
        CharacterUpdate(char_id="npc_a", mood="未知"),
    ])) == []
    assert repo.upserted == []


def test_update_growth_skips_mock_and_writes_real_client() -> None:
    state = _state(relation_score=0, mood="未知")
    repo = FakeRepo([state])
    characters = CharacterService(repo)
    service = NarrativeService.__new__(NarrativeService)
    service._characters = characters

    mock = FakeClient('{"updates":[]}')
    mock.provider = "mock"
    assert asyncio.run(service._update_growth(mock, [state], [])) == []
    assert mock.prompts == []

    client = FakeClient('{"updates":[{"char_id":"npc_a","relation_delta":-1,"mood":"恼火"}]}')
    from src.core.schemas.segment import SpeechSegment

    growth = asyncio.run(service._update_growth(
        client, [state], [SpeechSegment(char_id="npc_a", name="老巴尔特", text="滚出去。")],
        user_input="我砸了他的酒壶",
    ))
    assert growth and growth[0]["relation_score"] == -1
    assert growth[0]["mood"] == "恼火"
    assert repo.states["npc_a"].relation_score == -1
