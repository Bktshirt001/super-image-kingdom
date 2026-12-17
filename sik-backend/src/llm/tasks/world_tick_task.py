"""世界自主运转任务：一个区域在「时间流逝」里发生的小场景。

返回的片段 duration 恒为 0——时间已经由 tick 整体推进，片段本身不参与时钟。
"""

from __future__ import annotations

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.character import CharacterBrief
from src.core.schemas.common import StoryTime
from src.core.schemas.llm_common import ChatMessage
from src.core.schemas.segment import NarrativeSegment, Segment, SpeechSegment
from src.llm.prompt_loader import render
from src.llm.streaming import PartialCallback, complete_json
from src.utils.text_helper import parse_json_lenient, strip_quotes

MAX_TICK_SEGMENTS = 6
NARRATIVE_MAX = 600
SPEECH_MAX = 400
ACTION_MAX = 200


async def run(
    client: BaseLLMClient,
    *,
    area_id: str,
    area_name: str,
    scene: str,
    story_time: StoryTime,
    elapsed_min: int,
    core: str,
    ctx_text: str,
    briefs: list[CharacterBrief],
    audible: bool = True,
    lore_text: str = "",
    on_partial: PartialCallback | None = None,
) -> list[Segment]:
    user_prompt = render(
        "world_tick.j2",
        area_id=area_id,
        area_name=area_name,
        scene=scene or "（未指定场景）",
        time=story_time.label(),
        period=story_time.period(),
        elapsed_min=elapsed_min,
        core=core or "（暂无）",
        hot=ctx_text or "（无）",
        briefs=[
            {
                "char_id": b.char_id,
                "name": b.name,
                "identity": b.identity,
                "appearance": b.appearance,
                "speech_style": b.speech_style,
                "mood": b.mood,
                "holdings": "、".join(b.holdings[:6]),
            }
            for b in briefs
        ],
        audible=audible,
        lore=lore_text,
    )
    content = await complete_json(
        client,
        [ChatMessage(role="user", content=user_prompt)],
        temperature=0.85, max_tokens=700, on_partial=on_partial,
    )
    data = parse_json_lenient(content)

    allowed = {b.char_id: b for b in briefs}
    out: list[Segment] = []
    for raw in data.get("segments", [])[:MAX_TICK_SEGMENTS]:
        kind = raw.get("type", "narrative")
        if kind == "speech":
            char_id = str(raw.get("char_id", "")).strip()
            brief = allowed.get(char_id)
            if brief is None:
                continue
            text = str(raw.get("text", "")).strip()
            if not text:
                continue
            action = str(raw.get("action", "")).strip()[:ACTION_MAX]
            out.append(SpeechSegment(
                char_id=char_id,
                name=brief.name,
                action=action,
                text=text[:SPEECH_MAX],
                duration=0,
                time_weight=float(raw.get("time_weight", 5) or 5),
            ))
            continue
        if kind != "narrative":
            continue
        raw_content = str(raw.get("content", "")).strip()
        content = strip_quotes(raw_content) or raw_content
        if not content:
            continue
        out.append(NarrativeSegment(
            content=content[:NARRATIVE_MAX],
            duration=0,
            time_weight=float(raw.get("time_weight", 5) or 5),
        ))
    return out
