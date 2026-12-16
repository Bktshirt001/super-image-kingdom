"""世界目录与角色卡落盘路径（世界即文件夹）。

布局：
    data/worlds/<world_id>/
        01-世界基调.md        # 世界观条目（world_service 读取）
        02-断桨酒馆.md
        cards/<card_id>.sik   # 属于这个世界的角色卡（.sik 包装）

世界 id 与卡 id 都会拼进文件路径，所以这里统一做字符白名单校验，
拒绝 `..`、路径分隔符与冒号（Windows 盘符）。路由层与 service 层共用。
"""

from __future__ import annotations

import re
from pathlib import Path

from src.core.exceptions import E_BAD_REQUEST, AppError
from src.core.settings import settings

_WORLD_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
_CARD_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,60}$")

CARDS_DIRNAME = "cards"


def check_world_id(world_id: str | None, *, default: str = "demo") -> str:
    """校验世界 id；空值回落为默认世界。"""
    wid = (world_id or "").strip() or default
    if wid in (".", "..") or not _WORLD_ID_RE.match(wid):
        raise AppError(E_BAD_REQUEST, f"非法世界 id：{world_id!r}")
    return wid


def check_card_id(card_id: str) -> str:
    cid = (card_id or "").strip()
    if not cid or cid in (".", "..") or not _CARD_ID_RE.match(cid):
        raise AppError(E_BAD_REQUEST, f"非法角色卡 id：{card_id!r}")
    return cid


def world_dir(world_id: str | None, *, worlds_root: Path | None = None) -> Path:
    root = worlds_root if worlds_root is not None else settings.worlds_dir
    return root / check_world_id(world_id)


def cards_dir(world_id: str | None, *, worlds_root: Path | None = None) -> Path:
    return world_dir(world_id, worlds_root=worlds_root) / CARDS_DIRNAME


def card_file(world_id: str | None, card_id: str, *,
              worlds_root: Path | None = None) -> Path:
    return cards_dir(world_id, worlds_root=worlds_root) / f"{check_card_id(card_id)}.sik"
