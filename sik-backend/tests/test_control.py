"""发言控制单测（backend-doc/05）。"""

from __future__ import annotations

from src.core.schemas.control import RoundState
from src.core.schemas.segment import NarrativeSegment, SpeechSegment
from src.services.control_service.service import (
    MAX_AUTO_CHAIN,
    MAX_DURATION_SUM,
    MAX_SPEECH,
    TOKEN_BUDGET,
    accumulate,
    decide,
    detect_loop,
    hard_limit,
    similarity,
)


def _speech(text: str = "台词", duration: int = 1) -> SpeechSegment:
    return SpeechSegment(char_id="a", name="a", text=text, duration=duration)


def _narr(duration: int = 1) -> NarrativeSegment:
    return NarrativeSegment(content="旁白", duration=duration)


# ---------------------------------------------------------------- 相似度
def test_identical_texts_are_fully_similar() -> None:
    assert similarity("今晚风大，外乡人来得少", "今晚风大，外乡人来得少") == 1.0


def test_unrelated_texts_score_low() -> None:
    assert similarity("今晚风大", "帮我拿一壶酒来") < 0.5


def test_empty_texts_are_not_similar() -> None:
    assert similarity("", "") == 0.0
    assert similarity("台词", "") == 0.0


# ---------------------------------------------------------------- 循环检测
def test_detect_loop_flags_repeat() -> None:
    assert detect_loop(["今晚风大，外乡人来得少"], ["今晚风大，外乡人来得少"]) is True


def test_detect_loop_ignores_new_content() -> None:
    assert detect_loop(["我这就去后厨看看"], ["今晚风大，外乡人来得少"]) is False


def test_detect_loop_without_history() -> None:
    assert detect_loop(["随便什么"], []) is False


def test_detect_loop_only_checks_recent_window() -> None:
    old = ["很早以前说过的话"]
    window = ["第一句", "第二句", "第三句"]
    assert detect_loop(["很早以前说过的话"], old + window) is False


# ---------------------------------------------------------------- 累加
def test_accumulate_sums_counts() -> None:
    state = RoundState(mode="auto")
    segments = [_narr(duration=2), _speech(duration=1), _speech(duration=1)]
    nxt = accumulate(state, segments)
    assert nxt.speech_count == 2
    assert nxt.total_duration == 4
    assert nxt.token_used > 0
    assert state.speech_count == 0          # 原对象不被改写


# ---------------------------------------------------------------- 硬上限
def test_hard_limits_in_priority_order() -> None:
    assert hard_limit(RoundState(speech_count=MAX_SPEECH)) == "max_speech"
    assert hard_limit(RoundState(chain_count=MAX_AUTO_CHAIN)) == "max_auto_chain"
    assert hard_limit(RoundState(total_duration=MAX_DURATION_SUM)) == "max_duration_sum"
    assert hard_limit(RoundState(token_used=TOKEN_BUDGET)) == "token_budget"
    assert hard_limit(RoundState()) == ""


def test_player_mode_stops_after_one_round() -> None:
    d = decide(RoundState(), mode="player")
    assert (d.signal, d.hit_hard_limit) == ("stop", False)


def test_auto_mode_keeps_going() -> None:
    d = decide(RoundState(mode="auto"), mode="auto")
    assert d.signal == "continue"


def test_hard_limit_beats_mode_and_signal() -> None:
    d = decide(RoundState(speech_count=MAX_SPEECH, mode="auto"), mode="auto",
               user_signal="continue")
    assert d.signal == "break"
    assert d.hit_hard_limit is True
    assert d.add_closing_narrative is True


def test_loop_stops_with_closing_narrative() -> None:
    d = decide(RoundState(mode="auto"), mode="auto", loop=True)
    assert d.signal == "stop"
    assert d.reason == "loop_detected"
    assert d.add_closing_narrative is True


def test_user_signal_respected() -> None:
    assert decide(RoundState(mode="auto"), mode="auto", user_signal="break").signal == "break"
    assert decide(RoundState(mode="auto"), mode="auto", user_signal="stop").signal == "stop"
