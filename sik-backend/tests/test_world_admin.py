"""世界管理单测：去掉内置演示占位、世界导出 zip、删除世界（含关联数据）、会话级联删除。"""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import text

from src.api.routes.session import _ensure_world
from src.api.routes.world import (
    delete_world as delete_world_route,
    export_world as export_world_route,
    list_worlds as list_worlds_route,
)
from src.core import db
from src.core.exceptions import AppError
from src.core.schemas.sik import SikCard, SikMeta, SikOpening, SikProfile
from src.core.schemas.world import WorldDerived
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.persistence.sqlite_sik_repo import SqliteSikRepo
from src.persistence.sqlite_world_derived_repo import SqliteWorldDerivedRepo
from src.services.importer_service.service import ZipImporter
from src.services.sik_service.service import SikService, pack
from src.services.world_service.service import WorldService

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


class FakeContainer:
    def __init__(self, world: WorldService) -> None:
        self.world = world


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
    sik_repo = SqliteSikRepo()
    session_repo = SqliteSessionRepo()
    derived_repo = SqliteWorldDerivedRepo()
    world = WorldService(
        worlds, derived_repo=derived_repo, sik_repo=sik_repo, session_repo=session_repo
    )
    sik = SikService(sik_repo, worlds)
    importer = ZipImporter(world, sik)
    try:
        yield world, sik, importer, session_repo, sik_repo, derived_repo, tmp_path
    finally:
        asyncio.run(db.dispose())


def _card(card_id: str, name: str) -> SikCard:
    return SikCard(
        meta=SikMeta(card_id=card_id, name=name, tags=["试玩"]),
        profile=SikProfile(
            identity=f"{name}的身份", appearance=f"{name}的外貌",
            personality=f"{name}的性格", speech_style="简短",
            relation_to_user="陌生", first_scene="酒馆",
            key_details=[f"{name}的钥匙"], talkativeness=1,
        ),
        opening=SikOpening(first_mes=f"「{name}来了。」"),
    )


def _card_zip() -> bytes:
    buf = io.BytesIO()
    st = {
        "spec": "chara_card_v2", "spec_version": "2.0",
        "data": {
            "name": "临时旅人", "description": "路过的人", "personality": "安静",
            "scenario": "渡口", "first_mes": "「借个火。」", "mes_example": "",
            "tags": ["临时"],
        },
    }
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("traveler.json", json.dumps(st, ensure_ascii=False).encode("utf-8"))
    return buf.getvalue()


async def _seed_session_rows(session_id: str, world_id: str) -> None:
    async with db.write_session() as s:
        await s.execute(text(
            "INSERT INTO timeline_node (node_id, session_id, story_min) "
            "VALUES (:nid, :sid, 0)"), {"nid": f"node_{session_id}", "sid": session_id})
        await s.execute(text(
            "INSERT INTO node_snapshot (node_id, story_min) VALUES (:nid, 0)"),
            {"nid": f"node_{session_id}"})
        await s.execute(text(
            "INSERT INTO hot_segment (seg_id, session_id, branch_id, seq, story_min, type, payload) "
            "VALUES (:gid, :sid, 'main', 1, 0, 'narrative', '{}')"),
            {"gid": f"seg_{session_id}", "sid": session_id})
        await s.execute(text(
            "INSERT INTO segment_archive (seg_id, session_id, branch_id, story_min, type, payload) "
            "VALUES (:aid, :sid, 'main', 0, 'narrative', '{}')"),
            {"aid": f"arc_{session_id}", "sid": session_id})
        await s.execute(text(
            "INSERT INTO event_memory (event_id, session_id, time_mark, summary) "
            "VALUES (:eid, :sid, 0, '事件')"), {"eid": f"evt_{session_id}", "sid": session_id})
        await s.execute(text(
            "INSERT INTO character_state (session_id, char_id, name) VALUES (:sid, 'c1', '甲')"),
            {"sid": session_id})
        await s.execute(text(
            "INSERT INTO character_area (session_id, char_id, area_id) VALUES (:sid, 'c1', 'a1')"),
            {"sid": session_id})
        await s.execute(text(
            "INSERT INTO world_derived (wid, world_id, parent_topic, summary, session_id) "
            "VALUES (:wid, :world, '话题', '衍生', :sid)"),
            {"wid": f"wdr_{session_id}", "world": world_id, "sid": session_id})


