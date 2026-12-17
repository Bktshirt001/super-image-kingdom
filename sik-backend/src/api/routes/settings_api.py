"""设置路由：模型配置的读写与连通性测试。

API Key 只写入、不回显：读接口返回打码后的 key（`sk-…abcd`），
更新时若提交空 key 或打码串，则保留已存的那把 key。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from src.api.deps import container
from src.core.di import Container
from src.core.schemas.llm_common import ChatMessage, LLMProfile
from src.llm.factory import LLMFactory
from src.llm.providers.mock_adapter import MockAdapter

router = APIRouter(prefix="/api/settings", tags=["settings"])


def mask_key(key: str | None) -> str:
    text = (key or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "****"
    return f"{text[:3]}****{text[-4:]}"


@router.get("/llm")
async def get_llm(c: Container = Depends(container)) -> dict:
    profile = await c.llm_profile()
    if profile is None:
        return {"configured": False, "profile": None, "mode": "demo", "has_key": False}
    data = profile.model_dump()
    has_key = bool(profile.api_key)
    data["api_key"] = mask_key(profile.api_key)
    return {"configured": has_key, "profile": data, "mode": "live" if has_key else "demo",
            "has_key": has_key}


@router.put("/llm")
async def put_llm(profile: LLMProfile, c: Container = Depends(container)) -> dict:
    existing = await c.llm_profile()
    incoming_key = (profile.api_key or "").strip()
    keep_old = (not incoming_key) or ("****" in incoming_key)
    if keep_old and existing is not None:
        profile.api_key = existing.api_key
    await c.save_llm_profile(profile)
    LLMFactory.reset()
    return {"ok": True, "mode": "live" if profile.api_key else "demo",
            "has_key": bool(profile.api_key), "api_key": mask_key(profile.api_key)}


@router.post("/llm/test")
async def test_llm(c: Container = Depends(container)) -> dict:
    profile = await c.llm_profile()
    client = LLMFactory.get(profile)
    try:
        result = await client.chat_completion(
            [ChatMessage(role="user", content="回复两个字：正常")],
            temperature=0.0, max_tokens=16,
        )
        return {
            "ok": not isinstance(client, MockAdapter),
            "provider": result.provider,
            "model": result.model,
            "reply": result.content[:80],
            "demo": isinstance(client, MockAdapter),
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "provider": getattr(client, "provider", ""), "error": str(exc)}


@router.get("/engine")
async def get_engine(c: Container = Depends(container)) -> dict:
    s = c.settings
    return {
        "hot_window_min": s.hot_window_min,
        "turn_token_budget": s.turn_token_budget,
        "queue_backend": s.task_queue_backend,
        "data_dir": str(s.data_dir),
        "db_path": str(s.db_file),
        "embedding_model": (getattr(s, "sik_embedding_model", "") or "").strip(),
    }
