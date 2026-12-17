"""角色卡字段生效测试：appearance / lore 正文 / 对话示例 / 头像 / 开场白。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest

from src.api.routes.session import CreateSessionIn, create_session
from src.api.routes.sik import card_avatar
from src.core import db
from src.core.exceptions import NotFoundError
from src.core.schemas.character import CharacterBrief, CharacterState
from src.core.schemas.segment import NarrativeSegment, SpeechSegment
from src.core.schemas.sik import (
    SikAssets,
    SikCard,
    SikLore,
    SikMeta,
    SikOpening,
    SikProfile,
)
from src.persistence.sqlite_character_repo import SqliteCharacterRepo
from src.persistence.sqlite_memory_repo import SqliteMemoryRepo
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.persistence.sqlite_sik_repo import SqliteSikRepo
from src.persistence.sqlite_timeline_repo import SqliteTimelineRepo
from src.services.character_service.service import CharacterService
from src.services.narrative_service.opening import build_opening_segments
from src.services.narrative_service.service import _attach_avatar_refs
from src.services.sik_service.service import SikService
from src.services.timeline_service.service import TimelineService
from src.services.world_service.service import WorldService
from src.services.memory_service.service import MemoryService

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
PNG_1PX = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _card(card_id: str = "hero_av", name: str = "阿雅", *, first_mes: str = "",
          avatar: bool = True, lore: list[SikLore] | None = None,
          examples: str = "", tags: list[str] | None = None) -> SikCard:
    return SikCard(
        meta=SikMeta(card_id=card_id, name=name, tags=tags or ["测试"]),
        profile=SikProfile(identity="测试角色", appearance="灰眼睛，围裙上沾着药末"),
        opening=SikOpening(first_mes=first_mes, mes_example=examples),
        lore=lore or [],
        assets=SikAssets(avatar="avatar.png" if avatar else None),
    )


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

    worlds_dir = tmp_path / "worlds"
    parts = {
        "world": WorldService(worlds_dir=worlds_dir),
        "sik_repo": SqliteSikRepo(),
        "sik": SikService(SqliteSikRepo(), worlds_dir),
        "sessions": SqliteSessionRepo(),
        "timeline_repo": SqliteTimelineRepo(),
        "memory_repo": SqliteMemoryRepo(),
        "characters_repo": SqliteCharacterRepo(),
    }
    parts["timeline"] = TimelineService(parts["sessions"], parts["timeline_repo"])
    parts["memory"] = MemoryService(parts["memory_repo"])
    try:
        yield parts
    finally:
        asyncio.run(db.dispose())


class _C:
    """路由函数用的最小容器替身。"""

    def __init__(self, parts: dict) -> None:
        self.world = parts["world"]
        self.sik = parts["sik"]
        self.session_repo = parts["sessions"]
        self.memory_repo = parts["memory_repo"]
        self.memory = parts["memory"]
        self.timeline = parts["timeline"]
        self.character_repo = parts["characters_repo"]


# ---------- 纯函数 ----------

def test_brief_and_to_card_include_appearance():
    state = _state("c1", "琳", {
        "identity": "药剂师",
        "appearance": "灰眼睛，围裙上沾着药末",
        "personality": "细心",
    })
    brief = CharacterService.brief_from_state(state)
    assert brief.appearance == "灰眼睛，围裙上沾着药末"
    assert "外貌灰眼睛，围裙上沾着药末" in brief.to_card()


def test_lore_text_matches_query_and_adds_examples():
    lore = [
        {"title": "矿井", "keys": ["矿道", "铁轨"], "content": "旧矿三年前塌过，矿道里有矿灯和铁轨。", "priority": 10},
        {"title": "钱", "keys": ["铜子"], "content": "一枚铜子能买两碗热汤。", "priority": 1},
        {"title": "无关", "keys": ["雪"], "content": "冬天会下雪。", "priority": 2},
    ]
    state = _state("c1", "老霍格", {"identity": "老板", "lore": lore, "examples": "「酒钱先结。」"})
    text = CharacterService.lore_text([state], "请你谈谈矿道里的灯")
    assert "【角色设定" in text
    assert "老霍格·矿井：旧矿三年前塌过" in text
    assert text.index("矿井") < text.index("钱")
    assert "老霍格·对话示例：「酒钱先结。」" in text
    # 没有任何词命中时按 priority 排序取条
    text2 = CharacterService.lore_text([state], "随便聊聊")
    assert text2.index("钱") < text2.index("矿井")
    # 没有任何 lore / 示例 → 空串
    assert CharacterService.lore_text([_state("c2", "无名", {})], "x") == ""


def test_state_from_card_keeps_lore_and_examples():
    card = _card(
        first_mes="你好。",
        examples="「今天卖完了。」",
        lore=[
            SikLore(title="矿井", keys=["矿道"], content="旧矿塌了。", enabled=True, priority=5),
            SikLore(title="禁用", keys=["x"], content="不该出现。", enabled=False, priority=5),
            SikLore(title="空", keys=["y"], content="   ", enabled=True, priority=5),
        ],
    )
    state = CharacterService.state_from_card(card, "sess_1")
    profile = CharacterService.profile_dict(state)
    assert profile["lore"] == [
        {"title": "矿井", "keys": ["矿道"], "content": "旧矿塌了。", "priority": 5}
    ]
    assert profile["examples"] == "「今天卖完了。」"
    assert profile["appearance"] == "灰眼睛，围裙上沾着药末"


def test_attach_avatar_refs():
    states = [
        _state("card_a", "阿雅", {}, card_id="card_a"),
        _state("char_b", "路人", {}),
    ]
    segs = [
        SpeechSegment(char_id="card_a", name="阿雅", text="你好。"),
        SpeechSegment(char_id="char_b", name="路人", text="嗯。"),
        SpeechSegment(char_id="card_a", name="阿雅", text="已设置。", avatar_ref="/custom.png"),
        NarrativeSegment(content="风从门口吹进来。"),
    ]
    out = _attach_avatar_refs(segs, states)
    assert out[0].avatar_ref == "/api/sik/card_a/avatar"
    assert out[1].avatar_ref is None
    assert out[2].avatar_ref == "/custom.png"
    assert isinstance(out[3], NarrativeSegment)


def test_build_opening_segments_chunks_limits_and_avatar():
    long_text = "一" * 450
    cards = [
        _card("card_a", "阿雅", first_mes=long_text, avatar=True),
        _card("card_b", "无白", first_mes="", avatar=False),
        _card("card_c", "老霍格", first_mes="进来坐。", avatar=False),
    ]
    segs = build_opening_segments(cards, max_segments=4, chunk_chars=400)
    assert len(segs) == 3  # 450 字切两段 + 老霍格 1 段，无白跳过
    assert segs[0].char_id == "card_a" and segs[0].avatar_ref == "/api/sik/card_a/avatar"
    assert len(segs[0].text) == 400 and len(segs[1].text) == 50
    assert segs[2].char_id == "card_c" and segs[2].avatar_ref is None
    assert all(s.duration == 0 and s.time_weight == 0.0 for s in segs)
    assert build_opening_segments([], max_segments=4) == []


def _state(char_id: str, name: str, profile: dict, *, card_id: str | None = None) -> CharacterState:
    return CharacterState(
        char_id=char_id,
        session_id="sess_1",
        card_id=card_id,
        name=name,
        notes=json.dumps(profile, ensure_ascii=False),
    )


# ---------- 集成：会话开场白 + 头像 ----------

def test_create_session_opening_and_skip(env):
    parts = env
    c = _C(parts)

    async def run() -> None:
        parts["world"].create_world("w1", "测试世界")
        card = _card("card_open", "阿雅", first_mes="阿雅把药箱放在柜台上。「今天有谁受伤了？」")
        data = parts["sik"].pack_to_bytes(card, {"avatar.png": PNG_1PX})
        await parts["sik"].import_bytes(data, world_id="w1", source="manual")

        session = await create_session(
            CreateSessionIn(title="开场测试", world_id="w1", cards=["card_open"]), c
        )
        sid = session["session_id"]
        assert session["opening_segments"] == 1
        items = await parts["memory_repo"].list_segments(sid, "main")
        assert len(items) == 1
        seg = items[0]
        assert seg.seq == 1 and seg.story_min == 0
        assert seg.segment.type == "speech"
        assert seg.segment.avatar_ref == "/api/sik/card_open/avatar"
        assert seg.segment.char_id == "card_open"
        nodes = await parts["timeline"].list_nodes(sid)
        assert nodes[-1].action_type == "开场"
        assert nodes[-1].story_time.total_minutes == 0

        session2 = await create_session(
            CreateSessionIn(title="不开场", world_id="w1", cards=["card_open"], opening=False), c
        )
        assert "opening_segments" not in session2
        assert await parts["memory_repo"].list_segments(session2["session_id"], "main") == []

    asyncio.run(run())


def test_avatar_bytes_and_route(env):
    parts = env
    c = _C(parts)

    async def run() -> None:
        parts["world"].create_world("w1", "测试世界")
        card_with = _card("card_av", "阿雅", avatar=True)
        await parts["sik"].import_bytes(
            parts["sik"].pack_to_bytes(card_with, {"avatar.png": PNG_1PX}),
            world_id="w1", source="manual",
        )
        card_without = _card("card_plain", "素卡", avatar=False)
        parts["sik"].pack_to_bytes(card_without, None)
        await parts["sik"].import_bytes(
            parts["sik"].pack_to_bytes(card_without), world_id="w1", source="manual",
        )

        found = await parts["sik"].avatar_bytes("card_av")
        assert found is not None
        blob, media = found
        assert blob == PNG_1PX and media == "image/png"
        assert await parts["sik"].avatar_bytes("card_plain") is None

        listed = await parts["sik"].list_cards(world_id="w1")
        by_id = {item["card_id"]: item for item in listed}
        assert by_id["card_av"]["has_avatar"] is True
        assert by_id["card_plain"]["has_avatar"] is False

        resp = await card_avatar("card_av", c)
        assert resp.media_type == "image/png"
        assert resp.body == PNG_1PX
        with pytest.raises(NotFoundError):
            await card_avatar("card_plain", c)
        with pytest.raises(NotFoundError):
            await card_avatar("nope", c)

    asyncio.run(run())