async def _count(sql: str) -> int:
    async with db.read_session() as s:
        r = await s.execute(text(sql))
        return int(r.scalar() or 0)


# ---- 列表不再有内置演示占位 ----

def test_list_worlds_has_no_builtin_placeholder(env) -> None:
    world = env[0]
    c = FakeContainer(world)
    assert asyncio.run(list_worlds_route(c)) == {"items": [], "count": 0}
    assert world.list_worlds() == []
    world.create_world("w1", "世界一", "码头", "蒸汽朋克")
    out = asyncio.run(list_worlds_route(c))
    assert out["count"] == 1
    assert out["items"][0]["world_id"] == "w1"
    assert "builtin" not in out["items"][0]


# ---- 导出 zip：可被 ZIP 导入完整读回 ----

def test_export_world_is_importable_roundtrip(env) -> None:
    world, sik, importer = env[0], env[1], env[2]
    tmp_path = env[-1]
    world.create_world("silver-coast", "银雾海岸", "码头", "蒸汽朋克")
    world.import_markdown(
        "silver-coast", "02-地点.md",
        "---\ntitle: 码头\nimportance: 4\n---\n## 码头\n雾气弥漫。",
    )
    asyncio.run(sik.import_bytes(pack(_card("card_x", "码头工")), world_id="silver-coast"))
    blob, filename = asyncio.run(world.export_world("silver-coast"))
    assert filename == "silver-coast.zip"
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = set(zf.namelist())
        assert {"world.json", "01-世界基调.md", "02-地点.md", "cards/card_x.sik"} <= names
        config = json.loads(zf.read("world.json").decode("utf-8"))
        assert config["world_id"] == "silver-coast"
        assert config["name"] == "银雾海岸"
        assert config["style"] == "蒸汽朋克"
    resp = asyncio.run(export_world_route("silver-coast", c=FakeContainer(world)))
    assert resp.media_type == "application/zip"
    assert resp.body == blob
    assert 'filename="silver-coast.zip"' in resp.headers["content-disposition"]
    asyncio.run(world.delete_world("silver-coast"))
    assert not (tmp_path / "worlds" / "silver-coast").exists()
    out = asyncio.run(importer.import_zip(filename, blob))
    assert out["kind"] == "world"
    assert out["world_id"] == "silver-coast"
    assert out["world_created"] is True
    cards = asyncio.run(sik.list_cards(world_id="silver-coast"))
    assert [c["card_id"] for c in cards] == ["card_x"]
    assert len(world.list_entries("silver-coast")) >= 2


# ---- 删除世界：目录 + 卡 + 会话 + 衍生 + 会话附属表 ----

