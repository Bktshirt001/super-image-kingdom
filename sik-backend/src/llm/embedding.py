"""OpenAI 兼容的 embeddings 客户端。

可选功能：未配置 `SIK_EMBEDDING_MODEL`、模型是演示模型、网络失败、接口返回 404
（例如 DeepSeek 没有 /embeddings）时**一律返回 None**，调用方静默回落 FTS5/LIKE。
"""

from __future__ import annotations

import hashlib
import time

import httpx

from src.core.settings import settings

EMBED_TIMEOUT_S = 20.0
EMBED_CONNECT_TIMEOUT_S = 3.0
EMBED_BATCH = 32
EMBED_TEXT_MAX = 800
# 失败熔断：同一个端点失败后 120 秒内直接回落，不反复拖慢每轮剧情
UNAVAILABLE_COOLDOWN_S = 120.0
_fail_until = 0.0
_fail_key: tuple[str, str, str] | None = None


def reset_breaker() -> None:
    """测试与配置变更后可手动清掉熔断状态。"""
    global _fail_until, _fail_key
    _fail_until = 0.0
    _fail_key = None


def embedding_model() -> str:
    return (getattr(settings, "sik_embedding_model", "") or "").strip()


def content_hash(text: str) -> str:
    """缓存失效用：文本变了就重算向量。"""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def resolve_endpoint(client=None) -> tuple[str, str, str] | None:
    """返回 (base_url, api_key, model)；不可用时返回 None。"""
    model = embedding_model()
    if not model:
        return None
    base_url = (getattr(settings, "sik_embedding_base_url", "") or "").strip()
    api_key = (getattr(settings, "sik_embedding_api_key", "") or "").strip()
    if not base_url:
        provider = getattr(client, "provider", "") if client is not None else ""
        if client is None or provider == "mock":
            return None
        base_url = (getattr(client, "base_url", "") or "").strip()
    if not base_url:
        return None
    if not api_key:
        api_key = (getattr(client, "api_key", "") or "").strip()
    if not api_key and "127.0.0.1" not in base_url and "localhost" not in base_url:
        return None
    return base_url.rstrip("/"), api_key, model


async def embed_texts(texts: list[str], *, client=None,
                      transport: httpx.AsyncBaseTransport | None = None) -> list[list[float]] | None:
    """批量向量化；任何异常/配置缺失都返回 None，绝不打断剧情回合。"""
    global _fail_until, _fail_key
    cfg = resolve_endpoint(client)
    if cfg is None or not texts:
        return None
    if _fail_key == cfg and time.monotonic() < _fail_until:
        return None
    cleaned = [(t or "").strip()[:EMBED_TEXT_MAX] for t in texts]
    if any(not t for t in cleaned):
        return None
    base_url, api_key, model = cfg
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    out: list[list[float] | None] = [None] * len(cleaned)

    def _mark_failure() -> None:
        global _fail_until, _fail_key
        _fail_key = cfg
        _fail_until = time.monotonic() + UNAVAILABLE_COOLDOWN_S

    try:
        timeout = httpx.Timeout(EMBED_TIMEOUT_S, connect=EMBED_CONNECT_TIMEOUT_S)
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as http:
            for start in range(0, len(cleaned), EMBED_BATCH):
                batch = cleaned[start:start + EMBED_BATCH]
                resp = await http.post(
                    f"{base_url}/embeddings",
                    headers=headers,
                    json={"model": model, "input": batch},
                )
                resp.raise_for_status()
                data = resp.json()
                rows = data.get("data")
                if not isinstance(rows, list) or len(rows) != len(batch):
                    _mark_failure()
                    return None
                for row in rows:
                    try:
                        idx = int(row.get("index", 0))
                        vec = row.get("embedding")
                        if not (0 <= idx < len(batch)):
                            _mark_failure()
                            return None
                        if not isinstance(vec, list) or not vec:
                            _mark_failure()
                            return None
                        out[start + idx] = [float(x) for x in vec]
                    except Exception:  # noqa: BLE001 - 坏响应整体放弃
                        _mark_failure()
                        return None
        if any(v is None for v in out):
            _mark_failure()
            return None
        _fail_key = None
        _fail_until = 0.0
        return [v for v in out if v is not None]
    except Exception:  # noqa: BLE001 - 可选功能失败即回落
        _mark_failure()
        return None
