"""世界观路由：列出可用世界书 / 条目概览。

世界书是 `data/worlds/<world_id>/*.md`（front matter + `## 块`），本路由只读。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from src.api.deps import container
from src.core.di import Container
from src.utils.world_paths import check_world_id

router = APIRouter(prefix="/api/worlds", tags=["world"])


def _check_world_id(world_id: str) -> str:
    return check_world_id(world_id)


@router.get("")
async def list_worlds(c: Container = Depends(container)) -> dict:
    scanned = {w["world_id"]: w for w in c.world.list_worlds()}
    demo = scanned.pop("demo", None) or {
        "world_id": "demo",
        "name": "内置演示世界",
        "file_count": 0,
        "entry_count": 0,
        "core_count": 0,
        "card_count": 0,
        "updated_at": "",
    }
    demo = {
        **demo,
        "builtin": True,
        "card_count": c.world.card_count("demo"),
    }
    # 内置演示世界永远排第一：没有世界书时也能开局
    items = [demo, *scanned.values()]
    return {"items": items, "count": len(items)}


@router.get("/{world_id}")
async def get_world(world_id: str, c: Container = Depends(container)) -> dict:
    wid = _check_world_id(world_id)
    entries = c.world.list_entries(wid)
    return {
        "world_id": wid,
        "entries": [{
            "entry_id": e.entry_id,
            "file": e.file,
            "title": e.title,
            "importance": e.importance,
            "tags": e.tags,
            "summary": e.summary,
        } for e in entries],
    }