def test_delete_world_cleans_cards_sessions_and_derived(env) -> None:
    world, sik, importer, session_repo, sik_repo, derived_repo, tmp_path = env
    world.create_world("w1", "世界一")
    world.create_world("w2", "世界二")
    asyncio.run(sik.import_bytes(pack(_card("c_w1", "甲卡")), world_id="w1"))
    asyncio.run(sik.import_bytes(pack(_card("c_w2", "乙卡")), world_id="w2"))
    asyncio.run(session_repo.create("sess_w1", "一", world_id="w1"))
    asyncio.run(session_repo.create("sess_w2", "二", world_id="w2"))
    asyncio.run(derived_repo.save(
        WorldDerived(wid="d_w1", world_id="w1", parent_topic="t", summary="s")))
    asyncio.run(derived_repo.save(
        WorldDerived(wid="d_w2", world_id="w2", parent_topic="t", summary="s")))
    asyncio.run(_seed_session_rows("sess_w1", "w1"))
    out = asyncio.run(delete_world_route("w1", c=FakeContainer(world)))
    assert out["ok"] is True
    assert out["world_id"] == "w1"
    assert out["sessions_deleted"] == 1
    assert out["cards_deleted"] == 1
    # 会话级联已删掉 sess_w1 那条衍生，这里剩下 d_w1
    assert out["derived_deleted"] == 1
    assert out["files_removed"] == 1
    assert not (tmp_path / "worlds" / "w1").exists()
    assert (tmp_path / "worlds" / "w2").is_dir()
    assert asyncio.run(_count("SELECT COUNT(*) FROM sik_card WHERE world_id = 'w1'")) == 0
    assert asyncio.run(_count("SELECT COUNT(*) FROM sik_card WHERE world_id = 'w2'")) == 1
    assert asyncio.run(_count("SELECT COUNT(*) FROM world_derived WHERE world_id = 'w1'")) == 0
    assert asyncio.run(_count("SELECT COUNT(*) FROM world_derived WHERE world_id = 'w2'")) == 1
    assert asyncio.run(session_repo.list(world_id="w1")) == []
    assert len(asyncio.run(session_repo.list(world_id="w2"))) == 1
    assert [w["world_id"] for w in world.list_worlds()] == ["w2"]
    for sql in (
        "SELECT COUNT(*) FROM session WHERE session_id = 'sess_w1'",
        "SELECT COUNT(*) FROM timeline_node WHERE session_id = 'sess_w1'",
        "SELECT COUNT(*) FROM node_snapshot WHERE node_id = 'node_sess_w1'",
        "SELECT COUNT(*) FROM hot_segment WHERE session_id = 'sess_w1'",
        "SELECT COUNT(*) FROM segment_archive WHERE session_id = 'sess_w1'",
        "SELECT COUNT(*) FROM event_memory WHERE session_id = 'sess_w1'",
        "SELECT COUNT(*) FROM character_state WHERE session_id = 'sess_w1'",
        "SELECT COUNT(*) FROM character_area WHERE session_id = 'sess_w1'",
    ):
        assert asyncio.run(_count(sql)) == 0


# ---- 会话级联删除 ----

def test_delete_session_cascades(env) -> None:
    world, _sik, _importer, session_repo = env[0], env[1], env[2], env[3]
    world.create_world("w1", "世界一")
    asyncio.run(session_repo.create("sess_c", "会话", world_id="w1"))
    asyncio.run(_seed_session_rows("sess_c", "w1"))
    assert asyncio.run(session_repo.delete("sess_c")) is True
    assert asyncio.run(session_repo.get("sess_c")) is None
    for sql in (
        "SELECT COUNT(*) FROM timeline_node WHERE session_id = 'sess_c'",
        "SELECT COUNT(*) FROM node_snapshot WHERE node_id = 'node_sess_c'",
        "SELECT COUNT(*) FROM hot_segment WHERE session_id = 'sess_c'",
        "SELECT COUNT(*) FROM segment_archive WHERE session_id = 'sess_c'",
        "SELECT COUNT(*) FROM event_memory WHERE session_id = 'sess_c'",
        "SELECT COUNT(*) FROM character_state WHERE session_id = 'sess_c'",
        "SELECT COUNT(*) FROM character_area WHERE session_id = 'sess_c'",
        "SELECT COUNT(*) FROM world_derived WHERE session_id = 'sess_c'",
    ):
        assert asyncio.run(_count(sql)) == 0
    assert asyncio.run(session_repo.delete("sess_c")) is False


# ---- 不存在的世界 / 没有 demo 占位 ----

def test_unknown_world_and_no_default_demo(env) -> None:
    world, _sik, importer = env[0], env[1], env[2]
    c = FakeContainer(world)
    with pytest.raises(AppError) as exc:
        asyncio.run(export_world_route("ghost", c=c))
    assert exc.value.code == "E_BAD_REQUEST"
    with pytest.raises(AppError) as exc:
        asyncio.run(delete_world_route("ghost", c=c))
    assert exc.value.code == "E_BAD_REQUEST"
    with pytest.raises(AppError) as exc:
        _ensure_world(c, None)
    assert "世界不存在" in exc.value.message and "demo" in exc.value.message
    with pytest.raises(AppError) as exc:
        asyncio.run(importer.import_zip("cards.zip", _card_zip(), target_world=None))
    assert "世界不存在" in exc.value.message
    # 真建一个叫 demo 的世界后，默认目标才可以导入
    world.create_world("demo", "演示世界")
    out = asyncio.run(importer.import_zip("cards.zip", _card_zip(), target_world=None))
    assert out["kind"] == "cards"
    assert out["world_id"] == "demo"
    assert out["cards"][0]["ok"] is True
    assert _ensure_world(c, "demo") == "demo"
