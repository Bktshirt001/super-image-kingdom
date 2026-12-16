"""玩家片段拆句：规则纯函数，不起服务、不连库。"""

from __future__ import annotations

from src.core.schemas.segment import SpeechSegment
from src.services.narrative_service.player_segment import (
    PLAYER_TEXT_MAX,
    build_player_segment,
)


def _build(text: str) -> SpeechSegment:
    seg = build_player_segment(text, char_id="hero_kael", name="凯尔")
    assert seg is not None
    return seg


def test_quoted_speech_splits_action_and_text() -> None:
    seg = _build("我压低声音，问他：「夜蔷薇的人昨晚来过吗？」")
    assert seg.action == "我压低声音，问他"
    assert seg.text == "夜蔷薇的人昨晚来过吗？"


def test_corner_brackets_and_curly_quotes() -> None:
    assert _build("『谁在那儿？』我握紧剑柄").text == "谁在那儿？"
    assert _build("她说：“三枚铜币。”").text == "三枚铜币。"
    assert _build('我问："还有空房吗？"').text == "还有空房吗？"


def test_colon_splits_when_head_is_short() -> None:
    seg = _build("老板：来杯麦酒，记我账上")
    assert seg.action == "老板"
    assert seg.text == "来杯麦酒，记我账上"


def test_long_head_is_not_treated_as_action() -> None:
    long_head = "我绕过吧台边上那几个正赌得起劲的佣兵，一直走到角落里的那张长桌旁边停下来，然后开口问"
    seg = _build(f"{long_head}：这里有人坐吗")
    assert seg.action is None
    assert seg.text == f"{long_head}：这里有人坐吗"


def test_plain_action_kept_as_player_line() -> None:
    seg = _build("我坐到吧台边，向老板打听最近镇上的怪事")
    assert seg.action is None
    assert seg.text == "我坐到吧台边，向老板打听最近镇上的怪事"


def test_player_segment_never_costs_story_time() -> None:
    seg = _build("我睡到次日清晨")
    assert seg.duration == 0
    assert seg.time_weight == 0.0
    assert seg.type == "speech"
    assert seg.char_id == "hero_kael"
    assert seg.name == "凯尔"


def test_empty_quote_falls_back_to_colon_rule() -> None:
    # 「」里没内容，引号规则不命中，于是走冒号：前半句当动作、后半句当台词
    seg = _build("我推门进去：「」")
    assert seg.action == "我推门进去"
    assert seg.text == "「」"


def test_whitespace_squashed_and_text_truncated() -> None:
    seg = _build("  我  走到\n吧台边  ")
    assert seg.text == "我 走到 吧台边"
    long_text = "字" * (PLAYER_TEXT_MAX + 50)
    assert len(_build(long_text).text) == PLAYER_TEXT_MAX


def test_blank_input_returns_none() -> None:
    assert build_player_segment("   \n\t ", char_id="hero_kael", name="凯尔") is None
    assert build_player_segment("", char_id="hero_kael", name="凯尔") is None
