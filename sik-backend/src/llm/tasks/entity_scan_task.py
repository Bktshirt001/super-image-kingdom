"""实体扫描：本轮剧情里新出现的有名人物 → Mention（自动建档的原料）。"""

from __future__ import annotations

from src.core.schemas.character import Mention
from src.core.schemas.llm_common import ChatMessage
from src.llm.prompt_loader import render
from src.services.character_service.mentions import NAME_MAX, dedupe_mentions
from src.utils.text_helper import parse_json_lenient, short

ENTITY_SCAN_MAX = 4


async def run(client, *, transcript: str, known_names: list[str]) -> list[Mention]:
    """从剧情里抽新人物；解析失败/非法输出一律返回空列表（绝不乱建档）。"""
    if not transcript.strip():
        return []
    known_text = "\n".join(
        f"- {short(n, NAME_MAX)}" for n in known_names[:60] if n
    ) or "（空）"
    prompt = render(
        "entity_scan.j2",
        known_names=known_text,
        transcript=transcript[:1600],
    )
    try:
        result = await client.chat_completion(
            [ChatMessage(role="user", content=prompt)],
            temperature=0.1,
            max_tokens=380,
            response_format="json_object",
        )
        data = parse_json_lenient(result.content)
    except Exception:
        return []
    if not isinstance(data, dict):
        return []

    mentions: list[Mention] = []
    raw = data.get("mentions")
    if not isinstance(raw, list):
        return []
    for item in raw[:ENTITY_SCAN_MAX]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()[:NAME_MAX]
        if not name:
            continue
        tier = str(item.get("tier_hint") or "extra")
        if tier not in ("supporting", "extra"):
            tier = "extra"
        details_raw = item.get("details")
        details = (
            [short(str(d), 40) for d in details_raw[:3] if str(d).strip()]
            if isinstance(details_raw, list) else []
        )
        try:
            mention = Mention(
                name=name,
                identity=short(str(item.get("identity") or ""), 20),
                appearance=short(str(item.get("appearance") or ""), 30),
                personality=short(str(item.get("personality") or ""), 30),
                speech_style=short(str(item.get("speech_style") or ""), 20),
                tier_hint=tier,
                details=details,
                sample=short(str(item.get("sample") or ""), 60),
            )
        except Exception:
            continue
        mentions.append(mention)

    fresh, _ = dedupe_mentions(mentions, known_names)
    return fresh
