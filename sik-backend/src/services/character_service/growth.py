"""角色成长：把轮末抽取到的变化按规则写回角色状态（纯函数，无 IO）。

规则：
- relation_score 每次最多 ±1，整体钳在 [-2, 2]
- mood 取 2–6 字的情绪词（这里只做长度限制与空值回退）
- holdings 是字符串列表，去重、先删后加、最多保留 8 件，单件最多 20 字
"""

from __future__ import annotations

from src.core.schemas.character import CharacterState, CharacterUpdate

RELATION_MIN = -2
RELATION_MAX = 2
DELTA_MAX = 1
MOOD_MAX = 12
HOLDINGS_MAX = 8
HOLDING_MAX = 20


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def apply_character_update(state: CharacterState, update: CharacterUpdate) -> CharacterState:
    delta = _clamp(int(update.relation_delta or 0), -DELTA_MAX, DELTA_MAX)
    relation = _clamp(state.relation_score + delta, RELATION_MIN, RELATION_MAX)
    mood = (update.mood or "").strip()[:MOOD_MAX] or state.mood

    removed = {h.strip() for h in update.holdings_remove if h and h.strip()}
    holdings = [h for h in state.holdings if h not in removed]
    for item in update.holdings_add:
        name = (item or "").strip()[:HOLDING_MAX]
        if name and name not in holdings:
            holdings.append(name)
    holdings = holdings[:HOLDINGS_MAX]

    return state.model_copy(update={
        "relation_score": relation,
        "mood": mood,
        "holdings": holdings,
    })


def is_changed(before: CharacterState, after: CharacterState) -> bool:
    return (
        before.relation_score != after.relation_score
        or before.mood != after.mood
        or before.holdings != after.holdings
    )


def update_summary(before: CharacterState, after: CharacterState) -> dict:
    return {
        "char_id": after.char_id,
        "name": after.name or after.char_id,
        "relation_score": after.relation_score,
        "relation_delta": after.relation_score - before.relation_score,
        "mood": after.mood,
        "holdings": after.holdings,
    }
