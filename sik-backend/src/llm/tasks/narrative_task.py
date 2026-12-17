"""B 路：旁白生成。只产出 narrative 片段。"""

from __future__ import annotations

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.character import CharacterBrief
from src.core.schemas.common import StoryTime
from src.core.schemas.llm_common import ChatMessage
from src.core.schemas.segment import NarrativeSegment
from src.llm.prompt_loader import render
from src.llm.streaming import PartialCallback, complete_json
from src.utils.text_helper import parse_json_lenient, strip_quotes


async def run(
    client: BaseLLMClient,
    *,
    ctx_text: str,
    core: str,
    scene: str,
    story_time: StoryTime,
    user_input: str,
    passive: list[CharacterBrief] | None = None,
    lore_text: str = "",
    on_partial: PartialCallback | None = None,
) -> list[NarrativeSegment]:
    user_prompt = render(
        "narrative.j2",
        core=core, time=story_time.label(), period=story_time.period(),
        scene=scene, hot=ctx_text or "（无）", input=user_input,
        passive=[{
            "name": p.name, "identity": p.identity, "appearance": p.appearance,
            "mood": p.mood, "holdings": "、".join(p.holdings[:6]),
        } for p in (passive or [])],
        lore=lore_text,
    )
    content = await complete_json(
        client,
        [ChatMessage(role="user", content=user_prompt)],
        temperature=0.85, max_tokens=700, on_partial=on_partial,
    )
    data = parse_json_lenient(content)

    out: list[NarrativeSegment] = []
    for raw in data.get("segments", [])[:4]:
        if raw.get("type", "narrative") != "narrative":
            continue
        content = strip_quotes(str(raw.get("content", "")).strip()) or str(raw.get("content", "")).strip()
        if not content:
            continue
        out.append(NarrativeSegment(
            content=content[:600],
            duration=max(0, min(1440, int(raw.get("duration", 2) or 2))),
            time_weight=float(raw.get("time_weight", 5) or 5),
        ))
    return out
