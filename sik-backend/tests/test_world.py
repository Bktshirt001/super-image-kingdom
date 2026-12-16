"""世界观解析单测：front matter、`## ` 切块、三层加载的 core / search。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from src.services.world_service.service import (
    DEMO_CORE,
    WorldService,
    parse_front_matter,
    parse_markdown,
)

DOC = """---
title: 灰港概览
tags: [地点, 港口]
importance: 5
---

灰港是北境唯一的不冻港。

## 灯塔

灯塔只在夜里点亮，守塔人姓维尔。

## 码头规矩

卸货先给三成，剩下月底结。
"""

LOW_DOC = """---
title: 闲话
importance: 2
tags: [传闻]
---

## 酒馆传言

有人说断桨酒馆的地窖里关过东西。
"""


def test_parse_front_matter_returns_meta_and_body() -> None:
    meta, body = parse_front_matter(DOC)
    assert meta["title"] == "灰港概览"
    assert meta["tags"] == ["地点", "港口"]
    assert meta["importance"] == "5"   # front matter 标量保持字符串，parse_markdown 再转 int
    assert body.lstrip().startswith("灰港是北境")


def test_parse_markdown_splits_preamble_and_blocks() -> None:
    entries = parse_markdown(DOC, "01-port.md")
    assert len(entries) == 3
    assert entries[0].title == "灰港概览"      # 前言块用文件 title
    assert entries[1].title == "灯塔"
    assert entries[2].title == "码头规矩"
    assert entries[0].importance == 5           # importance 是文件级
    assert all(e.file == "01-port.md" for e in entries)


def test_parse_markdown_without_front_matter_falls_back_to_filename() -> None:
    entries = parse_markdown("## 只有一块\n\n内容。\n", "raw.md")
    assert entries[0].title == "只有一块"
    assert entries[0].importance == 3


def _write_world(tmp_path: Path) -> Path:
    world = tmp_path / "greyhaven"
    world.mkdir()
    (world / "01-port.md").write_text(DOC, encoding="utf-8")
    (world / "02-gossip.md").write_text(LOW_DOC, encoding="utf-8")
    return world


def test_load_core_only_high_importance(tmp_path: Path) -> None:
    _write_world(tmp_path)
    service = WorldService(worlds_dir=tmp_path)
    core = asyncio.run(service.load_core("greyhaven"))
    assert "灰港概览" in core
    assert "灯塔" in core
    assert "酒馆传言" not in core      # importance 2 < CORE_IMPORTANCE


def test_load_core_falls_back_to_demo(tmp_path: Path) -> None:
    service = WorldService(worlds_dir=tmp_path)
    assert asyncio.run(service.load_core("nope")) == DEMO_CORE


def test_search_ranks_by_hits(tmp_path: Path) -> None:
    _write_world(tmp_path)
    service = WorldService(worlds_dir=tmp_path)
    hits = asyncio.run(service.search("greyhaven", "灯塔几点亮", limit=3))
    assert hits
    assert hits[0]["title"] == "灯塔"
    assert hits[0]["relevance"] > 0
    assert "body" in hits[0] and "summary" in hits[0]


def test_search_matches_low_importance_entries_too(tmp_path: Path) -> None:
    _write_world(tmp_path)
    service = WorldService(worlds_dir=tmp_path)
    hits = asyncio.run(service.search("greyhaven", "地窖 传言", limit=5))
    assert any(h["title"] == "酒馆传言" for h in hits)


def test_search_empty_query_returns_nothing(tmp_path: Path) -> None:
    service = WorldService(worlds_dir=tmp_path)
    assert asyncio.run(service.search("greyhaven", "", limit=3)) == []
