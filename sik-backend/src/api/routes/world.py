"""世界观路由：列出可用世界书 / 条目概览 / 新建世界 / 导入 md。

世界书是 `data/worlds/<world_id>/*.md`（front matter + `## 块`），
与 `cards/<card_id>.sik` 同目录。
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from src.api.deps import container
from src.core.di import Container
from src.core.exceptions import E_BAD_REQUEST, AppError
from src.utils.world_paths import check_world_id

router = APIRouter(prefix="/api/worlds", tags=["world"])

MAX_MD_BYTES = 2 * 1024 * 1024


class CreateWorldIn(BaseModel):
    world_id: str = Field(min_length=1, max_length=40)
    name: str = Field(default="", max_length=60)
    default_scene: str = Field(default="", max_length=120)
    style: str = Field(default="", max_length=60)


class UpdateWorldIn(BaseModel):
    name: str | None = Field(default=None, max_length=60)
    default_scene: str | None = Field(default=None, max_length=120)
    style: str | None = Field(default=None, max_length=60)
    demo_cards: list[str] | None = Field(default=None, max_length=12)


class ReviewDerivedIn(BaseModel):
    action: Literal["adopt", "reject", "pending"]


_DERIVED_STATUSES = {"pending_review", "promoted", "rejected", "active"}
_DERIVED_SOURCES = {"auto-derived", "manual"}


def _check_world_id(world_id: str) -> str:
    return check_world_id(world_id)


def _world_exists(c: Container, world_id: str) -> bool:
    return any(w["world_id"] == world_id for w in c.world.list_worlds())


@router.get("")
async def list_worlds(c: Container = Depends(container)) -> dict:
    items = c.world.list_worlds()
    return {"items": items, "count": len(items)}


@router.post("")
async def create_world(body: CreateWorldIn, c: Container = Depends(container)) -> dict:
    wid = _check_world_id(body.world_id)
    if _world_exists(c, wid):
        raise AppError(E_BAD_REQUEST, f"世界已存在：{wid}")
    row = c.world.create_world(wid, body.name, body.default_scene, body.style)
    return {"ok": True, "world": row}


@router.put("/{world_id}")
async def update_world(world_id: str, body: UpdateWorldIn,
                       c: Container = Depends(container)) -> dict:
    wid = _check_world_id(world_id)
    row = c.world.update_world_config(
        wid, name=body.name, default_scene=body.default_scene,
        style=body.style, demo_cards=body.demo_cards,
    )
    return {"ok": True, "world": row}


@router.post("/{world_id}/import")
async def import_markdown(world_id: str, file: UploadFile = File(...),
                          overwrite: bool = Form(default=False),
                          c: Container = Depends(container)) -> dict:
    wid = _check_world_id(world_id)
    if not _world_exists(c, wid):
        raise AppError(E_BAD_REQUEST, f"世界不存在：{wid}")
    data = await file.read()
    if not data:
        raise AppError(E_BAD_REQUEST, "空文件")
    if len(data) > MAX_MD_BYTES:
        raise AppError(E_BAD_REQUEST, "文件超过 2MB")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AppError(E_BAD_REQUEST, "文件必须是 UTF-8 编码的文本") from exc
    if not text.strip():
        raise AppError(E_BAD_REQUEST, "空文件")
    row = c.world.import_markdown(wid, file.filename or "entry.md", text,
                                  overwrite=overwrite)
    return {"ok": True, **row}


@router.get("/{world_id}/export")
async def export_world(world_id: str, c: Container = Depends(container)) -> Response:
    wid = _check_world_id(world_id)
    data, filename = await c.world.export_world(wid)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/{world_id}")
async def delete_world(world_id: str, c: Container = Depends(container)) -> dict:
    wid = _check_world_id(world_id)
    result = await c.world.delete_world(wid)
    return {"ok": True, **result}


@router.get("/{world_id}/derived")
async def list_derived(world_id: str, status: str | None = None,
                       source: str | None = None, session_id: str | None = None,
                       limit: int = 100,
                       c: Container = Depends(container)) -> dict:
    wid = _check_world_id(world_id)
    if status is not None and status not in _DERIVED_STATUSES:
        raise AppError(E_BAD_REQUEST, f"未知状态：{status}")
    if source is not None and source not in _DERIVED_SOURCES:
        raise AppError(E_BAD_REQUEST, f"未知来源：{source}")
    items = await c.world.list_derived(
        wid, status=status, source=source, session_id=session_id or None,
        limit=min(max(limit, 1), 200),
    )
    return {"ok": True, "items": [d.model_dump() for d in items], "count": len(items)}


@router.post("/{world_id}/derived/{derived_id}/review")
async def review_derived(world_id: str, derived_id: str, body: ReviewDerivedIn,
                         c: Container = Depends(container)) -> dict:
    wid = _check_world_id(world_id)
    item = await c.world.review_derived(wid, derived_id, action=body.action)
    return {"ok": True, "item": item.model_dump()}


@router.post("/{world_id}/derived/{derived_id}/writeback")
async def writeback_derived(world_id: str, derived_id: str,
                            c: Container = Depends(container)) -> dict:
    wid = _check_world_id(world_id)
    row = await c.world.write_derived_to_md(wid, derived_id)
    return {"ok": True, **row}


@router.delete("/{world_id}/derived/{derived_id}")
async def delete_derived(world_id: str, derived_id: str,
                         c: Container = Depends(container)) -> dict:
    wid = _check_world_id(world_id)
    row = await c.world.delete_derived(wid, derived_id)
    return {"ok": True, **row}


@router.get("/{world_id}")
async def get_world(world_id: str, c: Container = Depends(container)) -> dict:
    wid = _check_world_id(world_id)
    entries = c.world.list_entries(wid)
    cfg = c.world.world_config(wid)
    return {
        "world_id": wid,
        "name": cfg.get("name") or wid,
        "default_scene": cfg.get("default_scene") or "",
        "style": cfg.get("style") or "",
        "demo_cards": cfg.get("demo_cards") or [],
        "entries": [{
            "entry_id": e.entry_id,
            "file": e.file,
            "title": e.title,
            "importance": e.importance,
            "tags": e.tags,
            "summary": e.summary,
            "body": e.body,
        } for e in entries],
    }
