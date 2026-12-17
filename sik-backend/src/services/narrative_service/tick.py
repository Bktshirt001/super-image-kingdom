"""世界自主运转（tick）的纯规则：时间跨度、听觉判定、区域分组、不在场摘要。

玩家不说话时，世界照样往前走：
- 玩家所在区与听得见的区域（hear_cost ≤ 1）照常写进剧情流；
- 听不见的区域（hear_cost ≥ 2）不打断剧情，改写进事件记忆，之后可以被「听说过」。
纯函数，无 IO，可单测。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from src.core.schemas.character import CharacterState
from src.core.schemas.segment import NarrativeSegment, Segment, SpeechSegment
from src.core.schemas.space import AreaGraph

TICK_DEFAULT_MIN = 120
TICK_MIN = 5
TICK_MAX = 7 * 1440
HEARD_MAX_COST = 1
MAX_TICK_AREAS = 4
OFFSCREEN_IMPORTANCE = 2
TICK_SILENCE_TEXT = "四周安静下来，只有时间在慢慢走。"


def clamp_tick_minutes(minutes: int | None) -> int:
    """跳过的时间：默认 2 小时，最少 5 分钟，最多 7 天（与单轮上限一致）。"""
    if minutes is None:
        return TICK_DEFAULT_MIN
    return max(TICK_MIN, min(TICK_MAX, int(minutes)))


def is_audible(
    graph: AreaGraph | None,
    player_area: str | None,
    area_id: str | None,
) -> bool:
    """玩家站在 player_area，听不听得见 area_id 的动静。"""
    if graph is None or not player_area or not area_id:
        return False
    return graph.hear_cost(player_area, area_id) <= HEARD_MAX_COST


def group_states_by_area(
    states: Iterable[CharacterState],
    positions: Mapping[str, str],
    graph: AreaGraph,
) -> dict[str, list[CharacterState]]:
    """按所在区域给 NPC 分组；没位置的落到 default_area。"""
    groups: dict[str, list[CharacterState]] = {}
    fallback = graph.default_area or (graph.areas[0].area_id if graph.areas else None)
    for state in states:
        area = positions.get(state.char_id) or state.area_id or fallback
        if not area:
            continue
        groups.setdefault(area, []).append(state)
    return groups


def pick_tick_areas(
    graph: AreaGraph,
    groups: Mapping[str, Sequence[CharacterState]],
    player_area: str | None,
    *,
    max_areas: int = MAX_TICK_AREAS,
) -> list[str]:
    """这次 tick 演算哪些区域：玩家所在区优先，其余按人数从多到少补足。"""
    limit = max(1, max_areas)
    areas: list[str] = []
    if player_area:
        areas.append(player_area)
    ranked = sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
    for area_id, members in ranked:
        if len(areas) >= limit:
            break
        if area_id and area_id not in areas and members:
            areas.append(area_id)
    if not areas:
        fallback = graph.default_area or (graph.areas[0].area_id if graph.areas else None)
        if fallback:
            areas.append(fallback)
    return areas[:limit]


def segment_texts(segments: Sequence[Segment]) -> list[str]:
    """把片段压成文本行：旁白原样，台词带名字。"""
    lines: list[str] = []
    for seg in segments:
        if isinstance(seg, SpeechSegment):
            lines.append(f"{seg.name}：{seg.text}")
        elif isinstance(seg, NarrativeSegment) and seg.content:
            lines.append(seg.content)
    return lines


def offscreen_summary(
    area_name: str,
    segments: Sequence[Segment],
    *,
    limit: int = 240,
) -> str:
    """听不见的区域 → 一条事件记忆摘要（之后可以被「听说过」）。"""
    body = " ".join(segment_texts(segments)).strip()
    if not body:
        body = "（没有写到具体内容）"
    text = f"（{area_name}）{body}"
    return text if len(text) <= limit else text[: limit - 1] + "…"


def offscreen_importance(segments: Sequence[Segment]) -> int:
    """有台词的离场事件更值得记：2，有台词 +1。"""
    return OFFSCREEN_IMPORTANCE + (
        1 if any(isinstance(s, SpeechSegment) for s in segments) else 0
    )
