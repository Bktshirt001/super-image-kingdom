"""设置路由：模型配置的读写与连通性测试。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from src.api.deps import container
from src.core.di import Container
from src.core.schemas.llm_common import ChatMessage, LLMProfile
from src.llm.factory import LLMFactory
from src.llm.providers.mock_adapter import MockAdapter

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("/llm")
async def get_llm(c: Container = Depends(container)) -> dict:
    profile = await c.llm_profile()
    if profile is None:
        return {"configured": False, "profile": None, "mode": "demo"}
    return {"configured": bool(profile.api_key), "profile": profile.model_dump(), "mode": "live"}


@router.put("/llm")
async def put_llm(profile: LLMProfile, c: Container = Depends(container)) -> dict:
    await c.save_llm_profile(profile)
    LLMFactory.reset()
    return {"ok": True, "mode": "live" if profile.api_key else "demo"}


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
    }