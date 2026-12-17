"""ZIP 导入预览 + 后台异步任务单测。

覆盖：
- 预览世界包（带 wrapper）：不落盘、返回 kind/world_id/md 条目数/卡预览/跳过；
- 预览已存在世界并给出 world_exists；commit 未覆盖失败后可用 overwrite 重试成功；
- 预览角色卡包（目标世界校验、普通 PNG 跳过）与不存在的目标世界；
- 预览后的重复检测（duplicate）；坏 zip 任务失败；未知任务 E_IMPORT_TASK_NOT_FOUND；
- 路由 POST /zip/preview、GET /zip/tasks/{id}、POST /zip/commit 全流程。
"""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import time
import zipfile
from pathlib import Path

import pytest
from fastapi import UploadFile

from src.api.routes.importer import (
    ImportCommitIn,
    commit_zip as commit_zip_route,
    preview_task as preview_task_route,
    preview_zip as preview_zip_route,
)
from src.core import db
from src.core.exceptions import E_IMPORT_TASK_NOT_FOUND, NotFoundError
from src.persistence.sqlite_sik_repo import SqliteSikRepo
from src.services.importer_service.service import ZipImporter
from src.services.sik_service.service import SikService
from src.services.world_service.service import WorldService

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


class FakeContainer:
    def __init__(self, importer: ZipImporter) -> None:
        self.importer = importer


