"""世界书闭环：新建世界、导入 md、条目带正文、.sik 导出。"""

from __future__ import annotations

import asyncio
import io

import pytest
from fastapi import UploadFile

from src.api.routes.sik import export_card
from src.api.routes.world import CreateWorldIn, create_world, get_world, import_markdown
from src.core.exceptions import AppError
from src.services.world_service.service import WorldService, safe_md_name


class FakeContainer:
    def __init__(self, world: WorldService) -> None:
        self.world = world


class FakeSik:
    def __init__(self, meta: dict | None) -> None:
        self.meta = meta

    async def meta_of(self, card_id: str):
        return self.meta


class FakeSikContainer:
    def __init__(self, meta: dict | None) -> None:
        self.sik = FakeSik(meta)


def _md(title: str = "杂记", body: str = "## 城门\n守门的换成了生面孔。\n") -> bytes:
    return f"---\ntitle: {title}\nimportance: 4\ntags: [传闻, 城门]\n---\n\n{body}".encode("utf-8")


def test_create_world_and_list(tmp_path) -> None:
    ws = WorldService(tmp_path)
    row = ws.create_world("newland", "新风原")
    assert row["world_id"] == "newland"
    assert row["name"] == "新风原"
    assert row["file_count"] == 1
    assert row["entry_count"] >= 1
    assert (tmp_path / "newland" / "cards").is_dir()
    assert any(w["world_id"] == "newland" for w in ws.list_worlds())


def test_create_world_duplicate_rejected(tmp_path) -> None:
    ws = WorldService(tmp_path)
    ws.create_world("newland", "新风原")
    with pytest.raises(AppError):
        ws.create_world("newland", "另一个")


def test_import_markdown_and_overwrite(tmp_path) -> None:
    ws = WorldService(tmp_path)
    ws.create_world("newland", "新风原")
    raw = ("---\ntitle: 风原志\nimportance: 4\ntags: [风, 原文]\n---\n\n"
           "## 风\n一年只刮两场。\n\n## 集市\n每旬开一次。\n")
    row = ws.import_markdown("newland", "风原志.md", raw)
    assert row["file"] == "风原志.md"
    assert row["entry_count"] == 2
    assert (tmp_path / "newland" / "风原志.md").is_file()
    with pytest.raises(AppError):
        ws.import_markdown("newland", "风原志.md", raw)
    row2 = ws.import_markdown("newland", "风原志.md", raw + "\n## 新篇\n新增。\n",
                              overwrite=True)
    assert row2["entry_count"] == 3


def test_safe_md_name() -> None:
    assert safe_md_name("../x.md") == "x.md"
    assert safe_md_name("C:\\tmp\\y.md") == "y.md"
    for bad in ("notes.txt", ".md", "bad?.md", "noext"):
        with pytest.raises(AppError):
            safe_md_name(bad)


def test_route_create_world_and_get_entries(tmp_path) -> None:
    ws = WorldService(tmp_path)
    c = FakeContainer(ws)
    res = asyncio.run(create_world(CreateWorldIn(world_id="newland", name="新风原"), c=c))
    assert res["ok"] is True
    assert res["world"]["world_id"] == "newland"
    with pytest.raises(AppError):
        asyncio.run(create_world(CreateWorldIn(world_id="newland", name="dup"), c=c))
    with pytest.raises(AppError):
        asyncio.run(create_world(CreateWorldIn(world_id="坏 世界", name="x"), c=c))
    got = asyncio.run(get_world("newland", c=c))
    assert got["entries"]
    assert "body" in got["entries"][0]


def test_route_import_md(tmp_path) -> None:
    ws = WorldService(tmp_path)
    ws.create_world("newland", "新风原")
    c = FakeContainer(ws)
    upload = UploadFile(file=io.BytesIO(_md()), filename="杂记.md")
    res = asyncio.run(import_markdown("newland", file=upload, overwrite=False, c=c))
    assert res["ok"] is True
    assert res["file"] == "杂记.md"
    assert res["entry_count"] == 1
    upload2 = UploadFile(file=io.BytesIO(_md()), filename="杂记.md")
    with pytest.raises(AppError):
        asyncio.run(import_markdown("newland", file=upload2, overwrite=False, c=c))
    got = asyncio.run(get_world("newland", c=c))
    titles = [e["title"] for e in got["entries"]]
    assert "城门" in titles


def test_export_card_returns_sik_bytes(tmp_path) -> None:
    path = tmp_path / "hero.sik"
    path.write_bytes(b"SIKK\x00\x01test-bytes")
    c = FakeSikContainer({"file_path": str(path)})
    resp = asyncio.run(export_card("hero", c=c))
    assert resp.status_code == 200
    assert resp.body == b"SIKK\x00\x01test-bytes"
    assert 'filename="hero.sik"' in resp.headers["content-disposition"]
