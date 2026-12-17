"""A 路：台词生成。只能给候选名单里的角色分配台词。"""

from __future__ import annotations

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.character import CharacterBrief
from src.core.schemas.llm_common import ChatMessage
from src.core.schemas.segment import SpeechSegment
from src.llm.prompt_loader import render
from src.llm.streaming import PartialCallback, complete_json
from src.utils.text_helper import parse_json_lenient


async def run(
    client: BaseLLMClient,
    *,
    candidates: list[CharacterBrief],
    ctx_text: str,
    core: str,
    scene: str,
    user_input: str,
    lore_text: str = "",
    on_partial: PartialCallback | None = None,
) -> list[SpeechSegment]:
    if not candidates:
        return []

    allowed = {c.char_id: c for c in candidates}
    user_prompt = render(
        "speech.j2",
        candidates=[{
            "char_id": c.char_id, "name": c.name, "identity": c.identity,
            "appearance": c.appearance,
            "speech_style": c.speech_style,
            "mood": c.mood, "holdings": "、".join(c.holdings[:6]),
        } for c in candidates],
        core=core, scene=scene, hot=ctx_text or "（无）", input=user_input,
        lore=lore_text,
    )
    content = await complete_json(
        client,
        [ChatMessage(role="user", content=user_prompt)],
        temperature=0.8, max_tokens=600, on_partial=on_partial,
    )
    data = parse_json_lenient(content)

    out: list[SpeechSegment] = []
    for raw in data.get("segments", [])[:3]:
        if raw.get("type", "speech") != "speech":
            continue
        cid = str(raw.get("char_id", ""))
        brief = allowed.get(cid)
        if brief is None:          # 越界：模型编了不在场的人，直接丢弃
            continue
        text = str(raw.get("text", "")).strip()
        if not text:
            continue
        out.append(SpeechSegment(
            char_id=cid, name=brief.name,
            action=(str(raw.get("action") or "").strip() or None),
            text=text[:400],
            duration=max(0, min(120, int(raw.get("duration", 1) or 1))),
            time_weight=float(raw.get("time_weight", 5) or 5),
        ))
    return out