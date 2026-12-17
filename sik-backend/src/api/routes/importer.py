"""ZIP 导入路由：一个 zip 导入世界观（md + world.json）与角色卡。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile

from src.api.deps import container
from src.core.di import Container
from src.core.exceptions import E_TOO_LARGE, AppError

router = APIRouter(prefix="/api/import", tags=["importer"])

MAX_UPLOAD_BYTES = 64 * 1024 * 1024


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
