"""角色成长抽取：一轮剧情 → 每个角色关系/情绪/持有物的变化。"""

from __future__ import annotations

from src.core.schemas.character import CharacterUpdate
from src.core.schemas.llm_common import ChatMessage
from src.llm.prompt_loader import render
from src.utils.text_helper import parse_json_lenient

CHAR_UPDATE_MAX = 8


async def run(client, *, transcript: str, participants: list[dict]) -> list[CharacterUpdate]:
    """从本轮剧情里抽出角色成长；没有变化或解析失败时返回空列表。"""
    if not transcript.strip() or not participants:
        return []

    lines = []
    for p in participants[:CHAR_UPDATE_MAX]:
        holdings = "、".join(p.get("holdings") or []) or "（无）"
        lines.append(
            f"- char_id={p.get('char_id')} name={p.get('name')} "
            f"relation_score={p.get('relation_score', 0)} "
            f"mood={p.get('mood', '未知')} holdings={holdings}"
        )
    prompt = render(
        "character_update.j2",
        participants="\n".join(lines),
        transcript=transcript,
    )
    result = await client.chat_completion(
        [ChatMessage(role="user", content=prompt)],
        temperature=0.2,
        max_tokens=400,
        response_format="json_object",
    )
    data = parse_json_lenient(result.content)
    if not isinstance(data, dict):
        return []

    allowed = {p.get("char_id") for p in participants if p.get("char_id")}
    updates: list[CharacterUpdate] = []
    seen: set[str] = set()
    for item in (data.get("updates") or [])[:CHAR_UPDATE_MAX]:
        if not isinstance(item, dict):
            continue
        char_id = item.get("char_id")
        if char_id not in allowed or char_id in seen:
            continue
        try:
            update = CharacterUpdate.model_validate(item)
        except Exception:
            continue
        seen.add(char_id)
        updates.append(update)
    return updates
