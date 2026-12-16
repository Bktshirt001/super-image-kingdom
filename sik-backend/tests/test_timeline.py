"""时间轴耗时标注单测（backend-doc/01）。"""

from __future__ import annotations

import asyncio

import pytest

from src.core.exceptions import AppError
from src.core.schemas.common import StoryTime
from src.services.timeline_service.service import MAX_SINGLE_MIN, TimelineService


@pytest.fixture()
def svc() -> TimelineService:
    # resolve_duration 是纯函数，不碰仓储
    return TimelineService(None, None)  # type: ignore[arg-type]


def test_declared_hours(svc: TimelineService) -> None:
    r = svc.resolve_duration("我在酒馆等了3个小时")
    assert (r.duration_min, r.source) == (180, "player_declared")


def test_declared_minutes(svc: TimelineService) -> None:
    r = svc.resolve_duration("我休息40分钟")
    assert (r.duration_min, r.source) == (40, "player_declared")


def test_declared_days(svc: TimelineService) -> None:
    r = svc.resolve_duration("我在旅店住了2天")
    assert r.duration_min == 2 * 1440


def test_alias_half_hour(svc: TimelineService) -> None:
    r = svc.resolve_duration("等了半小时")
    assert (r.duration_min, r.source) == (30, "player_declared")


def test_alias_incense_stick(svc: TimelineService) -> None:
    r = svc.resolve_duration("上了一炷香")
    assert (r.duration_min, r.source) == (30, "player_declared")


def test_sleep_until_next_morning_reverse_computes(svc: TimelineService) -> None:
    r = svc.resolve_duration("我睡到次日清晨", story_time=StoryTime.from_minutes(30))
    # 00:30 → 次日 06:00 = 1770 分钟
    assert r.duration_min == 1770
    assert r.note == "睡到次日清晨"


def test_rule_default_when_no_declaration(svc: TimelineService) -> None:
    r = svc.resolve_duration("我坐下喝了杯酒", "用餐")
    assert (r.duration_min, r.source) == (45, "rule_default")


def test_fallback_when_nothing_matches(svc: TimelineService) -> None:
    r = svc.resolve_duration("我看看四周")
    assert (r.duration_min, r.source) == (30, "fallback")


def test_declaration_is_clamped(svc: TimelineService) -> None:
    r = svc.resolve_duration("我等了99天")
    assert r.duration_min == MAX_SINGLE_MIN


def test_advance_rejects_negative(svc: TimelineService) -> None:
    # 不引入 pytest-asyncio：单测里直接跑一次事件循环
    with pytest.raises(AppError):
        asyncio.run(svc.advance("sess_x", -1))
