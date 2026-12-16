"""角色状态进 prompt + 行为类型推断 + auto 跨轮上下文。"""

from __future__ import annotations

import asyncio
import json

from src.api.routes.session import list_characters
from src.core.schemas.character import CharacterBrief, CharacterState
from src.core.schemas.common import StoryTime
from src.core.schemas.llm_common import ChatResult, Usage
from src.core.schemas.segment import NarrativeSegment, SpeechSegment
from src.llm.tasks import narrative_task, speech_task
from src.services.character_service.service import CharacterService
from src.services.narrative_service.service import _with_round_context
from src.services.timeline_service.action_type import infer_action_type
from src.services.timeline_service.service import DEFAULT_DURATION


def test_infer_action_type_rules():
    assert infer_action_type("我在楼上房里歇了三个小时") == "休息"
    assert infer_action_type("我住店要一间房") == "住宿"
    assert infer_action_type("我吃个面包") == "用餐"
    assert infer_action_type("我买一瓶药水") == "交易"
    assert infer_action_type("我看看四周") == "观察"
    assert infer_action_type("我问老板最近有没有怪事") == "交谈"
    assert infer_action_type("我在门口等着") == "等待"
    assert infer_action_type("我赶路去雪谷") == "长途赶路"
    assert infer_action_type("我走到窗边") == "短途移动"
    # 有看/问等更具体的动作时，不被「走」抢先
    assert infer_action_type("我走到窗边看外面的雪") == "观察"
    assert infer_action_type("") == "交谈"


def test_infer_action_type_keys_exist_in_default_duration():
    samples = [
        "睡觉", "住店", "吃饭", "买东西", "看看", "说话", "等等",
        "赶路", "走走",
    ]
    for text in samples:
        assert infer_action_type(text) in DEFAULT_DURATION


def test_with_round_context_appends_segments():
    base = "【近期发展】\n- 开场"
    out = _with_round_context(base, [
        NarrativeSegment(content="雨小了。"),
        SpeechSegment(char_id="c1", name="老巴尔特", text="银币先收回去。"),
    ])
    assert base in out
    assert "【本回合刚发生" in out
    assert "雨小了。" in out
    assert "老巴尔特：银币先收回去。" in out
    # 没有片段时原样返回
    assert _with_round_context(base, []) == base


def _state() -> CharacterState:
    notes = json.dumps({
        "identity": "酒馆老板",
        "personality": "沉稳",
        "speech_style": "话少",
        "relation": "老主顾",
    }, ensure_ascii=False)
    return CharacterState(
        char_id="keeper", session_id="sess_1", name="老巴尔特",
        tier="supporting", memory_level="L2",
        relation_score=1, mood="警觉", holdings=["银币", "旧钥匙"], notes=notes,
    )


def test_brief_from_state_carries_mood_and_holdings():
    brief = CharacterService.brief_from_state(_state())
    assert brief.mood == "警觉"
    assert brief.holdings == ["银币", "旧钥匙"]
    card = brief.to_card()
    assert "此刻情绪警觉" in card
    assert "银币" in card


class RecordingClient:
    provider = "openai_compat"

    def __init__(self, payload: str) -> None:
        self.payload = payload
        self.prompts: list[str] = []

    async def chat_completion(
        self, messages, temperature=0.7, max_tokens=1024,
        response_format="text", timeout_s=60.0,
    ) -> ChatResult:
        self.prompts.append("\n".join(m.content for m in messages))
        return ChatResult(
            content=self.payload, raw_json={},
            usage=Usage(prompt_tokens=1, completion_tokens=1),
            provider="openai_compat", model="fake",
        )


def test_speech_and_narrative_prompts_include_mood_and_holdings():
    brief = CharacterService.brief_from_state(_state())
    client = RecordingClient('{"segments": []}')
    asyncio.run(speech_task.run(
        client, candidates=[brief], ctx_text="", core="", scene="酒馆",
        user_input="你好",
    ))
    prompt = client.prompts[-1]
    assert "此刻情绪=警觉" in prompt
    assert "身上带着=银币、旧钥匙" in prompt

    client2 = RecordingClient('{"segments": []}')
    asyncio.run(narrative_task.run(
        client2, ctx_text="", core="", scene="酒馆",
        story_time=StoryTime.from_minutes(0), user_input="你好",
        passive=[brief],
    ))
    prompt2 = client2.prompts[-1]
    assert "情绪：警觉" in prompt2
    assert "身上带着：银币、旧钥匙" in prompt2


class FakeSessionRepo:
    async def get(self, session_id):
        if session_id != "sess_1":
            return None
        return {
            "session_id": "sess_1", "branch_id": "main",
            "protagonist_id": "hero", "title": "t", "world_id": "demo",
        }


class FakeCharacters:
    def __init__(self, states: list[CharacterState]) -> None:
        self.states = states

    async def list_states(self, session_id, branch_id="main", limit=50):
        return self.states


class FakeContainer:
    def __init__(self, states: list[CharacterState]) -> None:
        self.session_repo = FakeSessionRepo()
        self.characters = FakeCharacters(states)


def test_characters_route_returns_growth_fields():
    hero = CharacterState(
        char_id="hero", session_id="sess_1", name="洛恩·霜刃",
        tier="main", memory_level="L1", mood="平静", holdings=["未拆的信"],
        notes=json.dumps({"identity": "外乡剑士", "relation": "自己"}, ensure_ascii=False),
    )
    c = FakeContainer([hero, _state()])
    result = asyncio.run(list_characters("sess_1", c=c))
    assert result["ok"] is True
    assert result["count"] == 2
    keeper = next(i for i in result["items"] if i["char_id"] == "keeper")
    assert keeper["mood"] == "警觉"
    assert keeper["holdings"] == ["银币", "旧钥匙"]
    assert keeper["relation_score"] == 1
    assert keeper["identity"] == "酒馆老板"
    assert keeper["is_protagonist"] is False
    hero_item = next(i for i in result["items"] if i["char_id"] == "hero")
    assert hero_item["is_protagonist"] is True
