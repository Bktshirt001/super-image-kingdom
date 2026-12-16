"""快照与回溯路由：查看节点快照、分叉出新存档、回退（重写）。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from src.api.deps import container
from src.core.di import Container

router = APIRouter(prefix="/api", tags=["snapshot"])


class ForkIn(BaseModel):
    title: str | None = Field(default=None, max_length=60)


class RewindIn(BaseModel):
    mode: Literal["view", "replay", "fork"] = "replay"


@router.get("/sessions/{session_id}/snapshots")
async def list_snapshots(
    session_id: str,
    limit: int = Query(default=200, ge=1, le=1000),
    c: Container = Depends(container),
) -> dict:
    items = await c.snapshots.list_for_session(session_id, limit=limit)
    return {"ok": True, "items": items}


@router.get("/snapshots/{node_id}")
async def get_snapshot(node_id: str, c: Container = Depends(container)) -> dict:
    snap = await c.snapshots.get(node_id)
    return {"ok": True, "snapshot": snap.model_dump(mode="json")}


@router.post("/snapshots/{node_id}/fork")
async def fork(node_id: str, body: ForkIn, c: Container = Depends(container)) -> dict:
    result = await c.snapshots.fork(node_id, title=body.title)
    return {"ok": True, **result}


@router.post("/snapshots/{node_id}/rewind")
async def rewind(node_id: str, body: RewindIn, c: Container = Depends(container)) -> dict:
    jump = await c.snapshots.rewind(node_id, mode=body.mode)
    return {"ok": True, **jump.model_dump(mode="json")}
