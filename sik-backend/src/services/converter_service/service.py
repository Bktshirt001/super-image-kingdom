"""ST 角色卡转换服务：上传 → 解析预览（任务）→ 确认写进卡库。

流水线（与 frontend-doc/07 对齐）：

    upload(file)  →  task_id（解析成功 status=ready，预览标准卡；失败 status=failed + error_code）
    get_task(id)  →  轮询任务状态与预览
    commit(id)    →  把（可编辑过的）预览卡打包成 .sik，走 SikService 落盘 + 登记

纯立绘（没有 chara/ccv3 的 PNG）会得到 E_NO_CHARA；前端可改用 `avatar_new=true`
把这张图当头像，配一个名称建出最小卡。
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

from src.core.exceptions import (
    E_BAD_JSON,
    E_BAD_REQUEST,
    E_CHARX_UNSAFE,
    E_NO_CHARA,
    E_SIK_SCHEMA,
    E_TASK_NOT_FOUND,
    E_TOO_LARGE,
    E_UNSUPPORTED_SPEC,
    AppError,
    NotFoundError,
)
from src.core.schemas.sik import SikAssets, SikCard, SikMeta, SikProfile
from src.core.settings import settings as default_settings
from src.services.converter_service.mapping import card_id_for, convert_st_card, filename_stem
from src.services.converter_service.png import extract_png_card, is_png
from src.utils.text_helper import new_id, short
from src.utils.world_paths import check_world_id

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_ZIP_ENTRIES = 200
MAX_ZIP_TOTAL = 16 * 1024 * 1024
MAX_CARD_JSON_BYTES = 4 * 1024 * 1024
AVATAR_NAME = "avatar.png"

_SPLIT_RE = re.compile(r"[,，\n]")


def _as_str_list(value: Any, limit: int = 12) -> list[str]:
    if isinstance(value, str):
        parts = [p.strip() for p in _SPLIT_RE.split(value)]
    elif isinstance(value, (list, tuple)):
        parts = [str(p).strip() for p in value]
    else:
        parts = []
    out: list[str] = []
    for part in parts:
        if part and part not in out:
            out.append(part[:40])
    return out[:limit]


def _text_or_unknown(value: Any) -> str:
    return str(value or "").strip() or "未知"


def _apply_edits(card_dict: dict[str, Any], edits: dict[str, Any]) -> dict[str, Any]:
    """把预览里改过的字段写回标准卡草案；不认识的一律忽略。"""
    card = json.loads(json.dumps(card_dict))
    meta = card.setdefault("meta", {})
    profile = card.setdefault("profile", {})
    opening = card.setdefault("opening", {})
    for key, value in (edits or {}).items():
        if not isinstance(key, str):
            continue
        if key == "name":
            if str(value or "").strip():
                meta["name"] = short(str(value).strip(), 60)
        elif key == "aliases":
            meta["aliases"] = _as_str_list(value)
        elif key == "tags":
            meta["tags"] = _as_str_list(value)
        elif key == "identity":
            profile["identity"] = _text_or_unknown(value)
        elif key in ("appearance", "description"):
            profile["appearance"] = _text_or_unknown(value)
        elif key == "personality":
            profile["personality"] = _text_or_unknown(value)
        elif key == "speech_style":
            profile["speech_style"] = _text_or_unknown(value)
        elif key in ("relation_to_user", "relation"):
            profile["relation_to_user"] = _text_or_unknown(value)
        elif key in ("first_scene", "scenario"):
            profile["first_scene"] = _text_or_unknown(value)
        elif key == "key_details":
            profile["key_details"] = _as_str_list(value, limit=20)
        elif key == "talkativeness":
            try:
                n = int(value)
            except (TypeError, ValueError):
                n = 0
            profile["talkativeness"] = max(-3, min(2, n))
        elif key == "first_mes":
            opening["first_mes"] = str(value or "").strip()
        elif key == "mes_example":
            opening["mes_example"] = str(value or "").strip()
        elif key == "lore" and isinstance(value, list):
            card["lore"] = value
    return card


def _parse_json(data: bytes) -> dict[str, Any]:
    try:
        obj = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AppError(E_BAD_JSON, "角色卡不是合法 JSON") from exc
    if not isinstance(obj, dict):
        raise AppError(E_BAD_JSON, "角色卡不是 JSON 对象")
    return obj


def _parse_charx(data: bytes) -> dict[str, Any]:
    """charx = zip 包，里面找 card.json；设了条目数/体积上限防 zip 炸弹。"""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise AppError(E_CHARX_UNSAFE, "charx 不是合法的 zip 压缩包") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > MAX_ZIP_TOTAL:
            raise AppError(E_CHARX_UNSAFE, "charx 压缩包结构异常，已拒绝解析")
        target = next(
            (i for i in infos
             if i.filename.replace("\\", "/").rsplit("/", 1)[-1].lower() == "card.json"),
            None,
        )
        if target is None or target.file_size > MAX_CARD_JSON_BYTES:
            raise AppError(E_CHARX_UNSAFE, "charx 压缩包缺少 card.json")
        try:
            raw = archive.read(target)
        except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
            raise AppError(E_CHARX_UNSAFE, "charx 压缩包读取失败") from exc
    try:
        obj = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AppError(E_BAD_JSON, "角色卡不是合法 JSON") from exc
    if not isinstance(obj, dict):
        raise AppError(E_BAD_JSON, "角色卡不是 JSON 对象")
    return obj


def parse_external_card(filename: str, data: bytes) -> tuple[SikCard, dict[str, Any]]:
    """解析外部酒馆卡（PNG chara/ccv3、charx、酒馆 JSON）→ SIK 标准卡。

    转换任务与 zip 导入共用这条解析路径；`.sik` 容器不在这里处理。
    """
    lower = filename.lower()
    if is_png(data):
        keyword, root = extract_png_card(data)
        card = convert_st_card(root, format="png", keyword=keyword, filename=filename)
        return card, {"format": "png", "keyword": keyword}
    if data[:4] == b"PK\x03\x04":
        card = convert_st_card(_parse_charx(data), format="charx", filename=filename)
        return card, {"format": "charx"}
    if lower.endswith(".sik"):
        raise AppError(E_UNSUPPORTED_SPEC, "这是 .sik 卡，请用「导入 .sik」")
    stripped = data[3:] if data[:3] == b"\xef\xbb\xbf" else data.lstrip()
    if stripped[:1] in (b"{", b"["):
        card = convert_st_card(_parse_json(data), format="json", filename=filename)
        return card, {"format": "json"}
    raise AppError(E_UNSUPPORTED_SPEC, "不支持的文件格式（支持 PNG / JSON / charx）")


class ConverterService:
    """酒馆卡转换：上传解析 + 任务状态 + 确认入库。"""

    def __init__(self, sik, repo=None, world=None, *, tmp_dir: Path | str | None = None) -> None:
        self._sik = sik
        self._repo = repo
        self._world = world
        self._tmp_dir = (
            Path(tmp_dir) if tmp_dir else Path(default_settings.data_dir) / "tmp" / "converter"
        )

    # ---- 任务存储 ----
    def _tmp_path(self, task_id: str) -> Path:
        return self._tmp_dir / f"{task_id}.png"

    def _write_tmp(self, task_id: str, data: bytes) -> None:
        try:
            self._tmp_dir.mkdir(parents=True, exist_ok=True)
            self._tmp_path(task_id).write_bytes(data)
        except OSError:
            pass

    def _drop_tmp(self, task_id: str) -> None:
        try:
            self._tmp_path(task_id).unlink(missing_ok=True)
        except OSError:
            pass

    def _world_exists(self, world_id: str) -> bool:
        if world_id == "demo":
            return True
        if self._world is None:
            return True
        return any(w.get("world_id") == world_id for w in self._world.list_worlds())

    # ---- 解析 ----
    def _parse(self, filename: str, data: bytes) -> tuple[SikCard, dict[str, Any]]:
        return parse_external_card(filename, data)

    # ---- 公开 API ----
    async def upload(self, filename: str, data: bytes) -> dict[str, Any]:
        if not data:
            raise AppError(E_BAD_JSON, "空文件")
        if len(data) > MAX_FILE_BYTES:
            raise AppError(E_TOO_LARGE, "文件超过 8MB")
        task_id = new_id("cv")
        if self._repo:
            await self._repo.create_task(task_id, filename or "")
        if is_png(data):
            self._write_tmp(task_id, data)
        try:
            card, info = self._parse(filename or "", data)
        except AppError as exc:
            preview = {"filename": filename or ""}
            if self._repo:
                await self._repo.update_task(task_id, "failed", error_code=exc.code,
                                             preview=preview)
            return {"task_id": task_id, "filename": filename or "", "status": "failed",
                    "error_code": exc.code, "preview": preview}
        preview = {**info, "filename": filename or "",
                   "card": card.model_dump(by_alias=True, mode="json")}
        if self._repo:
            await self._repo.update_task(task_id, "ready", preview=preview)
        return {"task_id": task_id, "filename": filename or "", "status": "ready",
                "error_code": None, "preview": preview}

    async def get_task(self, task_id: str) -> dict[str, Any]:
        if not self._repo:
            raise NotFoundError(E_TASK_NOT_FOUND, "转换任务不存在")
        task = await self._repo.get_task(task_id)
        if not task:
            raise NotFoundError(E_TASK_NOT_FOUND, "转换任务不存在",
                                detail={"task_id": task_id})
        return task

    def _card_from_illustration(self, task: dict[str, Any], edits: dict[str, Any]) -> SikCard:
        filename = str(task.get("filename") or "")
        stem = filename_stem(filename) or "未命名角色"
        name = str(edits.get("name") or stem).strip() or stem
        digest = hashlib.sha256(
            f"{task.get('task_id', '')}|{name}".encode("utf-8")
        ).hexdigest()[:10]
        card = SikCard(
            meta=SikMeta(card_id=f"st_{digest}", name=short(name, 60), tags=["酒馆卡"],
                         source="translated",
                         source_ref={"format": "png", "filename": filename, "no_chara": True},
                         needs_review=True),
            profile=SikProfile(identity=_text_or_unknown(edits.get("identity"))),
        )
        merged = _apply_edits(card.model_dump(by_alias=True, mode="json"), edits)
        try:
            return SikCard.model_validate(merged)
        except Exception as exc:  # noqa: BLE001 - 字段不合规统一报 E_SIK_SCHEMA
            raise AppError(E_SIK_SCHEMA, "角色卡字段不合规") from exc

    async def commit(self, task_id: str, *, world_id: str = "demo",
                     edits: dict[str, Any] | None = None,
                     avatar_new: bool = False) -> dict[str, Any]:
        if not self._repo:
            raise NotFoundError(E_TASK_NOT_FOUND, "转换任务不存在")
        task = await self._repo.get_task(task_id)
        if not task:
            raise NotFoundError(E_TASK_NOT_FOUND, "转换任务不存在",
                                detail={"task_id": task_id})
        edits = dict(edits or {})
        assets: dict[str, bytes] | None = None
        if task["status"] == "failed" and task.get("error_code") == E_NO_CHARA and avatar_new:
            card = self._card_from_illustration(task, edits)
            avatar_path = self._tmp_path(task_id)
            if avatar_path.is_file():
                assets = {AVATAR_NAME: avatar_path.read_bytes()}
                card = card.model_copy(deep=True)
                card.assets = SikAssets(avatar=AVATAR_NAME)
        elif (task["status"] == "ready"
              and isinstance(task.get("preview"), dict)
              and isinstance(task["preview"].get("card"), dict)):
            merged = _apply_edits(task["preview"]["card"], edits)
            try:
                card = SikCard.model_validate(merged)
            except Exception as exc:  # noqa: BLE001
                raise AppError(E_SIK_SCHEMA, "角色卡字段不合规") from exc
        else:
            raise AppError(E_BAD_REQUEST, f"转换任务暂时不能提交（状态：{task['status']}）")
        wid = check_world_id(world_id)
        if not self._world_exists(wid):
            raise AppError(E_BAD_REQUEST, f"世界不存在：{wid}")
        card.meta.card_id = card_id_for(
            card.model_dump(by_alias=True, mode="json"), card.meta.name
        )
        data = self._sik.pack_to_bytes(card, assets)
        meta = await self._sik.import_bytes(
            data, world_id=wid, source="translated",
            origin_ref={"task_id": task_id, "filename": task.get("filename", "")},
        )
        await self._repo.update_task(task_id, "committed", preview={"card": meta})
        self._drop_tmp(task_id)
        return meta
