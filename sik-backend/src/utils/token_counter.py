"""Token 估算。

不引入 tiktoken（二进制依赖、模型差异大），用偏保守的启发式：
  - CJK 字符按 1 token / 字；
  - 其它字符按 4 字符 / token；
  - 每条消息 +4 开销（role、分隔符）。
估算偏大 5%~15%，对预算控制是安全方向。
"""

from __future__ import annotations

import re

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
_WS = re.compile(r"\s+")


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    other = len(_WS.sub(" ", text)) - cjk
    return int(cjk + max(0, other) / 4 + 0.999)


def estimate_messages_tokens(messages: list[dict]) -> int:
    total = 0
    for m in messages:
        total += estimate_tokens(str(m.get("content", ""))) + 4
    return total


def fit_within(text: str, max_tokens: int, ellipsis: str = "……") -> str:
    """按 token 预算硬截断（用于 L1 摘要等长文本的兜底）。"""
    if estimate_tokens(text) <= max_tokens:
        return text
    budget = max(1, max_tokens - estimate_tokens(ellipsis))
    out: list[str] = []
    used = 0
    for ch in text:
        cost = 1 if _CJK.match(ch) else 0.25
        if used + cost > budget:
            break
        out.append(ch)
        used += cost
    return "".join(out) + ellipsis