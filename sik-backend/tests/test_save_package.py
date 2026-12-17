"""会话存档包单测：导出 zip、导入重映射、缺失世界重建、错误处理、路由。"""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fastapi import UploadFile
from sqlalchemy import text

from src.api.routes.save import export_session as export_route
from src.api.routes.save import import_session as import_route
from src.core import db
from src.core.exceptions import AppError, NotFoundError
from src.core.schemas.sik import SikCard, SikMeta, SikOpening, SikProfile
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.persistence.sqlite_sik_repo import SqliteSikRepo
from src.persistence.sqlite_world_derived_repo import SqliteWorldDerivedRepo
from src.services.save_service.service import SaveService
from src.services.sik_service.service import SikService, pack
from src.services.world_service.service import WorldService

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


class FakeContainer:
    def __init__(self, save: SaveService) -> None:
        self.save = save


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
    save = SaveService(world, sik, worlds_dir=worlds)
    try:
        yield world, sik, save, session_repo, sik_repo, derived_repo, tmp_path
    finally:
        asyncio.run(db.dispose())


def _card(card_id: str, name: str) -> SikCard:
    return SikCard(
        meta=SikMeta(card_id=card_id, name=name, tags=["试玩"]),
        profile=SikProfile(
            identity="药师",
            appearance="灰眼睛",
            personality="细心",
            speech_style="简短",
            relation_to_user="陌生",
            first_scene="药铺",
            key_details=["药箱"],
            talkativeness=1,
        ),
        opening=SikOpening(first_mes="「有人要买药吗？」"),
    )


async def _seed(
    world: WorldService,
    sik: SikService,
    *,
    world_id: str = "w1",
    session_id: str = "sess_old",
    title: str = "旧存档",
) -> None:
    world.create_world(world_id, "测试世界", "酒馆", "奇幻")
    world.import_markdown(world_id, "02-地点.md", "## 酒馆\n\n镇上的酒馆。\n", overwrite=False)
    await sik.import_bytes(pack(_card("card_a", "阿雅")), world_id=world_id, source="manual")
    async with db.write_session() as conn:
        await conn.execute(
            text(
                "INSERT INTO session (session_id, title, world_id, protagonist_id, story_min) "
                "VALUES (:sid, :title, :wid, 'card_a', 60)"
            ),
            {"sid": session_id, "title": title, "wid": world_id},
        )
        await conn.execute(
            text(
                "INSERT INTO timeline_node (node_id, session_id, parent_id, branch_id, branch_root, "
                "story_min, action_type, duration_min, location, status, created_at) "
                "VALUES ('node_a', :sid, NULL, 'main', 'node_a', 0, '开场', 0, '酒馆', 'active', "
                "'2026-01-01T00:00:00Z')"
            ),
            {"sid": session_id},
        )
        await conn.execute(
            text(
                "INSERT INTO timeline_node (node_id, session_id, parent_id, branch_id, branch_root, "
                "story_min, action_type, duration_min, location, status, created_at) "
                "VALUES ('node_b', :sid, 'node_a', 'main', 'node_a', 30, '交谈', 30, '酒馆', "
                "'active', '2026-01-01T00:30:00Z')"
            ),
            {"sid": session_id},
        )
        await conn.execute(
            text(
                "INSERT INTO node_snapshot (node_id, story_min, memory_digest, event_ids, char_states, "
                "char_areas, area_graph_ver, derived_ids, hot_tail) VALUES ('node_a', 0, '开场', "
                "'[\"evt_old\"]', '[]', '{}', 'v1', '[\"wdr_old\"]', '[]')"
            )
        )
        for seg_id, node_id, seq, story_min, content in (
            ("seg_1", "node_a", 1, 0, "开场"),
            ("seg_2", "node_b", 2, 30, "后续"),
        ):
            await conn.execute(
                text(
                    "INSERT INTO hot_segment (seg_id, session_id, branch_id, node_id, seq, story_min, "
                    "type, payload, created_at) VALUES (:gid, :sid, 'main', :nid, :seq, :smin, "
                    "'narrative', :payload, '2026-01-01T00:00:00Z')"
                ),
                {
                    "gid": seg_id,
                    "sid": session_id,
                    "nid": node_id,
                    "seq": seq,
                    "smin": story_min,
                    "payload": json.dumps({"content": content}, ensure_ascii=False),
                },
            )
        await conn.execute(
            text(
                "INSERT INTO segment_archive (seg_id, session_id, branch_id, seq, node_id, story_min, "
                "type, payload, created_at) VALUES ('seg_0', :sid, 'main', 0, 'node_a', 0, "
                "'narrative', :payload, '2026-01-01T00:00:00Z')"
            ),
            {
                "sid": session_id,
                "payload": json.dumps({"content": "更早"}, ensure_ascii=False),
            },
        )
        await conn.execute(
            text(
                "INSERT INTO event_memory (event_id, session_id, branch_id, time_mark, participants, "
                "summary, importance, tags, memory_level, trigger_count, status) "
                "VALUES ('evt_old', :sid, 'main', 30, '[\"card_a\"]', '后房的事', 3, '[\"tick\"]', "
                "'L2', 0, 'active')"
            ),
            {"sid": session_id},
        )
        await conn.execute(
            text(
                "INSERT INTO world_derived (wid, world_id, session_id, branch_id, source_node_id, "
                "parent_topic, summary, confidence, source, importance, tags, conflict_check, status, "
                "created_at_min) VALUES ('wdr_old', :wid, :sid, 'main', 'node_b', '旧矿', '旧矿塌过', "
                "0.7, 'auto-derived', 3, '[]', 'none', 'pending_review', 30)"
            ),
            {"wid": world_id, "sid": session_id},
        )
        await conn.execute(
            text(
                "INSERT INTO character_state (session_id, branch_id, char_id, card_id, name, tier, "
                "area_id, relation_score, extra) VALUES (:sid, 'main', 'card_a', 'card_a', '阿雅', "
                "'main', 'bar', 1, '{\"identity\":\"药师\"}')"
            ),
            {"sid": session_id},
        )
        await conn.execute(
            text(
                "INSERT INTO character_area (session_id, branch_id, char_id, area_id) "
                "VALUES (:sid, 'main', 'card_a', 'bar')"
            ),
            {"sid": session_id},
        )
        await conn.execute(
            text(
                "INSERT INTO area_graph (location_id, graph_version, areas, adjacency) "
                "VALUES ('酒馆', 'v1', '[{\"area_id\":\"bar\"}]', '[]')"
            )
        )


