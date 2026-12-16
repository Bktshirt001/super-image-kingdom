"""酒馆卡（Character Card V1/V2/V3）→ SIK 标准角色卡 的字段映射。

只做格式映射，不改写内容：识别不了的字段整份留在 `meta.source_ref["original"]`。
映射规则（写在这里免得后来人猜）：

- description → profile.appearance（SIK 没有独立的「简介」字段，整段原文保留）
- personality → profile.personality
- scenario → profile.first_scene
- first_mes / mes_example → opening.first_mes / opening.mes_example
- tags → meta.tags（追加来源标记「酒馆卡」）
- character_book.entries[] → lore[]
- 其余（system_prompt、alternate_greetings、creator_notes…）只进 source_ref
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from src.core.exceptions import E_BAD_JSON, E_UNSUPPORTED_SPEC, AppError
from src.core.schemas.sik import (
    SikAssets,
    SikCard,
    SikLore,
    SikMeta,
    SikOpening,
    SikProfile,
)
from src.utils.text_helper import short

SUPPORTED_SPECS = ("chara_card_v2", "chara_card_v3")
_STRIP_EXT = re.compile(r"\.[A-Za-z0-9]{1,8}$")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_CARD_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,60}$")


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        parts = [_as_text(v) for v in value]
        return "\n".join(p for p in parts if p)
    return str(value).strip()


def _known(text: str) -> str:
    return text if text else "未知"


def _int_in(value: Any, lo: int, hi: int, default: int = 0) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def filename_stem(filename: str) -> str:
    base = (filename or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    return _STRIP_EXT.sub("", base).strip()


def card_id_for(card_dump: dict[str, Any], name: str) -> str:
    """按卡的正文（不含 meta）算 card_id：同一张卡重复导入 id 一致，改过字段则 id 换新。"""
    body = {k: v for k, v in card_dump.items() if k != "meta"}
    payload = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:10]
    slug = _SLUG_RE.sub("_", (name or "").lower()).strip("_")[:24].strip("_")
    cid = (f"st_{slug}_{digest}" if slug else f"st_{digest}")[:60]
    return cid if _CARD_ID_RE.match(cid) else f"st_{digest}"


def unwrap_st_card(root: Any) -> tuple[dict[str, Any], str]:
    """拆出酒馆卡的数据体，返回 (data, spec)。V1 没有 spec，data 就是顶层。"""
    if not isinstance(root, dict):
        raise AppError(E_BAD_JSON, "角色卡不是 JSON 对象")
    spec = root.get("spec")
    if spec is not None and str(spec).strip():
        spec_name = str(spec).strip()
        if spec_name not in SUPPORTED_SPECS:
            raise AppError(E_UNSUPPORTED_SPEC, f"不支持的角色卡格式：{spec_name}")
        data = root.get("data")
        if not isinstance(data, dict):
            raise AppError(E_BAD_JSON, "角色卡缺少 data 字段")
        return data, spec_name
    return root, "chara_card_v1"


def _tags_of(data: dict[str, Any]) -> list[str]:
    raw = data.get("tags")
    if isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"[,，]", raw)]
    elif isinstance(raw, list):
        parts = [str(p).strip() for p in raw if str(p).strip() != ""]
    else:
        parts = []
    out: list[str] = []
    for part in parts:
        item = short(part, 24)
        if item and item not in out:
            out.append(item)
    if "酒馆卡" not in out:
        out.append("酒馆卡")
    return out[:12]


def _lore_from_book(book: Any) -> list[SikLore]:
    if not isinstance(book, dict):
        return []
    entries = book.get("entries")
    if not isinstance(entries, list):
        return []
    lore: list[SikLore] = []
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        keys_raw = entry.get("keys")
        if isinstance(keys_raw, str):
            keys = [k.strip() for k in keys_raw.split(",") if k.strip()]
        elif isinstance(keys_raw, list):
            keys = [str(k).strip() for k in keys_raw if str(k).strip()]
        else:
            keys = []
        content = _as_text(entry.get("content"))
        if not content:
            continue
        title = (
            _as_text(entry.get("comment"))
            or _as_text(entry.get("name"))
            or (keys[0] if keys else f"设定 {i + 1}")
        )
        if isinstance(entry.get("disable"), bool):
            enabled = not entry["disable"]
        else:
            enabled = bool(entry.get("enabled", True))
        lore.append(
            SikLore(
                title=short(title, 60),
                keys=keys[:16],
                content=content,
                enabled=enabled,
                priority=_int_in(entry.get("insertion_order", entry.get("order", 10)),
                                 0, 10000, 10),
            )
        )
    return lore


def convert_st_card(
    root: Any,
    *,
    format: str,
    keyword: str | None = None,
    filename: str = "",
) -> SikCard:
    data, spec = unwrap_st_card(root)
    raw_name = _as_text(data.get("name"))
    name = raw_name or filename_stem(filename) or "未命名角色"
    description = _as_text(data.get("description"))
    profile = SikProfile(
        identity="未知",
        appearance=_known(description),
        personality=_known(_as_text(data.get("personality"))),
        speech_style=_known(_as_text(data.get("speech_style"))),
        relation_to_user="未知",
        first_scene=_known(_as_text(data.get("scenario"))),
        key_details=[],
        talkativeness=_int_in(data.get("talkativeness"), -3, 2, 0),
    )
    opening = SikOpening(
        first_mes=_as_text(data.get("first_mes")),
        mes_example=_as_text(data.get("mes_example")),
    )
    source_ref: dict[str, Any] = {
        "format": format,
        "spec": spec,
        "filename": filename,
        "mapping": {
            "description": "profile.appearance",
            "personality": "profile.personality",
            "scenario": "profile.first_scene",
            "first_mes": "opening.first_mes",
            "mes_example": "opening.mes_example",
            "character_book": "lore",
        },
        "original": root,
    }
    if keyword:
        source_ref["keyword"] = keyword
    meta = SikMeta(
        card_id="st_pending",
        name=short(name, 60),
        aliases=[],
        tags=_tags_of(data),
        created="",
        source="translated",
        source_ref=source_ref,
        fingerprint="",
        needs_review=not bool(raw_name),
    )
    card = SikCard(
        meta=meta,
        profile=profile,
        opening=opening,
        lore=_lore_from_book(data.get("character_book")),
        assets=SikAssets(),
    )
    card.meta.card_id = card_id_for(card.model_dump(by_alias=True, mode="json"), card.meta.name)
    return card
