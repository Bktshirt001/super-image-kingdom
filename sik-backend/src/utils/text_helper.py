"""文本工具：相似度、关键词命中、去台词化、规范化 JSON。"""

from __future__ import annotations

import hashlib
import json
import re
from difflib import SequenceMatcher
from typing import Any

_SENT_SPLIT = re.compile(r"[，。！？；：、…\s]+")
_QUOTED = re.compile(r"[“\"『「](.+?)[”\"』」]")
_SPEECH_VERB = re.compile(r"(说道|问道|答道|笑道|喊道|低声道|开口|接着说)")


def similarity(a: str, b: str) -> float:
    """0~1，用于循环检测与去重。短文本对长度差异很敏感，故先归一化空白。"""
    a = (a or "").strip()
    b = (b or "").strip()
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def keyword_hits(text: str, keywords: list[str]) -> int:
    if not text or not keywords:
        return 0
    return sum(1 for k in keywords if k and k in text)


def tokens_of(text: str) -> set[str]:
    return {t for t in _SENT_SPLIT.split(text or "") if len(t) >= 2}


def overlap_ratio(query: str, text: str) -> float:
    q = tokens_of(query)
    if not q:
        return 0.0
    t = tokens_of(text)
    if not t:
        return 0.0
    return len(q & t) / len(q)


def strip_quotes(text: str) -> str:
    """把旁白里混入的直接引语去掉，保留叙述骨架。"""
    return _QUOTED.sub("", text).strip()


def has_speech_hint(text: str) -> bool:
    return bool(_QUOTED.search(text) or _SPEECH_VERB.search(text))


def short(text: str, limit: int) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint(obj: Any) -> str:
    return "sha256:" + sha256_hex(canonical_json(obj))


def parse_json_lenient(text: str) -> dict:
    """剥离 Markdown 围栏与解释文字后再解析。"""
    from src.core.exceptions import E_LLM_FORMAT, AppError

    text = (text or "").strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {"data": data}
    except json.JSONDecodeError:
        pass

    fenced = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fenced:
        try:
            return json.loads(fenced.group(1))
        except json.JSONDecodeError:
            pass

    brace = re.search(r"\{.*\}", text, re.S)
    if brace:
        try:
            return json.loads(brace.group(0))
        except json.JSONDecodeError:
            pass

    raise AppError(E_LLM_FORMAT, "模型输出不是合法 JSON")


def new_id(prefix: str) -> str:
    import uuid

    return f"{prefix}_{uuid.uuid4().hex[:12]}"