async def _rows(sql: str, params: dict | None = None) -> list[dict]:
    async with db.read_session() as s:
        res = await s.execute(text(sql), params or {})
        return [dict(r) for r in res.mappings().all()]


def test_export_zip_layout_and_manifest(env) -> None:
    world, sik, save, *_ = env

    async def run() -> tuple[bytes, str, zipfile.ZipFile]:
        await _seed(world, sik)
        data, filename = await save.export_session("sess_old")
        return data, filename, zipfile.ZipFile(io.BytesIO(data))

    data, filename, zf = asyncio.run(run())
    assert filename == "sik-save-sess_old.zip"
    names = set(zf.namelist())
    for required in (
        "save.json", "session.json", "timeline.json", "segments.json", "snapshots.json",
        "characters.json", "character_areas.json", "events.json", "derived.json",
        "area_graphs.json", "world/world.json", "world/01-世界基调.md", "world/02-地点.md",
        "cards/card_a.sik",
    ):
        assert required in names, required
    manifest = json.loads(zf.read("save.json"))
    assert manifest["format"] == "sik-save"
    assert manifest["version"] == 1
    assert manifest["world_id"] == "w1"
    counts = manifest["counts"]
    assert counts["nodes"] == 2
    assert counts["segments"] == 3
    assert counts["snapshots"] == 1
    assert counts["characters"] == 1
    assert counts["character_areas"] == 1
    assert counts["events"] == 1
    assert counts["derived"] == 1
    assert counts["cards"] == 1
    segments = json.loads(zf.read("segments.json"))
    assert [(s["seg_id"], s["seq"], s["archived"]) for s in segments] == [
        ("seg_0", 0, True),
        ("seg_1", 1, False),
        ("seg_2", 2, False),
    ]


