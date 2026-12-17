"""会话存档包路由：导出 / 导入会话的完整运行态。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response

from src.api.deps import container
from src.core.di import Container
from src.core.exceptions import E_BAD_REQUEST, E_TOO_LARGE, AppError

router = APIRouter(prefix="/api/sessions", tags=["save"])
MAX_IMPORT_BYTES = 64 * 1024 * 1024


@router.get("/{session_id}/export")
async def export_session(session_id: str, c: Container = Depends(container)) -> Response:
    data, filename = await c.save.export_session(session_id)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import")
async def import_session(
    file: UploadFile = File(...),
    target_world: str | None = Form(default=None),
    c: Container = Depends(container),
) -> dict:
    data = await file.read()
    if not data:
        raise AppError(E_BAD_REQUEST, "空文件")
    if len(data) > MAX_IMPORT_BYTES:
        raise AppError(E_TOO_LARGE, "存档包超过 64MB")
    result = await c.save.import_session(
        file.filename or "sik-save.zip", data, target_world=target_world or None
    )
    return {"ok": True, **result}
