"""耗时估算：玩家没明说时间时由模型补位（llm_estimated）。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from src.core.schemas.common import StoryTime
from src.llm.tasks import duration_estimate_task
from src.services.timeline_service.service import MAX_SINGLE_MIN, TimelineService


class FakeClient:
    provider = "openai_compat"
    model = "fake-chat"

    def __init__(self, content: str = '{"duration_min": 75, "reason": "喝到后半夜"}') -> None:
        self._content = content
        self.calls = 0

    async def chat_completion(self, *args, **kwargs):  # noqa: ANN002, ANN003
        self.calls += 1
        return SimpleNamespace(content=self._content)


class MockClient:
    provider = "mock"
    model = "mock"

    def __init__(self) -> None:
        self.calls = 0

    async def chat_completion(self, *args, **kwargs):  # noqa: ANN002, ANN003
        self.calls += 1
        raise AssertionError("演示模型不应调用估算任务")


class BrokenClient:
    provider = "openai_compat"
    model = "broken"

    async def chat_completion(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise RuntimeError("upstream 500")


def _service() -> TimelineService:
    return TimelineService(None, None)


def _story_time() -> StoryTime:
    return StoryTime.from_minutes(90)


def test_llm_estimate_used_when_player_silent_about_time():
    client = FakeClient('{"duration_min": 75, "reason": "喝到后半夜"}')
    result = asyncio.run(
        _service().estimate_duration("我把杯里的酒饮尽，慢慢听着琴声", story_time=_story_time(),
                                     client=client, scene="酒馆大堂")
    )
    assert result.source == "llm_estimated"
    assert result.duration_min == 75
    assert result.note == "喝到后半夜"
    assert client.calls == 1


def test_player_declared_wins_and_skips_model():
    client = FakeClient('{"duration_min": 600}')
    result = asyncio.run(
        _service().estimate_duration("我在房里休息三个小时", story_time=_story_time(), client=client)
    )
    assert result.source == "player_declared"
    assert result.duration_min == 180
    assert client.calls == 0


def test_alias_declaration_also_skips_model():
    client = FakeClient('{"duration_min": 600}')
    result = asyncio.run(
        _service().estimate_duration("我点上一炷香慢慢等", story_time=_story_time(), client=client)
    )
    assert (result.source, result.duration_min) == ("player_declared", 30)
    assert client.calls == 0


def test_mock_provider_falls_back_to_rule():
    client = MockClient()
    result = asyncio.run(
        _service().estimate_duration("我坐到吧台边向老板打听", action_hint="交谈",
                                     story_time=_story_time(), client=client)
    )
    assert (result.source, result.duration_min) == ("rule_default", 30)


def test_missing_client_keeps_rule_default():
    result = asyncio.run(
        _service().estimate_duration("我坐到吧台边向老板打听", "交谈", story_time=_story_time())
    )
    assert result.source == "rule_default"


def test_garbage_json_falls_back():
    client = FakeClient("这不是 JSON")
    result = asyncio.run(
        _service().estimate_duration("我在窗边站着，看街上的人来来往往", action_hint="观察",
                                     story_time=_story_time(), client=client)
    )
    assert (result.source, result.duration_min) == ("rule_default", 10)


def test_zero_and_negative_are_rejected():
    for content in ('{"duration_min": 0}', '{"duration_min": -30}', '{"duration_min": null}'):
        client = FakeClient(content)
        result = asyncio.run(
            _service().estimate_duration("我坐在角落里发呆", action_hint="等待",
                                         story_time=_story_time(), client=client)
        )
        assert (result.source, result.duration_min) == ("rule_default", 120)


def test_huge_estimate_is_clamped_to_one_day():
    client = FakeClient('{"duration_min": 99999, "reason": "睡死过去"}')
    result = asyncio.run(
        _service().estimate_duration("我倒头就睡，一觉睡到自然醒", story_time=_story_time(),
                                     client=client)
    )
    assert result.source == "llm_estimated"
    assert result.duration_min == duration_estimate_task.ESTIMATE_MAX


def test_single_day_estimate_is_inside_turn_cap():
    assert duration_estimate_task.ESTIMATE_MAX <= MAX_SINGLE_MIN


def test_upstream_error_does_not_raise():
    result = asyncio.run(
        _service().estimate_duration("我把斗篷上的雨水抖了抖", action_hint="交谈",
                                     story_time=_story_time(), client=BrokenClient())
    )
    assert (result.source, result.duration_min) == ("rule_default", 30)


def test_chinese_numerals_are_player_declared():
    service = _service()
    cases = {
        "我在房里休息三个小时": 180,
        "先等我二十分钟": 20,
        "我在马厩旁站了两个时辰": 240,
        "半小时后我再回来": 30,
    }
    for text, expected in cases.items():
        result = service.resolve_duration(text, "交谈", _story_time())
        assert result.source == "player_declared", text
        assert result.duration_min == expected, text


def test_until_next_dawn_counts_to_next_morning():
    """从中午等到天亮是 18 小时，不是固定 8 小时。"""
    service = _service()
    noon = StoryTime.from_minutes(12 * 60)
    cases = [
        "我回房躺下，等明天早上再去码头打听消息。",
        "我坐在角落里熬到天亮。",
        "我守到天亮才敢合眼。",
        "我睡到次日清晨。",
    ]
    for text in cases:
        result = service.resolve_duration(text, "交谈", noon)
        assert result.source == "player_declared", text
        assert result.duration_min == 18 * 60, text


def test_deadline_mention_does_not_skip_the_clock():
    """「天亮前我得走」是期限，不是「把时间推到天亮」。"""
    service = _service()
    result = service.resolve_duration("天亮前我得离开这镇子", "交谈", StoryTime.from_minutes(12 * 60))
    assert result.source != "player_declared"


def test_short_utterance_skips_model():
    client = FakeClient()
    result = asyncio.run(
        _service().estimate_duration("嗯", story_time=_story_time(), client=client)
    )
    assert client.calls == 0
    assert result.source in {"rule_default", "fallback"}