def test_import_roundtrip_remaps_ids(env) -> None:
    world, sik, save, *_ = env

    async def run() -> dict:
        await _seed(world, sik)
        data, _ = await save.export_session("sess_old")
        res = await save.import_session("save.zip", data)
        res2 = await save.import_session("save.zip", data)

        sessions = await _rows("SELECT * FROM session ORDER BY rowid")
        assert len(sessions) == 3
        new = next(s for s in sessions if s["session_id"] == res["session_id"])
        assert new["title"] == "旧存档（导入）"
        assert new["world_id"] == "w1"
        assert new["state"] == "idle"

        nodes = await _rows(
            "SELECT * FROM timeline_node WHERE session_id = :sid ORDER BY story_min",
            {"sid": res["session_id"]},
        )
        assert len(nodes) == 2
        open_node = next(n for n in nodes if n["action_type"] == "开场")
        talk_node = next(n for n in nodes if n["action_type"] == "交谈")
        assert open_node["node_id"] != "node_a"
        assert open_node["parent_id"] is None
        assert open_node["branch_root"] == open_node["node_id"]
        assert talk_node["parent_id"] == open_node["node_id"]
        assert talk_node["branch_root"] == open_node["node_id"]

        snaps = await _rows(
            "SELECT s.* FROM node_snapshot s JOIN timeline_node n ON n.node_id = s.node_id "
            "WHERE n.session_id = :sid",
            {"sid": res["session_id"]},
        )
        assert len(snaps) == 1
        events = await _rows(
            "SELECT * FROM event_memory WHERE session_id = :sid", {"sid": res["session_id"]}
        )
        derived = await _rows(
            "SELECT * FROM world_derived WHERE session_id = :sid", {"sid": res["session_id"]}
        )
        assert len(events) == 1 and len(derived) == 1
        assert json.loads(snaps[0]["event_ids"]) == [events[0]["event_id"]]
        assert json.loads(snaps[0]["derived_ids"]) == [derived[0]["wid"]]
        assert derived[0]["source_node_id"] == talk_node["node_id"]

        segs = await _rows(
            "SELECT seg_id, seq, node_id FROM hot_segment WHERE session_id = :sid "
            "UNION ALL SELECT seg_id, seq, node_id FROM segment_archive WHERE session_id = :sid "
            "ORDER BY seq",
            {"sid": res["session_id"]},
        )
        assert [s["seq"] for s in segs] == [0, 1, 2]
        assert all(s["seg_id"] not in {"seg_0", "seg_1", "seg_2"} for s in segs)
        assert {s["node_id"] for s in segs} <= {open_node["node_id"], talk_node["node_id"]}

        chars = await _rows(
            "SELECT * FROM character_state WHERE session_id = :sid", {"sid": res["session_id"]}
        )
        assert len(chars) == 1 and chars[0]["char_id"] == "card_a"
        areas = await _rows(
            "SELECT * FROM character_area WHERE session_id = :sid", {"sid": res["session_id"]}
        )
        assert len(areas) == 1 and areas[0]["area_id"] == "bar"
        assert res2["session_id"] != res["session_id"]
        return res

    res = asyncio.run(run())
    assert res["source_session_id"] == "sess_old"
    assert res["counts"]["nodes"] == 2
    assert res["cards_imported"] and res["cards_imported"][0]["duplicate"] is True


def test_import_recreates_missing_world(env) -> None:
    world, sik, save, *_ = env

    async def run() -> dict:
        await _seed(world, sik, world_id="w2", session_id="sess_w2")
        data, _ = await save.export_session("sess_w2")
        await world.delete_world("w2")
        assert world.list_worlds() == []
        res = await save.import_session("save.zip", data)
        worlds = {w["world_id"]: w for w in world.list_worlds()}
        assert "w2" in worlds
        assert worlds["w2"]["style"] == "奇幻"
        assert worlds["w2"]["default_scene"] == "酒馆"
        cards = await sik.list_cards(world_id="w2")
        assert len(cards) == 1 and cards[0]["card_id"] == "card_a"
        sessions = await _rows("SELECT * FROM session WHERE session_id = :sid", {"sid": res["session_id"]})
        assert sessions and sessions[0]["world_id"] == "w2"
        return res

    res = asyncio.run(run())
    assert res["world_id"] == "w2" and res["world_created"] is True


def test_import_without_world_files_fails(env) -> None:
    world, sik, save, *_ = env

    async def run() -> None:
        await _seed(world, sik, world_id="w3", session_id="sess_w3")
        data, _ = await save.export_session("sess_w3")
        # 去掉 world/ 目录，模拟“只带了存档没带世界书”
        with zipfile.ZipFile(io.BytesIO(data)) as src:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
                for info in src.infolist():
                    if not info.filename.startswith("world/"):
                        dst.writestr(info, src.read(info.filename))
        stripped = buf.getvalue()
        await world.delete_world("w3")
        with pytest.raises(AppError) as exc:
            await save.import_session("save.zip", stripped)
        assert exc.value.code == "E_BAD_REQUEST"
        assert "世界不存在" in exc.value.message
        with pytest.raises(AppError):
            await save.import_session("save.zip", b"not a zip")
        with pytest.raises(NotFoundError) as missing:
            await save.export_session("sess_missing")
        assert missing.value.code == "E_SESSION_NOT_FOUND"

    asyncio.run(run())


def test_routes_export_and_import(env) -> None:
    world, sik, save, *_ = env

    async def run() -> None:
        await _seed(world, sik)
        c = FakeContainer(save)
        resp = await export_route("sess_old", c=c)
        assert resp.status_code == 200
        assert resp.media_type == "application/zip"
        assert 'filename="sik-save-sess_old.zip"' in resp.headers["content-disposition"]

        upload = UploadFile(filename="save.zip", file=io.BytesIO(resp.body))
        imported = await import_route(file=upload, target_world=None, c=c)
        assert imported["ok"] is True
        assert imported["session_id"] != "sess_old"
        assert imported["counts"]["segments"] == 3

        bad = UploadFile(filename="bad.zip", file=io.BytesIO(b"not a zip"))
        with pytest.raises(AppError):
            await import_route(file=bad, target_world=None, c=c)

    asyncio.run(run())
