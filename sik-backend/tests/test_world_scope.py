"""世界分文件夹：路径工具、卡库按世界落盘/迁移、world 列表 card_count、DB 过滤。"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from src.core import db
from src.core.exceptions import AppError
from src.core.schemas.sik import SikCard, SikMeta, SikProfile
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.persistence.sqlite_sik_repo import SqliteSikRepo
from src.services.sik_service.service import SikService, pack
from src.services.world_service.service import WorldService
from src.utils.world_paths import card_file, check_card_id, check_world_id

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def _card(card_id: str = "card_a", name: str = "测试角色") -> SikCard:
    return SikCard(
        meta=SikMeta(card_id=card_id, name=name, tags=["测试"], source="manual"),
        profile=SikProfile(identity="酒馆里的陌生人", personality="谨慎"),
    )


class FakeSikRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    async def save_card(self, card_id: str, name: str, sha256: str, file_path: str,
                        source: str = "native", origin_ref: dict | None = None,
                        tags: list[str] | None = None, world_id: str = "demo") -> None:
        self.rows[card_id] = {
            "card_id": card_id, "name": name, "sha256": sha256, "file_path": file_path,
            "source": source, "origin_ref": origin_ref, "tags": tags or [],
            "world_id": world_id, "created_at": "2026-01-01T00:00:00Z",
        }

    async def get_card_meta(self, card_id: str):
        return self.rows.get(card_id)

    async def list_cards(self, query: str = "", limit: int = 200, world_id: str | None = None):
        rows = list(self.rows.values())
        if world_id:
            rows = [r for r in rows if r["world_id"] == world_id]
        return rows[:limit]

    async def delete_card(self, card_id: str) -> bool:
        return self.rows.pop(card_id, None) is not None

    async def find_by_fingerprint(self, sha256: str):
        return next((r for r in self.rows.values() if r["sha256"] == sha256), None)


def test_check_world_id_and_paths(tmp_path: Path) -> None:
    assert check_world_id(None) == "demo"
    assert check_world_id("  ") == "demo"
    assert check_world_id("greyhaven") == "greyhaven"
    assert check_world_id("a-b_1") == "a-b_1"
    for bad in ("../x", "a/b", "a\\b", "c:evil", "x" * 41, "世界"):
        with pytest.raises(AppError):
            check_world_id(bad)
    with pytest.raises(AppError):
        check_card_id("../evil")
    p = card_file("greyhaven", "hero_kael", worlds_root=tmp_path)
    assert p == tmp_path / "greyhaven" / "cards" / "hero_kael.sik"


def test_import_bytes_by_world_and_move(tmp_path: Path) -> None:
    repo = FakeSikRepo()
    svc = SikService(repo, tmp_path)
    blob = pack(_card("card_a"))

    first = asyncio.run(svc.import_bytes(blob, world_id="alpha"))
    assert first["world_id"] == "alpha"
    assert first["duplicate"] is False
    path_a = tmp_path / "alpha" / "cards" / "card_a.sik"
    assert path_a.exists()

    again = asyncio.run(svc.import_bytes(blob, world_id="alpha"))
    assert again["duplicate"] is True
    assert again["world_id"] == "alpha"

    moved = asyncio.run(svc.import_bytes(blob, world_id="beta"))
    assert moved["duplicate"] is False
    assert moved["moved_from"] == "alpha"
    assert moved["world_id"] == "beta"
    path_b = tmp_path / "beta" / "cards" / "card_a.sik"
    assert path_b.exists()
    assert not path_a.exists()
    assert repo.rows["card_a"]["world_id"] == "beta"
    assert repo.rows["card_a"]["file_path"] == str(path_b)

    assert asyncio.run(svc.list_cards(world_id="alpha")) == []
    assert len(asyncio.run(svc.list_cards(world_id="beta"))) == 1


def test_world_list_includes_cards_only_world_and_counts(tmp_path: Path) -> None:
    ws = WorldService(tmp_path)
    card_dir = tmp_path / "onlycards" / "cards"
    card_dir.mkdir(parents=True)
    (card_dir / "c1.sik").write_bytes(b"x")
    (card_dir / "c2.sik").write_bytes(b"y")

    md_dir = tmp_path / "withlore"
    md_dir.mkdir()
    (md_dir / "01.md").write_text(
        "---\nworld: 测试世界\ntitle: 基调\nimportance: 5\n---\n\n"
        "## 第一条\n内容\n\n## 第二条\n内容\n",
        encoding="utf-8",
    )
    worlds = {w["world_id"]: w for w in ws.list_worlds()}
    assert worlds["onlycards"]["card_count"] == 2
    assert worlds["onlycards"]["entry_count"] == 0
    assert worlds["withlore"]["name"] == "测试世界"
    assert worlds["withlore"]["card_count"] == 0
    assert worlds["withlore"]["entry_count"] == 2


@pytest.fixture()
def engine(tmp_path: Path):
    db_path = tmp_path / "sik.db"
    conn = sqlite3.connect(db_path)
    try:
        for sql_file in sorted(MIGRATIONS.glob("*.sql")):
            conn.executescript(sql_file.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()
    db.init_engine(db_path)
    yield db_path


def test_sik_repo_world_filter(engine) -> None:
    async def run() -> None:
        repo = SqliteSikRepo()
        await repo.save_card("c1", "甲", "sha1", "p1", world_id="alpha")
        await repo.save_card("c2", "乙", "sha2", "p2", world_id="beta")
        await repo.save_card("c3", "丙", "sha3", "p3", world_id="alpha")
        assert {r["card_id"] for r in await repo.list_cards(world_id="alpha")} == {"c1", "c3"}
        assert {r["card_id"] for r in await repo.list_cards(world_id="beta")} == {"c2"}
        assert len(await repo.list_cards()) == 3
        assert (await repo.get_card_meta("c2"))["world_id"] == "beta"
        # 同 card_id 再存可换世界
        await repo.save_card("c1", "甲", "sha1", "p9", world_id="beta")
        assert (await repo.get_card_meta("c1"))["world_id"] == "beta"
        assert {r["card_id"] for r in await repo.list_cards(world_id="alpha")} == {"c3"}

    asyncio.run(run())


def test_session_repo_world_filter(engine) -> None:
    async def run() -> None:
        repo = SqliteSessionRepo()
        await repo.create("s1", "甲", world_id="alpha")
        await repo.create("s2", "乙", world_id="beta")
        await repo.create("s3", "丙", world_id="alpha")
        assert {r["session_id"] for r in await repo.list(world_id="alpha")} == {"s1", "s3"}
        assert {r["session_id"] for r in await repo.list(world_id="beta")} == {"s2"}
        assert len(await repo.list()) == 3

    asyncio.run(run())
