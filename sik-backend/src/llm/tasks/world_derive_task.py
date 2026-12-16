"""世界观衍生：从本轮剧情提炼可落库的新设定（待人工确认，不直接改 md）。"""

from __future__ import annotations

from src.core.schemas.llm_common import ChatMessage
from src.core.schemas.world import WorldDerived
from src.llm.prompt_loader import render
from src.utils.text_helper import parse_json_lenient, short, similarity

WORLD_DERIVE_MAX = 2
TOPIC_MAX = 20
SUMMARY_MAX = 60
TAGS_MAX = 3
TAG_LEN = 12
DEDUP_SIMILARITY = 0.85


def _clamp_int(value, lo: int, hi: int, default: int) -> int:
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _clamp_float(value, lo: float, hi: float, default: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _tags_of(raw) -> list[str]:
    if isinstance(raw, str):
        raw = raw.replace("，", ",").split(",")
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        text = short(str(item or ""), TAG_LEN)
        if text and text not in out:
            out.append(text)
    return out[:TAGS_MAX]


def _is_duplicate(summary: str, known: list[str]) -> bool:
    for line in known:
        text = (line or "").strip()
        if not text:
            continue
        if summary == text or summary in text or similarity(summary, text) >= DEDUP_SIMILARITY:
            return True
    return False


async def run(
    client,
    *,
    transcript: str,
    core: str = "",
    known: list[str] | None = None,
    scene: str = "",
) -> list[WorldDerived]:
    """解析失败/非法输出一律返回空列表（绝不乱写世界书）。"""
    if not (transcript or "").strip():
        return []
    known_list = [str(k).strip() for k in (known or []) if str(k).strip()]
    known_text = "\n".join(f"- {short(k, 100)}" for k in known_list[:40]) or "（空）"
    prompt = render(
        "world_derive.j2",
        core=(core or "（无）")[:1200],
        known=known_text,
        scene=(scene or "").strip() or "（未指定场景）",
        transcript=transcript[:1200],
    )
    try:
        result = await client.chat_completion(
            [ChatMessage(role="user", content=prompt)],
            temperature=0.1,
            max_tokens=360,
            response_format="json_object",
        )
        data = parse_json_lenient(result.content)
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    raw = data.get("derived")
    if not isinstance(raw, list):
        return []

    out: list[WorldDerived] = []
    seen = list(known_list)
    for item in raw[:WORLD_DERIVE_MAX]:
        if not isinstance(item, dict):
            continue
        summary = short(str(item.get("summary") or "").strip(), SUMMARY_MAX)
        if not summary:
            continue
        if _is_duplicate(summary, seen):
            continue
        topic = short(str(item.get("parent_topic") or "").strip(), TOPIC_MAX) or summary[:TOPIC_MAX]
        try:
            derived = WorldDerived(
                wid="",
                parent_topic=topic,
                summary=summary,
                confidence=_clamp_float(item.get("confidence"), 0.0, 1.0, 0.5),
                importance=_clamp_int(item.get("importance"), 1, 5, 3),
                tags=_tags_of(item.get("tags")),
            )
        except Exception:
            continue
        out.append(derived)
        seen.append(summary)
    return out
