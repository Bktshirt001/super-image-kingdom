"""记忆摘要任务：把一段剧情压缩成一条事件记忆（长跃迁硬重置用）。"""

from __future__ import annotations

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.llm_common import ChatMessage
from src.core.schemas.memory import EventMemory
from src.llm.prompt_loader import render
from src.utils.text_helper import parse_json_lenient


async def run(
    client: BaseLLMClient,
    *,
    session_id: str,
    branch_id: str,
    story_min: int,
    transcript: str,
    participants: list[str] | None = None,
) -> EventMemory | None:
    """成功返回一条 EventMemory；摘要失败返回 None——调用方据此「宁可不重置」。"""
    if not transcript.strip():
        return None
    prompt = render(
        "event_summarize.j2",
        transcript=transcript,
        participants="、".join(participants or []) or "（未标注）",
    )
    result = await client.chat_completion(
        [ChatMessage(role="user", content=prompt)],
        temperature=0.3, max_tokens=300, response_format="json_object",
    )
    data = parse_json_lenient(result.content)
    summary = str(data.get("summary", "")).strip()
    if not summary:
        return None
    tags = [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()][:5]
    return EventMemory(
        event_id="",
        session_id=session_id,
        branch_id=branch_id,
        time_mark=story_min,
        participants=list(participants or []),
        summary=summary[:300],
        importance=max(0, min(5, int(data.get("importance", 3) or 3))),
        tags=tags,
        memory_level="L2",
    )
