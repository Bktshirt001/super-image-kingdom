"""实体语义去重：让模型判断本轮新提及里，哪些其实是已有角色的别名/误写/外号。"""

from __future__ import annotations

from src.core.schemas.character import Mention
from src.core.schemas.llm_common import ChatMessage
from src.llm.prompt_loader import render
from src.utils.text_helper import parse_json_lenient, short

MATCH_MAX = 4
KNOWN_MAX = 20
NAME_MAX = 20


def _known_lines(known: list[dict]) -> str:
    lines: list[str] = []
    for item in known:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        bits: list[str] = []
        for label, key in (("身份", "identity"), ("外貌", "appearance"), ("性格", "personality")):
            value = str(item.get(key) or "").strip()
            if value and value != "未知":
                bits.append(f"{label}：{short(value, 30)}")
        suffix = f"（{'；'.join(bits)}）" if bits else ""
        lines.append(f"- {short(name, NAME_MAX)}{suffix}")
        if len(lines) >= KNOWN_MAX:
            break
    return "\n".join(lines) or "（空）"


def _mention_lines(mentions: list[Mention]) -> str:
    lines: list[str] = []
    for mention in mentions[:MATCH_MAX]:
        bits: list[str] = []
        for label, value in (
            ("身份", mention.identity),
            ("外貌", mention.appearance),
            ("性格", mention.personality),
        ):
            value = (value or "").strip()
            if value and value != "未知":
                bits.append(f"{label}：{short(value, 20)}")
        suffix = f"（{'；'.join(bits)}）" if bits else ""
        lines.append(f"- {short(mention.name, NAME_MAX)}{suffix}")
    return "\n".join(lines) or "（空）"


async def run(client, *, mentions: list[Mention], known: list[dict]) -> list[str]:
    """返回判定为「已存在」的新提及名字（调用方据此跳过建档）。失败一律返回空列表。"""
    if not mentions or not known:
        return []
    known_text = _known_lines(known)
    if known_text == "（空）":
        return []
    prompt = render(
        "entity_match.j2",
        known=known_text,
        mentions=_mention_lines(mentions),
    )
    try:
        result = await client.chat_completion(
            [ChatMessage(role="user", content=prompt)],
            temperature=0.0,
            max_tokens=200,
            response_format="json_object",
        )
        data = parse_json_lenient(result.content)
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    raw = data.get("matches")
    if not isinstance(raw, list):
        return []

    mention_names = {m.name for m in mentions if m.name}
    known_names = {
        str(item.get("name") or "").strip()
        for item in known if isinstance(item, dict)
    }
    known_names.discard("")
    matched: list[str] = []
    for item in raw[:MATCH_MAX]:
        if not isinstance(item, dict):
            continue
        mention = str(item.get("mention") or "").strip()
        existing = str(item.get("existing") or "").strip()
        if mention in mention_names and existing in known_names and mention not in matched:
            matched.append(mention)
    return matched
