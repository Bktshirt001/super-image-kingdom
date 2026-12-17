"""`.sik` 卡库路由：导入、列表、读取、删除。

角色卡按世界分文件夹：`data/worlds/<world_id>/cards/<card_id>.sik`。
导入只做「解包 → 落盘到目标世界 → 登记」，不做 ST 转换（那是 converter_service 的事）。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Form, UploadFile
from fastapi.responses import Response

from src.api.deps import container
from src.core.di import Container
from src.core.exceptions import E_BAD_REQUEST, E_SIK_NO_CARD, AppError, NotFoundError
from src.utils.world_paths import check_world_id

router = APIRouter(prefix="/api/sik", tags=["sik"])

MAX_UPLOAD_BYTES = 32 * 1024 * 1024


def _world_exists(c: Container, world_id: str) -> bool:
    if world_id == "demo":
        return True
    return any(w["world_id"] == world_id for w in c.world.list_worlds())


@router.get("")
async def list_cards(q: str = "", world_id: str | None = None, limit: int = 200,
                     c: Container = Depends(container)) -> dict:
    items = await c.sik.list_cards(q, limit, world_id=world_id)
    return {"items": items, "count": len(items), "dir": str(c.sik.worlds_dir)}


@router.post("/import")
async def import_card(file: UploadFile, world_id: str = Form(default="demo"),
                      c: Container = Depends(container)) -> dict:
    data = await file.read()
    if not data:
        raise AppError(E_BAD_REQUEST, "空文件")
    if len(data) > MAX_UPLOAD_BYTES:
        raise AppError(E_BAD_REQUEST, "文件超过 32MB")
    wid = check_world_id(world_id)
    if not _world_exists(c, wid):
        raise AppError(E_BAD_REQUEST, f"世界不存在：{wid}")
    meta = await c.sik.import_bytes(data, world_id=wid, source="import",
                                    origin_ref={"filename": file.filename})
    return {"ok": True, "card": meta}


@router.get("/{card_id}")
async def get_card(card_id: str, c: Container = Depends(container)) -> dict:
    try:
        card = await c.sik.get_card(card_id)
    except AppError as exc:
        raise NotFoundError(E_SIK_NO_CARD, "卡不存在", detail={"card_id": card_id}) from exc
    meta = await c.sik.meta_of(card_id)
    payload = card.model_dump(by_alias=True, mode="json")
    return {"ok": True, "card": payload,
            "path": meta["file_path"] if meta else ""}


@router.get("/{card_id}/export")
async def export_card(card_id: str, c: Container = Depends(container)) -> Response:
    meta = await c.sik.meta_of(card_id)
    if not meta:
        raise NotFoundError(E_SIK_NO_CARD, "卡不存在")
    path = Path(meta["file_path"])
    if not path.is_file():
        raise NotFoundError(E_SIK_NO_CARD, "卡文件不存在")
    filename = f"{card_id}.sik"
    return Response(
        content=path.read_bytes(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{card_id}/avatar")
async def card_avatar(card_id: str, c: Container = Depends(container)) -> Response:
    try:
        found = await c.sik.avatar_bytes(card_id)
    except AppError as exc:
        raise NotFoundError(E_SIK_NO_CARD, "卡不存在", detail={"card_id": card_id}) from exc
    if found is None:
        raise NotFoundError(E_SIK_NO_CARD, "这张卡没有头像", detail={"card_id": card_id})
    blob, media = found
    return Response(
        content=blob,
        media_type=media,
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.delete("/{card_id}")
async def delete_card(card_id: str, c: Container = Depends(container)) -> dict:
    ok = await c.sik.delete_card(card_id)
    if not ok:
        raise NotFoundError(E_SIK_NO_CARD, "卡不存在")
    return {"ok": True}
