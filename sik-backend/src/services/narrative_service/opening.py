"""开场白：新建会话时把角色卡自己的 first_mes 发成开场片段。"""

from __future__ import annotations

from src.core.schemas.segment import SpeechSegment
from src.core.schemas.sik import SikCard

OPENING_MAX_SEGMENTS = 4
OPENING_CHUNK_CHARS = 400


def build_opening_segments(
    cards: list[SikCard],
    *,
    max_segments: int = OPENING_MAX_SEGMENTS,
    chunk_chars: int = OPENING_CHUNK_CHARS,
) -> list[SpeechSegment]:
    """每张卡按顺序发自己的开场白（空的开场白跳过，过长按 400 字切段）。"""
    out: list[SpeechSegment] = []
    for card in cards:
        text = str(card.opening.first_mes or "").strip()
        if not text:
            continue
        avatar = f"/api/sik/{card.meta.card_id}/avatar" if card.assets.avatar else None
        for start in range(0, len(text), chunk_chars):
            chunk = text[start:start + chunk_chars].strip()
            if not chunk:
                continue
            out.append(SpeechSegment(
                char_id=card.meta.card_id,
                name=card.meta.name,
                avatar_ref=avatar,
                action=None,
                text=chunk,
                duration=0,
                time_weight=0.0,
            ))
            if len(out) >= max_segments:
                return out
    return out
