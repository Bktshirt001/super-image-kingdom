"""事件召回升级：FTS5 trigram 中文子串命中、索引同步、短词/缺表回落 LIKE。"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from src.core import db
from src.core.schemas.memory import EventMemory
from src.persistence.sqlite_event_repo import SqliteEventRepo

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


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
    try:
        yield db_path, SqliteEventRepo()
    finally:
        asyncio.run(db.dispose())


def _event(event_id: str, *, summary: str, time_mark: int = 0, tags: list[str] | None = None,
           status: str = "active") -> EventMemory:
    return EventMemory(
        event_id=event_id, session_id="sess_f", branch_id="main",
        time_mark=time_mark, summary=summary, importance=3,
        tags=tags if tags is not None else [], status=status,
    )


def test_fts_matches_chinese_substring_and_tracks_updates(env) -> None:
    _, repo = env

    async def seed() -> None:
        await repo.upsert(_event("e1", summary="后房里莉娜把最后一只水桶擦干。", time_mark=60))
        await repo.upsert(_event("e2", summary="老霍格在吧台擦杯子。", time_mark=120))

    asyncio.run(seed())
    assert [e.event_id for e in asyncio.run(repo.search("sess_f", "后房里"))] == ["e1"]
    # upsert 改 summary：触发器把旧词删掉、新词进索引
    asyncio.run(repo.upsert(_event("e1", summary="雪夜里后门的铜铃响了一声。", time_mark=60)))
    assert asyncio.run(repo.search("sess_f", "后房里")) == []
    assert [e.event_id for e in asyncio.run(repo.search("sess_f", "后门的铜铃"))] == ["e1"]


def test_short_keyword_falls_back_to_like(env) -> None:
    _, repo = env
    asyncio.run(repo.upsert(_event("e1", summary="后房里莉娜把最后一只水桶擦干。", time_mark=60)))
    # 「后房」只有两个字，trigram 分词查不到；回落 LIKE 仍能命中
    assert [e.event_id for e in asyncio.run(repo.search("sess_f", "后房"))] == ["e1"]


def test_missing_fts_table_falls_back_to_like(env) -> None:
    db_path, repo = env
    asyncio.run(repo.upsert(_event("e1", summary="后房里莉娜把最后一只水桶擦干。", time_mark=60)))
    conn = sqlite3.connect(db_path)
    try:
        for trig in ("event_fts_ai", "event_fts_ad", "event_fts_au"):
            conn.execute(f"DROP TRIGGER IF EXISTS {trig}")
        conn.execute("DROP TABLE IF EXISTS event_fts")
        conn.commit()
    finally:
        conn.close()
    assert [e.event_id for e in asyncio.run(repo.search("sess_f", "后房里"))] == ["e1"]


def test_search_filters_session_cold_and_escapes_quotes(env) -> None:
    _, repo = env

    async def seed() -> None:
        await repo.upsert(_event("e1", summary='后房里有人低声说："别走"', time_mark=60))
        await repo.upsert(_event("cold", summary="后房里已经冷掉的旧事。", time_mark=30, status="cold"))

    asyncio.run(seed())
    got = asyncio.run(repo.search("sess_f", '后房里有人低声说："别走"'))
    assert [e.event_id for e in got] == ["e1"]
    assert asyncio.run(repo.search("other", "后房里")) == []
