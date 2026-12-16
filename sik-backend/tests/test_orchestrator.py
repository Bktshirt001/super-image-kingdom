"""C 路合并规则单测（backend-doc/04）。"""

from __future__ import annotations

from src.core.schemas.segment import NarrativeSegment, SpeechSegment
from src.services.narrative_service.orchestrator import (
    MAX_SEGMENTS,
    closing_narrative,
    orchestrate,
    total_duration,
)


def _narr(content: str = "旁白", weight: float = 5.0, duration: int = 1) -> NarrativeSegment:
    return NarrativeSegment(content=content, duration=duration, time_weight=weight)


def _speech(char_id: str = "a", weight: float = 5.0, duration: int = 1) -> SpeechSegment:
    return SpeechSegment(char_id=char_id, name=char_id, text="台词", duration=duration,
                         time_weight=weight)


def test_empty_input_yields_empty_output() -> None:
    segments, dropped = orchestrate([], [])
    assert segments == []
    assert dropped == []


def test_narrative_comes_first_on_same_weight() -> None:
    segments, _ = orchestrate([_narr(weight=5)], [_speech(weight=5)])
    assert [s.type for s in segments] == ["narrative", "speech"]


def test_lower_weight_wins() -> None:
    segments, _ = orchestrate([_narr(weight=7)], [_speech(weight=2)])
    assert [s.type for s in segments] == ["speech", "narrative"]


def test_narrative_run_is_capped_and_dropped_is_reported() -> None:
    segments, dropped = orchestrate([_narr(f"旁白{i}", weight=5) for i in range(3)], [])
    assert [s.type for s in segments] == ["narrative", "narrative"]
    assert "narrative_run" in dropped


def test_speech_run_allows_three() -> None:
    segments, dropped = orchestrate([], [_speech(c, weight=5) for c in "abcd"])
    assert len([s for s in segments if s.type == "speech"]) == 3
    assert "speech_run" in dropped


def test_max_segments_truncates_tail_and_reports() -> None:
    # 交错类型，避免先被「连续旁白/气泡上限」拦掉，只测 max_segments
    narratives = [_narr(f"旁白{i}", weight=float(i)) for i in range(5)]
    speeches = [_speech(f"c{i}", weight=float(i)) for i in range(5)]
    segments, dropped = orchestrate(narratives, speeches)
    assert len(segments) == MAX_SEGMENTS
    assert "max_segments" in dropped


def test_total_duration_sums_segments() -> None:
    segments, _ = orchestrate([_narr(duration=4)], [_speech(duration=1)])
    assert total_duration(segments) == 5


def test_closing_narrative_is_free() -> None:
    seg = closing_narrative("对话暂时停了下来。")
    assert seg.content
    assert seg.duration == 0
    assert seg.time_weight > 9        # 排到最后
