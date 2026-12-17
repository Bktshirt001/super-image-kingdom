"""语义召回的纯函数：余弦相似度与排序。"""

from __future__ import annotations

import math

# 低于该分数不算相关（不同 embedding 模型的分布不同；宁缺毋滥）
SEMANTIC_MIN_SCORE = 0.30


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


def rank_semantic(items: list[tuple[str, list[float]]], query: list[float], *,
                  limit: int = 6, min_score: float = SEMANTIC_MIN_SCORE) -> list[tuple[str, float]]:
    scored: list[tuple[str, float]] = []
    for key, vec in items:
        score = cosine(vec, query)
        if score >= min_score:
            scored.append((key, score))
    scored.sort(key=lambda pair: (-pair[1], pair[0]))
    return scored[:max(1, limit)]
