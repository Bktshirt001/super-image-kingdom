"""世界配置 world.json：换游戏时默认场景/体裁/快速开局卡都按世界走。"""

from __future__ import annotations

import asyncio
import json

import pytest

from src.api.routes.world import CreateWorldIn, UpdateWorldIn, create_world, get_world, update_world
from src.core.exceptions import AppError
from src.llm.prompt_loader import render
from src.services.world_service.service import WorldService


class FakeContainer:
    def __init__(self, world: WorldService) -> None:
        self.world = world


def test_world_config_defaults_when_missing(tmp_path) -> None:
    ws = WorldService(tmp_path)
    (tmp_path / "empty_world").mkdir()
    assert ws.world_config("empty_world") == {}
    assert ws.default_scene("empty_world") == ""
    assert ws.style("empty_world") == ""
    assert ws.demo_cards("empty_world") == []
    assert ws.demo_cards(None) == []


def test_world_config_reads_world_json(tmp_path) -> None:
    ws = WorldService(tmp_path)
    path = tmp_path / "sci"
    path.mkdir()
    (path / "world.json").write_text(json.dumps({
        "name": "钢铁纪元",
        "default_scene": "第七区 · 维修站",
        "style": "科幻 · 废土",
        "demo_cards": ["a", "b", "a", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m"],
    }, ensure_ascii=False), encoding="utf-8")
    cfg = ws.world_config("sci")
    assert cfg["name"] == "钢铁纪元"
    assert ws.default_scene("sci") == "第七区 · 维修站"
    assert ws.style("sci") == "科幻 · 废土"
    cards = ws.demo_cards("sci")
    assert cards[:3] == ["a", "b", "a"] and len(cards) == 12
    assert ws.default_scene("sci")[:120] == "第七区 · 维修站"


def test_world_config_bad_json_is_empty(tmp_path) -> None:
    ws = WorldService(tmp_path)
    path = tmp_path / "bad"
    path.mkdir()
    (path / "world.json").write_text("{not json", encoding="utf-8")
    assert ws.world_config("bad") == {}
    assert ws.default_scene("bad") == ""


def test_create_world_writes_world_json(tmp_path) -> None:
    ws = WorldService(tmp_path)
    row = ws.create_world("sci", "钢铁纪元", "第七区 · 维修站", "科幻")
    assert row["name"] == "钢铁纪元"
    assert row["default_scene"] == "第七区 · 维修站"
    assert row["style"] == "科幻"
    cfg = json.loads((tmp_path / "sci" / "world.json").read_text(encoding="utf-8"))
    assert cfg == {
        "name": "钢铁纪元",
        "default_scene": "第七区 · 维修站",
        "style": "科幻",
        "demo_cards": [],
    }


def test_update_world_config(tmp_path) -> None:
    ws = WorldService(tmp_path)
    ws.create_world("sci", "钢铁纪元")
    row = ws.update_world_config(
        "sci", default_scene="第七区 · 维修站", style="科幻 · 废土",
        demo_cards=["hero", "hero", "npc", ""],
    )
    assert row["default_scene"] == "第七区 · 维修站"
    assert row["style"] == "科幻 · 废土"
    assert ws.demo_cards("sci") == ["hero", "npc"]
    # 只改名字时其他字段保留
    row2 = ws.update_world_config("sci", name="新钢铁纪元")
    assert row2["name"] == "新钢铁纪元"
    assert row2["default_scene"] == "第七区 · 维修站"
    with pytest.raises(AppError):
        ws.update_world_config("nope", name="x")


def test_list_worlds_reports_scene_style(tmp_path) -> None:
    ws = WorldService(tmp_path)
    ws.create_world("sci", "钢铁纪元", "第七区 · 维修站", "科幻")
    row = next(w for w in ws.list_worlds() if w["world_id"] == "sci")
    assert row["default_scene"] == "第七区 · 维修站"
    assert row["style"] == "科幻"


def test_load_core_prepends_style(tmp_path) -> None:
    ws = WorldService(tmp_path)
    ws.create_world("sci", "钢铁纪元", "第七区 · 维修站", "科幻")
    core = asyncio.run(ws.load_core("sci"))
    assert core.startswith("世界体裁：科幻\n")
    # 没有 md 的世界仍是中性兜底，不写死任何题材
    empty = tmp_path / "empty"
    empty.mkdir()
    text = asyncio.run(ws.load_core("empty"))
    assert "酒馆" not in text and "低魔" not in text


def test_route_create_get_update_world(tmp_path) -> None:
    ws = WorldService(tmp_path)
    c = FakeContainer(ws)
    res = asyncio.run(create_world(CreateWorldIn(
        world_id="sci", name="钢铁纪元", default_scene="第七区 · 维修站", style="科幻",
    ), c=c))
    assert res["world"]["default_scene"] == "第七区 · 维修站"
    got = asyncio.run(get_world("sci", c=c))
    assert got["default_scene"] == "第七区 · 维修站"
    assert got["style"] == "科幻"
    assert got["name"] == "钢铁纪元"
    res2 = asyncio.run(update_world("sci", UpdateWorldIn(default_scene="冷库"), c=c))
    assert res2["world"]["default_scene"] == "冷库"
    assert asyncio.run(get_world("sci", c=c))["default_scene"] == "冷库"


def test_prompts_are_not_locked_to_tavern():
    space = render("space_extract.j2", scene="一间实验室", names=["丙"])
    assert "后厨" not in space and "大堂" not in space
    assert "不要照搬例子" in space
    dur = render("duration_estimate.j2", story_label="第1天 00:00", scene="实验室", user_input="拍了下按钮")
    assert "打烊" not in dur or "只是耗时参考" in dur
    assert "酒馆" not in dur
