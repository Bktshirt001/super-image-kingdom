"""记忆老化纯函数单测（backend-doc/02）。"""

from __future__ import annotations

from src.core.schemas.memory import EventMemory
from src.services.memory_service.aging import (
    ARCHIVE_TIER,
    COLD_ACTION,
    LONG_JUMP_MIN,
    age_action,
    events_to_archive,
    recency_score,
    should_hard_reset,
    tier_of,
    weight_of,
)


# ---------------------------------------------------------------- 新近度
def test_recency_steps() -> None:
    assert recency_score(0) == 3
    assert recency_score(1440) == 3
    assert recency_score(1441) == 2
    assert recency_score(4320) == 2
    assert recency_score(4321) == 1
    assert recency_score(10080) == 1
    assert recency_score(10081) == 0
    assert recency_score(999999) == 0


def test_recency_negative_delta_counts_as_now() -> None:
    """时间倒退（快照回跳后的旧数据）按「刚刚发生」处理，不惩罚。"""
    assert recency_score(-500) == 3


# ---------------------------------------------------------------- 权重
def test_weight_sums_three_parts() -> None:
    assert weight_of(5, 0, 2) == 10          # 满权重
    assert weight_of(3, 2000, 0) == 5        # 3 + 2 + 0
    assert weight_of(0, 999999, 0) == 0      # 全衰减


def test_weight_clamps_inputs() -> None:
    assert weight_of(99, 0, 99) == 10        # 重要度与相关性都被钳制
    assert weight_of(-5, 999999, -1) == 0


def test_tier_thresholds() -> None:
    assert tier_of(0) == "low"
    assert tier_of(3) == "low"
    assert tier_of(4) == "mid"
    assert tier_of(7) == "mid"
    assert tier_of(8) == "high"
    assert tier_of(10) == "high"


# ---------------------------------------------------------------- 老化档位
def test_age_action_keeps_first_day() -> None:
    assert age_action(0) == "keep"
    assert age_action(1440) == "keep"


def test_age_action_ladder() -> None:
    assert age_action(1441) == "compress_l3"
    assert age_action(2880) == "compress_l3"
    assert age_action(2881) == "evict_half_l3"
    assert age_action(5761) == "drop_l3"
    assert age_action(10081) == "summary_only_l2"
    assert age_action(21601) == COLD_ACTION


def test_age_action_triggered_memory_never_downgrades() -> None:
    """近期被召回过的记忆不降级——这是「复活」能生效的前提。"""
    assert age_action(21600, triggered=True) == "keep"
    assert age_action(5000, triggered=True) == "keep"


# ---------------------------------------------------------------- 长跃迁
def test_should_hard_reset_threshold() -> None:
    assert should_hard_reset(LONG_JUMP_MIN - 1) is False
    assert should_hard_reset(LONG_JUMP_MIN) is True
    assert should_hard_reset(480) is True     # 住宿一整晚
    assert should_hard_reset(30) is False


def test_events_to_archive_keeps_high_weight_only() -> None:
    hot = EventMemory(event_id="hot", session_id="s", time_mark=100, importance=5)
    stale = EventMemory(event_id="stale", session_id="s", time_mark=100, importance=1)
    picked = events_to_archive([hot, stale], now_min=100)
    ids = {e.event_id for e in picked}
    assert "hot" in ids
    assert "stale" not in ids
    assert ARCHIVE_TIER == "mid"
