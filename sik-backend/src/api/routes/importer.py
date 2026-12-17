"""ZIP 导入路由：一个 zip 导入世界观（md + world.json）与角色卡。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field

from src.api.deps import container
from src.core.di import Container
from src.core.exceptions import E_TOO_LARGE, AppError

router = APIRouter(prefix="/api/import", tags=["importer"])

MAX_UPLOAD_BYTES = 64 * 1024 * 1024


class ImportCommitIn(BaseModel):
    task_id: str = Field(min_length=1, max_length=64)
    world_id: str | None = Field(default=None, max_length=40)
    target_world: str | None = Field(default=None, max_length=40)
    overwrite: bool = False


@router.post("/zip")
async def import_zip(
    file: UploadFile = File(...),
    world_id: str | None = Form(default=None),
    target_world: str | None = Form(default=None),
    overwrite: bool = Form(default=False),
    c: Container = Depends(container),
) -> dict:
    """解包导入：世界包（含 .md 或 world.json）或角色卡包（.sik/.png/.json/.charx）。

    - `world_id`：世界包的新世界 id（缺省按包内 world.json / 顶层文件夹名 / zip 文件名推导）
    - `target_world`：角色卡包导入到的世界 id（缺省 demo）
    - `overwrite`：世界包同名世界已存在时是否覆盖
    """
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise AppError(E_TOO_LARGE, "zip 压缩包超过 64MB")
    result = await c.importer.import_zip(
        file.filename or "package.zip",
        data,
        world_id=world_id,
        target_world=target_world,
        overwrite=overwrite,
    )
    return {"ok": True, **result}


@router.post("/zip/preview")
async def preview_zip(
    file: UploadFile = File(...),
    world_id: str | None = Form(default=None),
    target_world: str | None = Form(default=None),
    overwrite: bool = Form(default=False),
    c: Container = Depends(container),
) -> dict:
    """上传 zip 并开始后台分析，返回任务；轮询 GET /zip/tasks/{task_id} 取预览。"""
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise AppError(E_TOO_LARGE, "zip 压缩包超过 64MB")
    task = await c.importer.start_preview(
        file.filename or "package.zip",
        data,
        world_id=world_id,
        target_world=target_world,
        overwrite=overwrite,
    )
    return {"ok": True, **task}


@router.get("/zip/tasks/{task_id}")
async def preview_task(task_id: str, c: Container = Depends(container)) -> dict:
    return {"ok": True, **c.importer.get_task(task_id)}


@router.post("/zip/commit")
async def commit_zip(body: ImportCommitIn, c: Container = Depends(container)) -> dict:
    """确认预览并开始后台导入（world_id 可改新建世界的 id）。"""
    task = await c.importer.start_commit(
        body.task_id,
        world_id=body.world_id,
        target_world=body.target_world,
        overwrite=body.overwrite,
    )
    return {"ok": True, **task}
