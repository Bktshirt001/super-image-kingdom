"""`.sik` 卡库路由：导入、列表、读取、删除。

导入只做「解包 → 落盘 → 登记」，不做 ST 转换（那是 converter_service 的事）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, UploadFile

from src.api.deps import container
from src.core.di import Container
from src.core.exceptions import E_BAD_REQUEST, E_SIK_NO_CARD, AppError, NotFoundError

router = APIRouter(prefix="/api/sik", tags=["sik"])

MAX_UPLOAD_BYTES = 32 * 1024 * 1024


@router.get("")
async def list_cards(q: str = "", limit: int = 200, c: Container = Depends(container)) -> dict:
    items = await c.sik.list_cards(q, limit)
    return {"items": items, "count": len(items), "dir": str(c.sik.store_dir)}


@router.post("/import")
async def import_card(file: UploadFile, c: Container = Depends(container)) -> dict:
    data = await file.read()
    if not data:
        raise AppError(E_BAD_REQUEST, "空文件")
    if len(data) > MAX_UPLOAD_BYTES:
        raise AppError(E_BAD_REQUEST, "文件超过 32MB")
    meta = await c.sik.import_bytes(data, source="import",
                                    origin_ref={"filename": file.filename})
    return {"ok": True, "card": meta}


@router.get("/{card_id}")
async def get_card(card_id: str, c: Container = Depends(container)) -> dict:
    try:
        card = await c.sik.get_card(card_id)
    except AppError as exc:
        raise NotFoundError(E_SIK_NO_CARD, "卡不存在", detail={"card_id": card_id}) from exc
    payload = card.model_dump(by_alias=True, mode="json")
    return {"ok": True, "card": payload,
            "path": str(c.sik.path_of(card_id))}


@router.delete("/{card_id}")
async def delete_card(card_id: str, c: Container = Depends(container)) -> dict:
    ok = await c.sik.delete_card(card_id)
    if not ok:
        raise NotFoundError(E_SIK_NO_CARD, "卡不存在")
    return {"ok": True}
