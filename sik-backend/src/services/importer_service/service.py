"""ZIP 解包导入：一个压缩包导入世界观（md + world.json）与角色卡。

判定规则（先剥掉所有文件共有的顶层文件夹，例如压缩时多套的一层 ``my-world/``）：

* 含 ``*.md`` 或 ``world.json`` → **世界包**：新建世界（``world_id`` 可显式指定，
  缺省按 world.json 的 ``world_id`` / 顶层文件夹名 / zip 文件名推导），导入 md 与
  配置，并把包里的角色卡一并导入这个新世界；已有同名世界需 ``overwrite=true``。
* 只含角色卡文件（``.sik`` / ``.png`` / ``.json`` / ``.charx``）→ **角色卡包**：
  导入到 ``target_world``（缺省 ``demo``）。
* 其余文件忽略并在结果 ``skipped`` 里列出。

安全：只按白名单后缀读取文件，md 用 basename 交给 WorldService 校验，角色卡走
SikService.import_bytes；限制条目数 / 单文件 / 解压总量，拒绝路径穿越、绝对路径、
重名条目与加密 zip。
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from src.core.exceptions import (
    E_BAD_JSON,
    E_BAD_REQUEST,
    E_IMPORT_TASK_NOT_FOUND,
    E_NO_CHARA,
    E_TOO_LARGE,
    E_UNSUPPORTED_SPEC,
    AppError,
    NotFoundError,
)
from src.core.schemas.sik import SikAssets, SikCard
from src.core.settings import settings as default_settings
from src.services.converter_service.mapping import card_id_for, convert_st_card
from src.services.converter_service.png import extract_png_card, is_png
from src.services.converter_service.service import parse_external_card
from src.services.sik_service.service import MAX_ASSET_BYTES, unpack as unpack_sik
from src.services.world_service.service import parse_markdown, safe_md_name
from src.utils.world_paths import check_world_id

MAX_ZIP_BYTES = 64 * 1024 * 1024
MAX_ZIP_ENTRIES = 500
MAX_ZIP_TOTAL = 64 * 1024 * 1024
MAX_SINGLE_FILE = 32 * 1024 * 1024
MAX_MD_BYTES = 2 * 1024 * 1024
AVATAR_NAME = "avatar.png"

CARD_SUFFIXES = (".sik", ".png", ".json", ".charx")
_ST_ID_FIELDS = ("name", "description", "personality", "first_mes", "mes_example", "scenario")
_ID_RE = re.compile(r"^[a-z0-9_\-]{1,40}$")
_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def _normalize_path(raw: str) -> str:
    name = (raw or "").replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise AppError(E_BAD_REQUEST, f"zip 内含不安全的路径：{raw}")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise AppError(E_BAD_REQUEST, f"zip 内含不安全的路径：{raw}")
    return "/".join(parts)


def _is_junk(path: str) -> bool:
    parts = path.split("/")
    return any(p == "__MACOSX" or p.startswith(".") for p in parts)


def _strip_wrapper(entries: list[tuple[str, bytes]]) -> tuple[list[tuple[str, bytes]], str]:
    """剥掉所有文件共有的顶层文件夹（压缩工具常多包一层）。"""
    wrapper = ""
    while entries:
        firsts = {p.split("/", 1)[0] for p, _ in entries}
        if len(firsts) != 1 or not all("/" in p for p, _ in entries):
            break
        top = next(iter(firsts))
        entries = [(p.split("/", 1)[1], data) for p, data in entries]
        wrapper = wrapper or top
    return entries, wrapper


def _read_zip(data: bytes) -> tuple[list[tuple[str, bytes]], str]:
    if not data:
        raise AppError(E_BAD_REQUEST, "空文件")
    if len(data) > MAX_ZIP_BYTES:
        raise AppError(E_TOO_LARGE, f"zip 压缩包超过 {MAX_ZIP_BYTES // (1024 * 1024)}MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise AppError(E_BAD_REQUEST, "不是合法的 zip 压缩包") from exc
    entries: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    with archive:
        infos = [i for i in archive.infolist() if not i.is_dir()]
        if len(infos) > MAX_ZIP_ENTRIES:
            raise AppError(E_TOO_LARGE, f"zip 里文件太多（上限 {MAX_ZIP_ENTRIES} 个）")
        if not infos:
            raise AppError(E_BAD_REQUEST, "zip 压缩包是空的")
        declared = sum(int(i.file_size or 0) for i in infos)
        if declared > MAX_ZIP_TOTAL:
            raise AppError(E_TOO_LARGE, "zip 解压后体积超过上限")
        total = 0
        for info in infos:
            path = _normalize_path(info.filename)
            if _is_junk(path):
                continue
            if info.flag_bits & 0x1:
                raise AppError(E_BAD_REQUEST, "不支持加密的 zip 压缩包")
            if info.file_size > MAX_SINGLE_FILE:
                raise AppError(
                    E_TOO_LARGE,
                    f"zip 内单个文件超过 {MAX_SINGLE_FILE // (1024 * 1024)}MB",
                )
            if path in seen:
                raise AppError(E_BAD_REQUEST, f"zip 内含重名文件：{path}")
            try:
                with archive.open(info) as handle:
                    raw = handle.read(MAX_SINGLE_FILE + 1)
            except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
                raise AppError(E_BAD_REQUEST, "zip 文件已损坏或无法读取") from exc
            if len(raw) > MAX_SINGLE_FILE:
                raise AppError(
                    E_TOO_LARGE,
                    f"zip 内单个文件超过 {MAX_SINGLE_FILE // (1024 * 1024)}MB",
                )
            total += len(raw)
            if total > MAX_ZIP_TOTAL:
                raise AppError(E_TOO_LARGE, "zip 解压后体积超过上限")
            seen.add(path)
            entries.append((path, raw))
    if not entries:
        raise AppError(E_BAD_REQUEST, "zip 压缩包里没有可导入的文件")
    entries, wrapper = _strip_wrapper(entries)
    return entries, wrapper


def _slugify(text: str) -> str:
    raw = (text or "").strip().lower()
    if _ID_RE.match(raw):
        return raw
    slug = _SLUG_RE.sub("_", raw).strip("_-")[:40].strip("_-")
    return slug if _ID_RE.match(slug) else ""


def _derive_world_id(zip_name: str, wrapper: str, config: dict[str, Any]) -> str:
    for cand in (config.get("world_id") or "", wrapper or "", Path(zip_name or "").stem):
        slug = _slugify(cand)
        if slug:
            return slug
    digest = hashlib.sha256((zip_name or "package").encode("utf-8")).hexdigest()[:8]
    return f"world_{digest}"


def _load_json(filename: str, raw: bytes) -> dict[str, Any]:
    try:
        obj = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AppError(E_BAD_JSON, f"{filename} 不是合法 JSON") from exc
    if not isinstance(obj, dict):
        raise AppError(E_BAD_JSON, f"{filename} 不是 JSON 对象")
    return obj


def _looks_like_st_card(obj: dict[str, Any]) -> bool:
    if "spec" in obj:
        return True
    return sum(1 for key in _ST_ID_FIELDS if key in obj) >= 2 and "name" in obj


def _basename(name: str) -> str:
    return (name or "").replace("\\", "/").rsplit("/", 1)[-1].strip()


def _classify_paths(
    by_path: dict[str, bytes],
) -> tuple[list[str], list[str], list[str], list[dict[str, str]]]:
    md_paths: list[str] = []
    card_paths: list[str] = []
    config_paths: list[str] = []
    skipped: list[dict[str, str]] = []
    for path in sorted(by_path):
        low = path.lower()
        base = low.rsplit("/", 1)[-1]
        if base == "world.json":
            config_paths.append(path)
        elif low.endswith(".md"):
            md_paths.append(path)
        elif low.endswith(CARD_SUFFIXES):
            card_paths.append(path)
        else:
            skipped.append({"file": path, "reason": "不支持的文件类型"})
    return md_paths, card_paths, config_paths, skipped


class ZipImporter:
    """ZIP 解包导入：世界观包 / 角色卡包（自动判定），支持预览 + 后台异步进度。"""

    JOB_KEEP = 30
    TMP_MAX_AGE_SECONDS = 6 * 3600

    def __init__(self, world, sik, *, tmp_dir: Path | str | None = None) -> None:
        self._world = world
        self._sik = sik
        self._tmp_dir = (
            Path(tmp_dir)
            if tmp_dir
            else Path(default_settings.data_dir) / "tmp" / "importer"
        )
        self._jobs: dict[str, dict[str, Any]] = {}

    # ---- 任务：预览 + 异步导入 ----
    def _new_job(self, filename: str, options: dict[str, Any]) -> dict[str, Any]:
        task_id = f"imp_{uuid4().hex[:12]}"
        job: dict[str, Any] = {
            "task_id": task_id,
            "filename": filename,
            "status": "queued",
            "stage": "等待开始",
            "progress": 0,
            "files_total": 0,
            "files_done": 0,
            "error": None,
            "error_code": None,
            "preview": None,
            "result": None,
            "created_at": time.time(),
            "_options": options,
        }
        self._jobs[task_id] = job
        self._prune_jobs()
        return job

    def _prune_jobs(self) -> None:
        if len(self._jobs) <= self.JOB_KEEP:
            return
        finished = sorted(
            (j for j in self._jobs.values() if j["status"] in ("done", "failed")),
            key=lambda j: j.get("created_at", 0),
        )
        extra = len(self._jobs) - self.JOB_KEEP
        for job in finished[:extra]:
            self._jobs.pop(job.get("task_id", ""), None)

    def _snapshot(self, job: dict[str, Any]) -> dict[str, Any]:
        return {
            "task_id": job["task_id"],
            "filename": job["filename"],
            "status": job["status"],
            "stage": job["stage"],
            "progress": int(job["progress"]),
            "files_total": int(job["files_total"]),
            "files_done": int(job["files_done"]),
            "error": job.get("error"),
            "error_code": job.get("error_code"),
            "preview": job.get("preview"),
            "result": job.get("result"),
        }

    def _cleanup_tmp(self) -> None:
        try:
            cutoff = time.time() - self.TMP_MAX_AGE_SECONDS
            for path in self._tmp_dir.glob("imp_*.zip"):
                try:
                    if path.stat().st_mtime < cutoff:
                        path.unlink(missing_ok=True)
                except OSError:
                    continue
        except OSError:
            return

    @staticmethod
    def _parse_config(by_path: dict[str, bytes], config_paths: list[str]) -> dict[str, Any]:
        config: dict[str, Any] = {
            "world_id": "", "name": None, "default_scene": None,
            "style": None, "demo_cards": None,
        }
        if config_paths:
            if len(config_paths) > 1:
                raise AppError(E_BAD_REQUEST, "zip 里出现了多个 world.json，只能有一个")
            raw_cfg = by_path[config_paths[0]]
            if len(raw_cfg) > MAX_MD_BYTES:
                raise AppError(E_TOO_LARGE, "world.json 过大（上限 2MB）")
            parsed = _load_json("world.json", raw_cfg)
            for key in ("name", "default_scene", "style", "world_id"):
                value = parsed.get(key)
                config[key] = value if isinstance(value, str) else ("" if key == "world_id" else None)
            cards_raw = parsed.get("demo_cards")
            if isinstance(cards_raw, list):
                config["demo_cards"] = [str(x).strip() for x in cards_raw if str(x).strip()][:12]
        return config

    async def start_preview(
        self,
        filename: str,
        data: bytes,
        *,
        world_id: str | None = None,
        target_world: str | None = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """保存上传的 zip 并启动后台分析；返回任务快照（轮询 get_task 获取预览）。"""
        if not data:
            raise AppError(E_BAD_REQUEST, "空文件")
        if len(data) > MAX_ZIP_BYTES:
            raise AppError(E_TOO_LARGE, "zip 压缩包超过 64MB")
        self._tmp_dir.mkdir(parents=True, exist_ok=True)
        self._cleanup_tmp()
        job = self._new_job(
            filename,
            {"world_id": world_id, "target_world": target_world, "overwrite": overwrite},
        )
        path = self._tmp_dir / f"{job['task_id']}.zip"
        path.write_bytes(data)
        job["_zip_path"] = str(path)
        job["_task"] = asyncio.create_task(
            self._run_preview(
                job, path, world_id=world_id, target_world=target_world, overwrite=overwrite,
            )
        )
        return self._snapshot(job)

    async def _run_preview(
        self,
        job: dict[str, Any],
        path: Path,
        *,
        world_id: str | None,
        target_world: str | None,
        overwrite: bool,
    ) -> None:
        try:
            job["_phase"] = "preview"
            job["status"] = "running"
            job["stage"] = "正在读取 zip"
            job["progress"] = 5
            data = await asyncio.to_thread(path.read_bytes)
            entries, wrapper = await asyncio.to_thread(_read_zip, data)
            job["files_total"] = len(entries)
            job["stage"] = "正在分析包内容"
            job["progress"] = 20
            preview = await self._analyze(
                job, job["filename"], entries, wrapper,
                world_id=world_id, target_world=target_world, overwrite=overwrite,
            )
            job["preview"] = preview
            job["status"] = "ready"
            job["stage"] = "等待确认"
            job["progress"] = 100
        except AppError as exc:
            job["status"] = "failed"
            job["stage"] = "失败"
            job["error_code"] = exc.code
            job["error"] = exc.message
            job["progress"] = 100
        except Exception as exc:  # noqa: BLE001 - 后台任务兜底
            job["status"] = "failed"
            job["stage"] = "失败"
            job["error_code"] = E_BAD_REQUEST
            job["error"] = f"分析 zip 失败：{exc}"
            job["progress"] = 100

    @staticmethod
    def _preview_progress(job: dict[str, Any], done: int, total: int) -> None:
        total = max(total, 1)
        job["files_done"] = done
        job["files_total"] = total
        job["progress"] = 20 + int(70 * min(done, total) / total)
        job["stage"] = f"正在分析（{done}/{total}）"

    async def _analyze(
        self,
        job: dict[str, Any],
        filename: str,
        entries: list[tuple[str, bytes]],
        wrapper: str,
        *,
        world_id: str | None,
        target_world: str | None,
        overwrite: bool,
    ) -> dict[str, Any]:
        by_path = {path: raw for path, raw in entries}
        md_paths, card_paths, config_paths, skipped = _classify_paths(by_path)

        config = self._parse_config(by_path, config_paths)
        total_steps = max(len(md_paths) + len(card_paths), 1)
        job["files_total"] = total_steps
        errors: list[dict[str, str]] = []
        md_preview: list[dict[str, Any]] = []
        if md_paths or config_paths:
            if not md_paths and not card_paths:
                raise AppError(E_BAD_REQUEST, "zip 里只有 world.json，没有可导入的 md 或角色卡")
            explicit = (world_id or "").strip()
            wid = check_world_id(explicit) if explicit else _derive_world_id(filename, wrapper, config)
            exists = any(w["world_id"] == wid for w in self._world.list_worlds())
            names_seen: set[str] = set()
            for idx, path in enumerate(md_paths, start=1):
                item = self._preview_md_item(path, by_path[path], skipped, errors, names_seen)
                if item is not None:
                    md_preview.append(item)
                self._preview_progress(job, idx, total_steps)
            cards = await self._preview_cards(
                wid, by_path, card_paths, skipped, errors,
                job=job, base_done=len(md_paths), total_steps=total_steps,
            )
            return {
                "kind": "world",
                "world_id": wid,
                "world_name": config["name"] or "",
                "world_exists": exists,
                "overwrite": bool(overwrite),
                "world_config": {
                    "name": config["name"],
                    "default_scene": config["default_scene"],
                    "style": config["style"],
                    "demo_cards": config["demo_cards"],
                },
                "md": md_preview,
                "cards": cards,
                "skipped": skipped,
                "errors": errors,
                "zip": {"filename": filename, "wrapper": wrapper, "file_count": len(entries)},
            }
        if card_paths:
            wid = check_world_id(target_world)
            worlds = self._world.list_worlds()
            row = next((w for w in worlds if w["world_id"] == wid), None)
            if row is None:
                raise AppError(E_BAD_REQUEST, f"世界不存在：{wid}")
            cards = await self._preview_cards(
                wid, by_path, card_paths, skipped, errors,
                job=job, base_done=0, total_steps=total_steps,
            )
            return {
                "kind": "cards",
                "world_id": wid,
                "world_name": row.get("name") or "",
                "world_exists": True,
                "overwrite": bool(overwrite),
                "world_config": None,
                "md": [],
                "cards": cards,
                "skipped": skipped,
                "errors": errors,
                "zip": {"filename": filename, "wrapper": wrapper, "file_count": len(entries)},
            }
        raise AppError(
            E_BAD_REQUEST,
            "zip 里没有可导入的内容（支持世界观的 .md / world.json，或角色卡 .sik / .png / .json / .charx）",
        )

    def _preview_md_item(
        self,
        path: str,
        raw: bytes,
        skipped: list[dict[str, str]],
        errors: list[dict[str, str]],
        names_seen: set[str],
    ) -> dict[str, Any] | None:
        base = path.rsplit("/", 1)[-1]
        item: dict[str, Any] = {
            "file": path, "name": base, "ok": True, "entry_count": 0, "error": None,
        }
        try:
            name = safe_md_name(base)
        except AppError as exc:
            errors.append({"file": path, "code": exc.code, "message": exc.message})
            item.update({"ok": False, "error": exc.message})
            return item
        item["name"] = name
        if name in names_seen:
            msg = f"zip 内有多个同名的世界书文件：{name}，已跳过"
            errors.append({"file": path, "code": E_BAD_REQUEST, "message": msg})
            item.update({"ok": False, "error": msg})
            return item
        if len(raw) > MAX_MD_BYTES:
            msg = f"{name} 超过 2MB"
            errors.append({"file": path, "code": E_TOO_LARGE, "message": msg})
            item.update({"ok": False, "error": msg})
            return item
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            msg = f"{name} 不是 UTF-8 文本"
            errors.append({"file": path, "code": E_BAD_JSON, "message": msg})
            item.update({"ok": False, "error": msg})
            return item
        if not text.strip():
            skipped.append({"file": path, "reason": "空文件"})
            return None
        names_seen.add(name)
        try:
            entries = parse_markdown(text, name)
        except AppError as exc:
            errors.append({"file": path, "code": exc.code, "message": exc.message})
            item.update({"ok": False, "error": exc.message})
            return item
        item["entry_count"] = len(entries)
        return item

    async def _preview_cards(
        self,
        world_id: str,
        by_path: dict[str, bytes],
        paths: list[str],
        skipped: list[dict[str, str]],
        errors: list[dict[str, str]],
        *,
        job: dict[str, Any],
        base_done: int,
        total_steps: int,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for idx, path in enumerate(paths, start=1):
            base = path.rsplit("/", 1)[-1]
            raw = by_path[path]
            try:
                low = base.lower()
                if low.endswith(".sik"):
                    card, _assets = unpack_sik(raw)
                    fmt = "sik"
                else:
                    card, _assets, _source, fmt = self._parse_card_file(base, path, raw, by_path)
                existing = await self._sik.find_duplicate(card)
                old_world = (existing.get("world_id") or "demo") if existing else None
                duplicate = bool(existing and old_world == world_id)
                moved_from = None if (not existing or duplicate) else old_world
                results.append({
                    "file": path,
                    "ok": True,
                    "card_id": card.meta.card_id,
                    "name": card.meta.name,
                    "format": fmt,
                    "identity": card.profile.identity,
                    "has_avatar": bool(card.assets.avatar),
                    "duplicate": duplicate,
                    "moved_from": moved_from,
                    "error": None,
                    "message": None,
                })
            except AppError as exc:
                if exc.code == E_NO_CHARA and path.lower().endswith(".png"):
                    skipped.append({
                        "file": path,
                        "reason": "PNG 里没有角色卡数据，作为普通图片跳过",
                    })
                else:
                    errors.append({"file": path, "code": exc.code, "message": exc.message})
                    results.append({
                        "file": path, "ok": False, "card_id": None, "name": None,
                        "format": None, "identity": "", "has_avatar": False,
                        "duplicate": False, "moved_from": None,
                        "error": exc.code, "message": exc.message,
                    })
            self._preview_progress(job, base_done + idx, total_steps)
        return results

    async def start_commit(
        self,
        task_id: str,
        *,
        world_id: str | None = None,
        target_world: str | None = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """确认预览后启动后台导入。"""
        job = self._jobs.get(task_id)
        if job is None:
            raise NotFoundError(E_IMPORT_TASK_NOT_FOUND, "导入任务不存在")
        if job["status"] in ("committing", "done"):
            return self._snapshot(job)
        if job["status"] == "failed":
            if job.get("_phase") == "commit" and job.get("_zip_path"):
                job["status"] = "ready"
            else:
                raise AppError(E_BAD_REQUEST, job.get("error") or "导入任务已失败，请重新上传")
        if job["status"] != "ready":
            raise AppError(E_BAD_REQUEST, "导入任务尚未分析完成，请稍候")
        options = job.get("_options") or {}
        wid = world_id if world_id is not None else options.get("world_id")
        twid = target_world if target_world is not None else options.get("target_world")
        ov = bool(overwrite) or bool(options.get("overwrite"))
        job["_phase"] = "commit"
        job["status"] = "committing"
        job["stage"] = "正在导入"
        job["progress"] = 5
        job["error"] = None
        job["error_code"] = None
        job["_task"] = asyncio.create_task(
            self._run_commit(job, world_id=wid, target_world=twid, overwrite=ov)
        )
        return self._snapshot(job)

    async def _run_commit(
        self,
        job: dict[str, Any],
        *,
        world_id: str | None,
        target_world: str | None,
        overwrite: bool,
    ) -> None:
        path = Path(job.get("_zip_path") or "")
        try:
            data = await asyncio.to_thread(path.read_bytes)

            def progress_cb(done: int, total: int) -> None:
                total = max(total, 1)
                job["files_done"] = done
                job["files_total"] = total
                job["progress"] = 10 + int(85 * min(done, total) / total)
                job["stage"] = f"正在导入（{done}/{total}）"

            result = await self.import_zip(
                job["filename"], data, world_id=world_id, target_world=target_world,
                overwrite=overwrite, progress_cb=progress_cb,
            )
            job["result"] = result
            job["status"] = "done"
            job["stage"] = "导入完成"
            job["progress"] = 100
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        except AppError as exc:
            job["status"] = "failed"
            job["stage"] = "失败"
            job["error_code"] = exc.code
            job["error"] = exc.message
            job["progress"] = 100
        except Exception as exc:  # noqa: BLE001 - 后台任务兜底
            job["status"] = "failed"
            job["stage"] = "失败"
            job["error_code"] = E_BAD_REQUEST
            job["error"] = f"导入失败：{exc}"
            job["progress"] = 100

    def get_task(self, task_id: str) -> dict[str, Any]:
        job = self._jobs.get(task_id)
        if job is None:
            raise NotFoundError(E_IMPORT_TASK_NOT_FOUND, "导入任务不存在")
        return self._snapshot(job)

    # ---- 入口 ----

    async def import_zip(
        self,
        filename: str,
        data: bytes,
        *,
        world_id: str | None = None,
        target_world: str | None = None,
        overwrite: bool = False,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        entries, wrapper = _read_zip(data)
        by_path = {path: raw for path, raw in entries}
        md_paths, card_paths, config_paths, skipped = _classify_paths(by_path)
        config = self._parse_config(by_path, config_paths)

        if md_paths or config_paths:
            if not md_paths and not card_paths:
                raise AppError(E_BAD_REQUEST, "zip 里只有 world.json，没有可导入的 md 或角色卡")
            return await self._import_world_package(
                filename, wrapper, by_path, md_paths, card_paths, config,
                world_id=world_id, overwrite=overwrite, skipped=skipped,
                file_count=len(entries), progress_cb=progress_cb,
            )
        if card_paths:
            return await self._import_card_package(
                filename, wrapper, by_path, card_paths, target_world=target_world,
                skipped=skipped, file_count=len(entries), progress_cb=progress_cb,
            )
        raise AppError(
            E_BAD_REQUEST,
            "zip 里没有可导入的内容（支持世界观的 .md / world.json，或角色卡 .sik / .png / .json / .charx）",
        )

    # ---- 世界包 ----
    async def _import_world_package(
        self, zip_name: str, wrapper: str, by_path: dict[str, bytes],
        md_paths: list[str], card_paths: list[str], config: dict[str, Any],
        *, world_id: str | None, overwrite: bool, skipped: list[dict[str, str]],
        file_count: int, progress_cb: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        explicit = (world_id or "").strip()
        wid = check_world_id(explicit) if explicit else _derive_world_id(zip_name, wrapper, config)
        existing = any(w["world_id"] == wid for w in self._world.list_worlds())
        if existing and not overwrite:
            raise AppError(
                E_BAD_REQUEST,
                f"世界已存在：{wid}（勾选覆盖后可重试，或用新的世界 id 导入）",
            )
        world_created = False
        if not existing:
            self._world.create_world(
                wid,
                name=config["name"] or "",
                default_scene=config["default_scene"] or "",
                style=config["style"] or "",
                starter=False,
            )
            world_created = True

        errors: list[dict[str, str]] = []
        md_imported: list[dict[str, Any]] = []
        names_seen: set[str] = set()
        for path in md_paths:
            raw = by_path[path]
            base = path.rsplit("/", 1)[-1]
            try:
                name = safe_md_name(base)
            except AppError as exc:
                errors.append({"file": path, "code": exc.code, "message": exc.message})
                continue
            if name in names_seen:
                errors.append({
                    "file": path, "code": E_BAD_REQUEST,
                    "message": f"zip 内有多个同名的世界书文件：{name}，已跳过",
                })
                continue
            if len(raw) > MAX_MD_BYTES:
                errors.append({"file": path, "code": E_TOO_LARGE, "message": f"{name} 超过 2MB"})
                continue
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                errors.append({"file": path, "code": E_BAD_JSON, "message": f"{name} 不是 UTF-8 文本"})
                continue
            if not text.strip():
                skipped.append({"file": path, "reason": "空文件"})
                continue
            try:
                row = self._world.import_markdown(wid, name, text, overwrite=overwrite)
            except AppError as exc:
                errors.append({"file": path, "code": exc.code, "message": exc.message})
                continue
            names_seen.add(name)
            md_imported.append({"file": name, "entry_count": row.get("entry_count", 0)})

        changes: dict[str, Any] = {}
        for key in ("name", "default_scene", "style"):
            if config[key] is not None:
                changes[key] = config[key]
        if config["demo_cards"] is not None:
            changes["demo_cards"] = config["demo_cards"]
        if changes:
            self._world.update_world_config(wid, **changes)

        total_steps = max(len(md_paths) + len(card_paths), 1)
        if progress_cb is not None:
            progress_cb(len(md_paths), total_steps)
        cards = await self._import_cards(
            wid, by_path, card_paths, zip_name, errors, skipped,
            on_item=(
                (lambda done: progress_cb(len(md_paths) + done, total_steps))
                if progress_cb is not None
                else None
            ),
        )
        world_row = next(
            (w for w in self._world.list_worlds() if w["world_id"] == wid), None,
        )
        return {
            "kind": "world",
            "world_id": wid,
            "world_created": world_created,
            "world_overwritten": bool(existing and overwrite),
            "world": world_row,
            "md_imported": md_imported,
            "cards": cards,
            "skipped": skipped,
            "errors": errors,
            "zip": {"filename": zip_name, "wrapper": wrapper, "file_count": file_count},
        }

    # ---- 角色卡包 ----
    async def _import_card_package(
        self, zip_name: str, wrapper: str, by_path: dict[str, bytes],
        card_paths: list[str], *, target_world: str | None,
        skipped: list[dict[str, str]], file_count: int,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        wid = check_world_id(target_world)
        if not any(w["world_id"] == wid for w in self._world.list_worlds()):
            raise AppError(E_BAD_REQUEST, f"世界不存在：{wid}")
        errors: list[dict[str, str]] = []
        total_steps = max(len(card_paths), 1)
        cards = await self._import_cards(
            wid, by_path, card_paths, zip_name, errors, skipped,
            on_item=(
                (lambda done: progress_cb(done, total_steps))
                if progress_cb is not None
                else None
            ),
        )
        return {
            "kind": "cards",
            "world_id": wid,
            "world_created": False,
            "world_overwritten": False,
            "world": None,
            "md_imported": [],
            "cards": cards,
            "skipped": skipped,
            "errors": errors,
            "zip": {"filename": zip_name, "wrapper": wrapper, "file_count": file_count},
        }

    # ---- 角色卡 ----
    async def _import_cards(
        self, world_id: str, by_path: dict[str, bytes], paths: list[str],
        zip_name: str, errors: list[dict[str, str]], skipped: list[dict[str, str]],
        on_item: Callable[[int], None] | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for idx, path in enumerate(paths, start=1):
            raw = by_path[path]
            base = path.rsplit("/", 1)[-1]
            try:
                row = await self._import_one_card(world_id, path, base, raw, zip_name, by_path)
            except AppError as exc:
                # 普通 PNG（立绘/素材）不是错误，按跳过处理（原生 JSON 卡的素材可能就在旁边）
                if exc.code == E_NO_CHARA and path.lower().endswith(".png"):
                    skipped.append({
                        "file": path,
                        "reason": "PNG 里没有角色卡数据，作为普通图片跳过",
                    })
                    continue
                errors.append({"file": path, "code": exc.code, "message": exc.message})
                results.append({
                    "file": path, "ok": False, "error": exc.code, "message": exc.message,
                })
                continue
            results.append({"file": path, "ok": True, **row})
            if on_item is not None:
                on_item(idx)
        return results

    async def _import_one_card(
        self, world_id: str, path: str, filename: str, raw: bytes,
        zip_name: str, by_path: dict[str, bytes],
    ) -> dict[str, Any]:
        low = filename.lower()
        origin_ref = {"filename": path, "zip": zip_name}
        if low.endswith(".sik"):
            meta = await self._sik.import_bytes(
                raw, world_id=world_id, source="import", origin_ref=origin_ref,
            )
            return self._card_meta(meta, format="sik")

        card, assets, source, fmt = self._parse_card_file(filename, path, raw, by_path)
        container = self._sik.pack_to_bytes(card, assets)
        meta = await self._sik.import_bytes(
            container, world_id=world_id, source=source, origin_ref=origin_ref,
        )
        return self._card_meta(meta, format=fmt)

    def _parse_card_file(
        self, filename: str, path: str, raw: bytes, by_path: dict[str, bytes],
    ) -> tuple[SikCard, dict[str, bytes] | None, str, str]:
        """解析单个角色卡文件（不落库）；返回 (card, assets, source, format)。"""
        low = filename.lower()
        if low.endswith(".png"):
            if not is_png(raw):
                raise AppError(E_BAD_JSON, "PNG 文件已损坏或不是图片")
            keyword, root = extract_png_card(raw)  # 无 chara/ccv3 → E_NO_CHARA
            card = convert_st_card(root, format="png", keyword=keyword, filename=filename)
            assets: dict[str, bytes] | None = None
            if len(raw) <= MAX_ASSET_BYTES:
                card = card.model_copy(update={"assets": SikAssets(avatar=AVATAR_NAME)})
                assets = {AVATAR_NAME: raw}
            source = "translated"
            fmt = "png"
        elif low.endswith(".json"):
            obj = _load_json(filename, raw)
            if str(obj.get("schema") or "").startswith("sik-character"):
                card, assets = self._native_card(obj, path, by_path)
                source = "import"
                fmt = "sik-json"
            elif _looks_like_st_card(obj):
                card = convert_st_card(obj, format="json", filename=filename)
                assets = None
                source = "translated"
                fmt = "json"
            else:
                raise AppError(
                    E_UNSUPPORTED_SPEC,
                    "不认识的 JSON 文件（既不是 SIK 角色卡，也不是酒馆角色卡）",
                )
        else:
            card, info = parse_external_card(filename, raw)
            assets = None
            source = "translated"
            fmt = str(info.get("format") or "charx")

        card.meta.card_id = card_id_for(
            card.model_dump(by_alias=True, mode="json"), card.meta.name,
        )
        return card, assets, source, fmt

    @staticmethod
    def _card_meta(meta: dict[str, Any], *, format: str) -> dict[str, Any]:
        return {
            "card_id": meta.get("card_id"),
            "name": meta.get("name"),
            "format": format,
            "duplicate": bool(meta.get("duplicate")),
            "moved_from": meta.get("moved_from"),
        }

    @staticmethod
    def _native_card(
        obj: dict[str, Any], path: str, by_path: dict[str, bytes],
    ) -> tuple[SikCard, dict[str, bytes]]:
        """SIK 原生卡 JSON（`schema: sik-character`）；同目录的素材文件按名字带上。"""
        try:
            card = SikCard.model_validate(obj)
        except Exception as exc:  # noqa: BLE001 - 统一报卡字段不合规
            raise AppError(E_BAD_JSON, "SIK 角色卡字段不合规") from exc
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        assets: dict[str, bytes] = {}

        def sibling(name: str) -> tuple[str, bytes] | None:
            base = _basename(name)
            if not base or base.startswith("."):
                return None
            key = f"{folder}/{base}" if folder else base
            data = by_path.get(key)
            return (base, data) if data is not None else None

        avatar: str | None = None
        extra: list[str] = []
        if card.assets.avatar:
            found = sibling(card.assets.avatar)
            if found is not None:
                avatar, data = found
                assets[avatar] = data
        for name in card.assets.extra:
            found = sibling(name)
            if found is None:
                continue
            base, data = found
            if base not in assets:
                assets[base] = data
                extra.append(base)
        card = card.model_copy(deep=True)
        card.assets = SikAssets(avatar=avatar, extra=extra)
        return card, assets
