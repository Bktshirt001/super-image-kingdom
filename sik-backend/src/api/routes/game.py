"""游戏主流程路由：提交一轮 → 生成 → 广播。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from src.api.deps import container
from src.api.ws import manager
from src.core.di import Container
from src.core.exceptions import E_SESSION_NOT_FOUND, NotFoundError

router = APIRouter(prefix="/api/sessions", tags=["game"])


class TurnIn(BaseModel):
    input: str = Field(min_length=1, max_length=2000)
    scene: str = Field(default="边境小镇的酒馆大堂", max_length=120)
    # player：玩家主导，一轮即停（默认）；auto：在硬上限内自动链式推进
    mode: Literal["player", "auto"] = "player"


class TickIn(BaseModel):
    # 跳过多少剧情分钟；不填就是默认的 2 小时
    minutes: int | None = Field(default=None, ge=1, le=10080)
    scene: str = Field(default="边境小镇的酒馆大堂", max_length=120)


@router.post("/{session_id}/turn")
async def submit_turn(session_id: str, body: TurnIn, c: Container = Depends(container)) -> dict:
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")

    profile = await c.llm_profile()
    await c.session_repo.update(session_id, state="running")
    await manager.broadcast(session_id, {"type": "turn_start", "input": body.input})

    async def emit(event: dict) -> None:
        await manager.broadcast(session_id, event)

    try:
        result = await c.narrative.produce_turn(
            session_id, body.input, scene=body.scene, profile=profile,
            branch_id=session["branch_id"], mode=body.mode, on_event=emit,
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

    async def emit(event: dict) -> None:
        await manager.broadcast(session_id, event)

    try:
        result = await c.narrative.produce_tick(
            session_id, minutes=body.minutes, scene=body.scene, profile=profile,
            branch_id=session["branch_id"], on_event=emit,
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