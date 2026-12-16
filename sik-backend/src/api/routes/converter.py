"""酒馆卡转换路由：上传 → 轮询任务 → 确认入库。

上传只解析、出预览；用户在预览里改过字段后，用 commit 把最终卡写进卡库。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, UploadFile
from pydantic import BaseModel

from src.api.deps import container
from src.core.di import Container

router = APIRouter(prefix="/api/converter", tags=["converter"])


class CommitIn(BaseModel):
    task_id: str
    world_id: str = "demo"
    edits: dict[str, Any] | None = None
    card: dict[str, Any] | None = None
    avatar_new: bool = False


@router.post("/upload")
async def upload(file: UploadFile, c: Container = Depends(container)) -> dict:
    data = await file.read()
    task = await c.converter.upload(file.filename or "", data)
    return {"ok": True, **task}


@router.get("/tasks/{task_id}")
async def task_status(task_id: str, c: Container = Depends(container)) -> dict:
    task = await c.converter.get_task(task_id)
    return {"ok": True, **task}


@router.post("/commit")
async def commit(body: CommitIn, c: Container = Depends(container)) -> dict:
    edits = body.card if body.card is not None else body.edits
    card = await c.converter.commit(body.task_id, world_id=body.world_id,
                                    edits=edits, avatar_new=body.avatar_new)
    return {"ok": True, "card": card, "duplicate": bool(card.get("duplicate"))}