@pytest.fixture()
def env(tmp_path: Path):
    db_path = tmp_path / "sik.db"
    conn = sqlite3.connect(db_path)
    try:
        for sql_file in sorted(MIGRATIONS.glob("*.sql")):
            conn.executescript(sql_file.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()
    db.init_engine(db_path)
    worlds = tmp_path / "worlds"
    worlds.mkdir()
    repo = SqliteSikRepo()
    world = WorldService(worlds)
    world.create_world("demo", "测试世界")
    sik = SikService(repo, worlds)
    importer = ZipImporter(world, sik, tmp_dir=tmp_path / "importer-tmp")
    try:
        yield importer, world, sik, tmp_path
    finally:
        asyncio.run(db.dispose())


def _zip(files: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _st_json(name: str = "码头工") -> str:
    return json.dumps({
        "spec": "chara_card_v2",
        "spec_version": "2.0",
        "data": {
            "name": name,
            "description": f"在港口扛了十年货的老手，名叫{name}。",
            "personality": "寡言、实在",
            "scenario": "黄昏的码头",
            "first_mes": "「要搭把手吗？」",
            "mes_example": "",
            "tags": ["码头"],
            "talkativeness": 0,
        },
    }, ensure_ascii=False)


def _world_zip(*, world_id: str = "preview-world", wrapper: str = "preview-pack") -> bytes:
    return _zip({
        f"{wrapper}/world.json": json.dumps({
            "world_id": world_id,
            "name": "预览世界",
            "default_scene": "码头",
            "style": "海港",
            "demo_cards": ["dock"],
        }, ensure_ascii=False),
        f"{wrapper}/01-设定.md": "# 预览世界\n\n## 码头\n\n海风很大。\n\n## 仓库\n\n堆满木箱。\n",
        f"{wrapper}/cards/dock.json": _st_json("码头工"),
        f"{wrapper}/notes.txt": "忽略我",
    })


async def _wait(importer: ZipImporter, task_id: str, *, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        task = importer.get_task(task_id)
        if task["status"] in ("ready", "done", "failed"):
            return task
        if time.monotonic() > deadline:
            raise AssertionError(f"task stuck: {task}")
        await asyncio.sleep(0.01)


def test_preview_world_package_then_commit(env):
    importer, world, sik, _ = env

    async def scenario():
        snap = await importer.start_preview("preview.zip", _world_zip())
        assert snap["status"] in ("queued", "running")
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "ready", task
        preview = task["preview"]
        assert preview["kind"] == "world"
        assert preview["world_id"] == "preview-world"
        assert preview["world_exists"] is False
        assert preview["world_name"] == "预览世界"
        assert preview["world_config"]["style"] == "海港"
        assert preview["zip"]["wrapper"] == "preview-pack"
        assert preview["zip"]["file_count"] == 4
        assert [m["name"] for m in preview["md"]] == ["01-设定.md"]
        md_item = preview["md"][0]
        assert md_item["ok"] is True and md_item["entry_count"] >= 1
        assert preview["cards"][0]["ok"] is True
        assert preview["cards"][0]["name"] == "码头工"
        assert preview["cards"][0]["has_avatar"] is False
        assert preview["cards"][0]["duplicate"] is False
        assert preview["skipped"] == [{"file": "notes.txt", "reason": "不支持的文件类型"}]
        # 预览不落盘
        assert all(w["world_id"] != "preview-world" for w in world.list_worlds())

        snap = await importer.start_commit(snap["task_id"])
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "done", task
        result = task["result"]
        assert result["kind"] == "world"
        assert result["world_id"] == "preview-world"
        assert result["world_created"] is True
        assert result["md_imported"][0]["entry_count"] == md_item["entry_count"]
        assert result["cards"][0]["ok"] is True
        assert any(w["world_id"] == "preview-world" for w in world.list_worlds())
        cards = await sik.list_cards(world_id="preview-world")
        assert len(cards) == 1 and cards[0]["name"] == "码头工"

    asyncio.run(scenario())


def test_preview_world_exists_and_commit_retry_with_overwrite(env):
    importer, world, sik, _ = env
    world.create_world("preview-world", "已有世界")

    async def scenario():
        snap = await importer.start_preview("preview.zip", _world_zip())
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "ready"
        assert task["preview"]["world_exists"] is True

        snap = await importer.start_commit(task["task_id"], overwrite=False)
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "failed"
        assert task["error_code"] == "E_BAD_REQUEST"
        assert "世界已存在" in task["error"]

        snap = await importer.start_commit(task["task_id"], overwrite=True)
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "done", task
        assert task["result"]["world_overwritten"] is True

    asyncio.run(scenario())


def test_preview_cards_package_target_world(env):
    importer, world, sik, _ = env
    data = _zip({
        "cards/dock.json": _st_json("码头工"),
        "cover.png": b"\x89PNG\r\n\x1a\n not really",
    })

    async def scenario():
        snap = await importer.start_preview("cards.zip", data, target_world="demo")
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "ready", task
        preview = task["preview"]
        assert preview["kind"] == "cards"
        assert preview["world_id"] == "demo"
        assert preview["world_name"] == "测试世界"
        assert preview["md"] == []
        assert preview["cards"][0]["name"] == "码头工"
        assert preview["cards"][0]["format"] == "json"
        assert preview["skipped"][0]["file"] == "cover.png"
        assert await sik.list_cards(world_id="demo") == []

        snap = await importer.start_commit(task["task_id"], target_world="demo")
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "done", task
        assert task["result"]["kind"] == "cards"
        cards = await sik.list_cards(world_id="demo")
        assert len(cards) == 1 and cards[0]["card_id"].startswith("st_")

    asyncio.run(scenario())


def test_preview_card_package_missing_world_fails(env):
    importer, world, sik, _ = env

    async def scenario():
        snap = await importer.start_preview(
            "cards.zip", _zip({"a.json": _st_json()}), target_world="nowhere",
        )
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "failed"
        assert task["error_code"] == "E_BAD_REQUEST"
        assert task["error"] == "世界不存在：nowhere"

    asyncio.run(scenario())


def test_duplicate_preview_bad_zip_and_unknown_task(env):
    importer, world, sik, _ = env

    async def scenario():
        snap = await importer.start_preview(
            "cards1.zip", _zip({"a.json": _st_json("码头工")}), target_world="demo",
        )
        task = await _wait(importer, snap["task_id"])
        snap = await importer.start_commit(task["task_id"])
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "done"
        card_id = task["result"]["cards"][0]["card_id"]

        # 第二次相同内容 → 预览标 duplicate
        snap = await importer.start_preview(
            "cards2.zip", _zip({"b.json": _st_json("码头工")}), target_world="demo",
        )
        task = await _wait(importer, snap["task_id"])
        card = task["preview"]["cards"][0]
        assert card["duplicate"] is True and card["card_id"] == card_id
        snap = await importer.start_commit(task["task_id"])
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "done"
        assert task["result"]["cards"][0]["duplicate"] is True
        assert len(await sik.list_cards(world_id="demo")) == 1

        # 坏 zip
        snap = await importer.start_preview("bad.zip", b"not a zip")
        task = await _wait(importer, snap["task_id"])
        assert task["status"] == "failed"
        assert task["error"] == "不是合法的 zip 压缩包"

        # 未知任务
        with pytest.raises(NotFoundError) as exc:
            importer.get_task("imp_missing")
        assert exc.value.code == E_IMPORT_TASK_NOT_FOUND
        with pytest.raises(NotFoundError) as exc:
            await importer.start_commit("imp_missing")
        assert exc.value.code == E_IMPORT_TASK_NOT_FOUND

    asyncio.run(scenario())


def test_routes_preview_task_commit(env):
    importer, world, sik, _ = env
    c = FakeContainer(importer)

    async def scenario():
        upload = UploadFile(
            file=io.BytesIO(_world_zip(world_id="route-world")), filename="route.zip",
        )
        body = await preview_zip_route(
            file=upload, world_id=None, target_world=None, overwrite=False, c=c,
        )
        assert body["ok"] is True and body["task_id"].startswith("imp_")
        task_id = body["task_id"]

        poll = body
        for _ in range(500):
            poll = await preview_task_route(task_id, c=c)
            if poll["status"] in ("ready", "done", "failed"):
                break
            await asyncio.sleep(0.01)
        assert poll["status"] == "ready" and poll["preview"]["kind"] == "world"

        body = await commit_zip_route(ImportCommitIn(task_id=task_id, overwrite=False), c=c)
        assert body["status"] in ("committing", "done")
        for _ in range(500):
            poll = await preview_task_route(task_id, c=c)
            if poll["status"] in ("done", "failed"):
                break
            await asyncio.sleep(0.01)
        assert poll["status"] == "done", poll
        assert poll["result"]["world_id"] == "route-world"
        assert any(w["world_id"] == "route-world" for w in world.list_worlds())

    asyncio.run(scenario())
