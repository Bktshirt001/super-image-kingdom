"""记忆落库集成测试：真实 SQLite（临时库）+ 归档后仍可按 seq 读到历史。

为什么单独写一份：长跃迁硬重置会「归档 + 清空热窗口」，
一旦归档表丢了 seq，前端断线补齐与往上翻历史都会缺块——这是必须用真库验证的点。
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from src.core import db
from src.core.schemas.memory import EventMemory
from src.core.schemas.segment import NarrativeSegment, SpeechSegment, StoredSegment
from src.persistence.sqlite_event_repo import SqliteEventRepo
from src.persistence.sqlite_memory_repo import SqliteMemoryRepo

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


@pytest.fixture()
def memory(tmp_path: Path):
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
        yield SqliteMemoryRepo(), SqliteEventRepo()
    finally:
        asyncio.run(db.dispose())


def _seg(seq: int, text: str = "旁白") -> StoredSegment:
    return StoredSegment(
        seg_id=f"seg_{seq}", session_id="s", branch_id="main", node_id="node_a",
        seq=seq, story_min=seq * 30, segment=NarrativeSegment(content=text),
    )


def _speech(seq: int, text: str = "你来了") -> StoredSegment:
    return StoredSegment(
        seg_id=f"seg_{seq}", session_id="s", branch_id="main", node_id="node_a",
        seq=seq, story_min=seq * 30,
        segment=SpeechSegment(char_id="inn", name="老板", text=text),
    )


def test_archive_keeps_seq_and_survives_clear(memory) -> None:
    repo, _ = memory

    async def flow() -> tuple[list[int], list[int], int]:
        await repo.append_hot([_seg(1), _speech(2)])
        before = [s.seq for s in await repo.list_segments("s", "main")]
        await repo.archive_hot("s", "main")
        cleared = await repo.clear_hot("s", "main")
        after = [s.seq for s in await repo.list_segments("s", "main")]
        return before, after, cleared

    before, after, cleared = asyncio.run(flow())
    assert before == [1, 2]
    assert cleared == 2
    assert after == [1, 2]          # 归档后仍能读到，seq 不丢


def test_list_segments_filters_since_seq_across_tables(memory) -> None:
    repo, _ = memory

    async def flow() -> list[int]:
        await repo.append_hot([_seg(1)])
        await repo.archive_hot("s", "main")
        await repo.clear_hot("s", "main")
        await repo.append_hot([_speech(2), _seg(3)])
        return [s.seq for s in await repo.list_segments("s", "main", since_seq=1)]

    assert asyncio.run(flow()) == [2, 3]


def test_archive_hot_is_idempotent(memory) -> None:
    """同一批片段重复归档不应该炸唯一索引（快照回跳后可能重跑）。"""
    repo, _ = memory

    async def flow() -> int:
        await repo.append_hot([_seg(1)])
        first = await repo.archive_hot("s", "main")
        second = await repo.archive_hot("s", "main")
        return first, second

    first, second = asyncio.run(flow())
    assert first == 1
    assert second == 1


def test_event_repo_roundtrip(memory) -> None:
    _, events = memory

    async def flow() -> tuple[list[str], list[str], int]:
        await events.upsert(EventMemory(event_id="", session_id="s", time_mark=100,
                                        summary="矿洞塌方", importance=4,
                                        participants=["老板"], tags=["矿洞"]))
        await events.upsert(EventMemory(event_id="", session_id="s", time_mark=200,
                                        summary="买面包", importance=1))
        hits = [e.summary for e in await events.search("s", "矿洞")]
        recent = [e.summary for e in await events.recent("s")]
        cold = await events.set_status([h.event_id for h in await events.search("s", "面包")],
                                       "cold")
        return hits, recent, cold

    hits, recent, cold = asyncio.run(flow())
    assert hits == ["矿洞塌方"]
    assert recent == ["买面包", "矿洞塌方"]     # time_mark DESC
    assert cold == 1
    assert asyncio.run(memory[1].search("s", "面包")) == []   # cold 不再进召回

def test_next_seq_continues_after_archive(memory) -> None:
    """重置后热窗口是空的，但 seq 必须接着走——否则新片段会和归档里的旧片段撞号。"""
    repo, _ = memory

    async def flow() -> int:
        await repo.append_hot([_seg(1), _seg(2)])
        await repo.archive_hot("s", "main")
        await repo.clear_hot("s", "main")
        return await repo.next_seq("s", "main")

    assert asyncio.run(flow()) == 3