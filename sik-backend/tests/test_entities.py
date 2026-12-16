"""实体自动建档（B7）：0.85 去重、实体扫描任务解析、服务建档与跳过。"""

from __future__ import annotations

import asyncio

from src.core.schemas.character import CharacterState, Mention
from src.core.schemas.segment import NarrativeSegment, SpeechSegment
from src.llm.tasks import entity_scan_task
from src.services.character_service.mentions import (
    dedupe_mentions,
    is_duplicate_name,
    normalize_name,
)
from src.services.character_service.service import CharacterService
from src.services.narrative_service.service import NarrativeService


def _mention(name: str, **kw) -> Mention:
    base = {"name": name}
    base.update(kw)
    return Mention(**base)


def test_normalize_and_duplicate_rules() -> None:
    assert normalize_name(" 格里姆 · 灰狼 ") == "格里姆·灰狼"
    assert is_duplicate_name("格里姆·灰狼", ["格里姆· 灰狼"])
    assert is_duplicate_name("霍格", ["老霍格"])     # 省略前缀
    assert is_duplicate_name("老霍格", ["霍格"])     # 反过来也算
    assert is_duplicate_name("格里姆·灰狼", ["格里姆灰狼"])  # 相似度 ≥ 0.85
    assert not is_duplicate_name("维尔", ["老霍格", "薇拉·红烛", "伊沃·银针"])
    assert is_duplicate_name("   ", ["老霍格"])
    assert not is_duplicate_name("新人", [])


def test_dedupe_mentions_also_dedupes_within_batch() -> None:
    mentions = [
        _mention("老霍格"), _mention("霍格"), _mention("薇拉"),
        _mention("薇拉"), _mention("格里姆·灰狼"),
    ]
    fresh, skipped = dedupe_mentions(mentions, ["老霍格"])
    assert [m.name for m in fresh] == ["薇拉", "格里姆·灰狼"]
    assert [m.name for m in skipped] == ["老霍格", "霍格", "薇拉"]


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


def test_entity_scan_task_parses_and_filters() -> None:
    payload = (
        '{"mentions":['
        '{"name":"老霍格","identity":"酒馆老板","tier_hint":"main"},'
        '{"name":"薇拉","identity":"酒馆侍应","tier_hint":"supporting",'
        '"details":["d1","d2","d3","d4"],"sample":"' + "x" * 120 + '"},'
        '{"name":"   "},'
        '{"name":"格里姆","identity":"佣兵队长","tier_hint":"main"},'
        '{"name":"薇拉"}'
        ']}'
    )
    client = FakeClient(payload)
    mentions = asyncio.run(entity_scan_task.run(
        client, transcript="一个驼背老人走了进来。", known_names=["老霍格"],
    ))
    assert [m.name for m in mentions] == ["薇拉", "格里姆"]
    assert mentions[0].tier_hint == "supporting"
    assert mentions[1].tier_hint == "extra"  # 模型想建 main 也不行
    assert len(mentions[0].details) == 3
    assert len(mentions[0].sample) <= 60
    prompt = client.prompts[0]
    assert "task:entity_scan" in prompt
    assert "- 老霍格" in prompt
    assert "驼背老人" in prompt


def test_entity_scan_task_bad_json_and_empty() -> None:
    bad = FakeClient("oops")
    assert asyncio.run(entity_scan_task.run(bad, transcript="剧情", known_names=[])) == []
    empty = FakeClient('{"mentions":[{"name":"薇拉"}]}')
    assert asyncio.run(entity_scan_task.run(empty, transcript=" ", known_names=[])) == []
    assert empty.prompts == []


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


def _existing() -> CharacterState:
    return CharacterState(
        char_id="keeper_hog", session_id="sess_e", name="老霍格",
        tier="supporting", memory_level="L2",
    )


def test_create_new_mentions_skips_existing_and_duplicates() -> None:
    repo = FakeRepo([_existing()])
    service = CharacterService(repo)
    created = asyncio.run(service.create_new_mentions(
        "sess_e",
        [_mention("老霍格"), _mention("霍格"), _mention("薇拉·红烛", identity="酒馆侍应")],
        story_min=120,
    ))
    assert [s.name for s in created] == ["薇拉·红烛"]
    assert created[0].tier == "supporting"
    assert created[0].first_appear_min == 120
    # 同一批再扫一遍不会重复建档
    again = asyncio.run(service.create_new_mentions(
        "sess_e", [_mention("薇拉·红烛")], existing_states=created,
    ))
    assert again == []
    assert len(repo.upserted) == 1


def test_scan_entities_skips_mock_and_bad_output() -> None:
    repo = FakeRepo([])
    service = NarrativeService.__new__(NarrativeService)
    service._characters = CharacterService(repo)

    mock = FakeClient('{"mentions":[{"name":"薇拉"}]}')
    mock.provider = "mock"
    segs = [NarrativeSegment(content="门口走进来一个戴帽子的女人。")]
    assert asyncio.run(service._scan_entities(
        mock, "sess_e", "main", segs, states=[], story_min=30,
    )) == []
    assert mock.prompts == []

    bad = FakeClient("not json")
    assert asyncio.run(service._scan_entities(
        bad, "sess_e", "main", segs, states=[], story_min=30,
    )) == []
    assert repo.upserted == []

    good = FakeClient(
        '{"mentions":[{"name":"老铁匠","identity":"镇上的铁匠","tier_hint":"supporting"}]}'
    )
    created = asyncio.run(service._scan_entities(
        good, "sess_e", "main",
        [NarrativeSegment(content="一个驼背老人走了进来。"),
         SpeechSegment(char_id="keeper_hog", name="老霍格", text="那是老铁匠。")],
        states=[], story_min=30, user_input="我打量了一眼门口",
    ))
    assert [c["name"] for c in created] == ["老铁匠"]
    assert created[0]["identity"] == "镇上的铁匠"
    assert created[0]["tier"] == "supporting"
    assert len(repo.upserted) == 1
    prompt = good.prompts[0]
    assert "玩家行动：我打量了一眼门口" in prompt
    assert "老霍格：那是老铁匠。" in prompt
