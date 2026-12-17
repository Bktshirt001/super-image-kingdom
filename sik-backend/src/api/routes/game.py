"""游戏主流程路由：提交一轮 → 生成 → 广播。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from src.api.deps import container
from src.api.ws import manager
from src.core.di import Container
from src.core.exceptions import E_SESSION_NOT_FOUND, NotFoundError
from src.services.narrative_service import cancel as turn_cancel

router = APIRouter(prefix="/api/sessions", tags=["game"])


class TurnIn(BaseModel):
    input: str = Field(min_length=1, max_length=2000)
    # 不传就用这个世界的默认场景（world.json 的 default_scene）
    scene: str | None = Field(default=None, max_length=120)
    # player：玩家主导，一轮即停（默认）；auto：在硬上限内自动链式推进
    mode: Literal["player", "auto"] = "player"


class TickIn(BaseModel):
    # 跳过多少剧情分钟；不填就是默认的 2 小时
    minutes: int | None = Field(default=None, ge=1, le=10080)
    scene: str | None = Field(default=None, max_length=120)
    # 这次 tick 最多演算几个区域（不填用默认上限 4，最多 8）
    max_areas: int | None = Field(default=None, ge=1, le=8)


class SuggestIn(BaseModel):
    scene: str | None = Field(default=None, max_length=120)


@router.post("/{session_id}/suggestions")
async def suggest_replies(
    session_id: str,
    body: SuggestIn | None = None,
    c: Container = Depends(container),
) -> dict:
    """给玩家三条下一步可选行动建议（只读上下文，不写状态，失败返回空列表）。"""
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
    profile = await c.llm_profile()
    scene = body.scene if body and body.scene else ""
    items = await c.narrative.suggest_replies(
        session_id, scene=scene, profile=profile, branch_id=session["branch_id"],
    )
    return {"ok": True, "items": items}


@router.post("/{session_id}/turn")
async def submit_turn(session_id: str, body: TurnIn, c: Container = Depends(container)) -> dict:
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")

    profile = await c.llm_profile()
    await c.session_repo.update(session_id, state="running")
    await manager.broadcast(session_id, {"type": "turn_start", "input": body.input})
    cancel_event = turn_cancel.begin(session_id)

    async def emit(event: dict) -> None:
        await manager.broadcast(session_id, event)

    try:
        try:
            result = await c.narrative.produce_turn(
                session_id, body.input, scene=body.scene or "", profile=profile,
                branch_id=session["branch_id"], mode=body.mode, on_event=emit,
                cancel_event=cancel_event,
            )
        except Exception as exc:
            await c.session_repo.update(session_id, state="idle")
            await manager.broadcast(session_id, {"type": "error", "message": str(exc)})
            raise

        for offset, seg in enumerate(result["segments"]):
            await manager.broadcast(session_id, {
                "type": "segment",
                "seq": result["seq_from"] + offset,
                "segment": seg,
            })
        await manager.broadcast(session_id, {
            "type": "status",
            "signal": result.get("signal", "stop"),
            "chain_count": result.get("chain_count", 0),
            "total_duration": result.get("total_duration", 0),
            "hit_hard_limit": result.get("hit_hard_limit", False),
        })
        await manager.broadcast(session_id, {
            "type": "turn_end",
            "story_time": result["story_time"],
            "node_id": result["node_id"],
        })
        return result
    finally:
        turn_cancel.end(session_id, cancel_event)


@router.post("/{session_id}/cancel")
async def cancel_generation(session_id: str, c: Container = Depends(container)) -> dict:
    """让这个会话正在跑的生成（玩家轮 / tick / 自动链）尽快停下。"""
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
    return {"ok": True, "cancelled": turn_cancel.cancel(session_id)}


@router.post("/{session_id}/tick")
async def advance_time(session_id: str, body: TickIn, c: Container = Depends(container)) -> dict:
    """玩家不说话：世界照常往前走（跳过一段剧情时间）。

    听得见的区域会生成剧情片段；听不见的区域写进事件记忆，之后可以被「听说过」。
    """
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")

    profile = await c.llm_profile()
    await c.session_repo.update(session_id, state="running")
    await manager.broadcast(session_id, {"type": "turn_start", "input": "（时间流逝）"})
    cancel_event = turn_cancel.begin(session_id)

    async def emit(event: dict) -> None:
        await manager.broadcast(session_id, event)

    try:
        try:
            result = await c.narrative.produce_tick(
                session_id, minutes=body.minutes, scene=body.scene or "", profile=profile,
                branch_id=session["branch_id"], on_event=emit,
                max_areas=body.max_areas, cancel_event=cancel_event,
            )
        except Exception as exc:
            await c.session_repo.update(session_id, state="idle")
            await manager.broadcast(session_id, {"type": "error", "message": str(exc)})
            raise

        for offset, seg in enumerate(result["segments"]):
            await manager.broadcast(session_id, {
                "type": "segment",
                "seq": result["seq_from"] + offset,
                "segment": seg,
            })
        await manager.broadcast(session_id, {
            "type": "turn_end",
            "story_time": result["story_time"],
            "node_id": result["node_id"],
            "tick": result.get("tick"),
        })
        return result
    finally:
        turn_cancel.end(session_id, cancel_event)