"""实体自动建档的纯函数：名单去重（0.85 相似度 + 别名包含）。"""

from __future__ import annotations

from src.core.schemas.character import Mention
from src.utils.text_helper import similarity

DUPLICATE_SIMILARITY = 0.85
NAME_MAX = 20


def normalize_name(name: str) -> str:
    """去掉空白与首尾装饰符：'格里姆 · 灰狼' 与 '格里姆·灰狼' 视为同名。"""
    return "".join((name or "").split()).strip("·•.。 ")


def is_duplicate_name(name: str, known_names: list[str],
                      threshold: float = DUPLICATE_SIMILARITY) -> bool:
    """是否与已知名单里某人重复：同名、省略前缀（霍格 ⊂ 老霍格），或相似度 ≥ 阈值。"""
    cand = normalize_name(name)
    if not cand:
        return True
    for raw in known_names:
        existing = normalize_name(raw)
        if not existing:
            continue
        if cand == existing:
            return True
        shorter, longer = (cand, existing) if len(cand) <= len(existing) else (existing, cand)
        if len(shorter) >= 2 and shorter in longer:
            return True
        if similarity(cand, existing) >= threshold:
            return True
    return False


def dedupe_mentions(mentions: list[Mention], known_names: list[str],
                    threshold: float = DUPLICATE_SIMILARITY) -> tuple[list[Mention], list[Mention]]:
    """返回 (需要建档的新人物, 被去重掉的提及)；同批里重复的也去掉。"""
    fresh: list[Mention] = []
    skipped: list[Mention] = []
    seen = [n for n in known_names if n]
    for mention in mentions:
        if is_duplicate_name(mention.name, seen, threshold):
            skipped.append(mention)
            continue
        fresh.append(mention)
        seen.append(mention.name)
    return fresh, skipped
