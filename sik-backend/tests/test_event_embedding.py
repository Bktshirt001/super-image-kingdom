"""事件语义召回：embedding 余弦召回 + 缓存 + 不可用时回落关键词/最近。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from src.core import db
from src.core.schemas.memory import EventMemory
from src.core.settings import settings
from src.llm import embedding as llm_embedding
from src.persistence.sqlite_embedding_repo import SqliteEmbeddingRepo
from src.persistence.sqlite_event_repo import SqliteEventRepo
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.services.memory_service.semantic import cosine, rank_semantic
from src.services.memory_service.service import MemoryService

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


class _FakeClient:
    provider = "openai_compat"
    base_url = "http://127.0.0.1:9/v1"
    api_key = "k"


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    llm_embedding.reset_breaker()
    monkeypatch.setattr(settings, "sik_embedding_model", "test-embed")
    monkeypatch.setattr(settings, "sik_embedding_base_url", "http://127.0.0.1:9/v1")
    monkeypatch.setattr(settings, "sik_embedding_api_key", "k")
    db_path = tmp_path / "sik.db"
    conn = sqlite3.connect(db_path)
    try:
        for sql_file in sorted(MIGRATIONS.glob("*.sql")):
            conn.executescript(sql_file.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()
    db.init_engine(db_path)
    events = SqliteEventRepo()
    embeddings = SqliteEmbeddingRepo()
    memory = MemoryService(SqliteSessionRepo(), events, embeddings=embeddings)
    try:
        yield db_path, events, embeddings, memory
    finally:
        asyncio.run(db.dispose())


def _event(event_id: str, summary: str, *, time_mark: int = 0) -> EventMemory:
    return EventMemory(
        event_id=event_id, session_id="sess_e", branch_id="main",
        time_mark=time_mark, summary=summary, importance=3,
    )


def _install_fake_embed(monkeypatch, vectors: dict[str, list[float]], calls: list[list[str]]):
    async def _fake(texts, *, client=None, transport=None):
        calls.append(list(texts))
        return [list(vectors.get(t, [0.0, 0.0, 1.0])) for t in texts]

    monkeypatch.setattr(llm_embedding, "embed_texts", _fake)
    return _fake


def test_cosine_and_rank_semantic() -> None:
    assert cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine([], [1.0]) == 0.0
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0
    ranked = rank_semantic(
        [("a", [1.0, 0.0]), ("b", [0.0, 1.0]), ("c", [0.9, 0.1])],
        [1.0, 0.0], limit=2, min_score=0.3,
    )
    assert [key for key, _ in ranked] == ["a", "c"]
    assert rank_semantic([("a", [0.0, 1.0])], [1.0, 0.0]) == []


def test_semantic_recall_with_cache_and_hash_invalidation(env, monkeypatch) -> None:
    _, events, _, memory = env
    vectors = {
        "后房里莉娜在擦水桶": [0.9, 0.1, 0.0],
        "老霍格在吧台擦杯子": [0.0, 1.0, 0.0],
        "黑市上有人在贩卖情报": [0.0, 0.0, 1.0],
        "屋里谁在忙活": [0.95, 0.2, 0.0],
        "后房里莉娜在擦水桶，炉火很旺": [0.9, 0.1, 0.0],
    }
    calls: list[list[str]] = []
    _install_fake_embed(monkeypatch, vectors, calls)

    async def seed() -> None:
        await events.upsert(_event("e1", "后房里莉娜在擦水桶", time_mark=60))
        await events.upsert(_event("e2", "老霍格在吧台擦杯子", time_mark=120))
        await events.upsert(_event("e3", "黑市上有人在贩卖情报", time_mark=180))

    asyncio.run(seed())
    # 关键词在三条摘要里都查不到 → 只能靠语义命中；语义命中排在最前（后面是最近事件补位）
    text = asyncio.run(memory.events_text("sess_e", "main", keyword="屋里谁在忙活", client=_FakeClient()))
    lines = [line for line in text.splitlines() if line.strip()]
    assert lines and lines[0].startswith("- 后房里莉娜在擦水桶")
    # 第一次：3 条摘要 + 1 条 query；第二次：只有 query 走 embedding
    assert [len(c) for c in calls] == [3, 1]
    calls.clear()
    text2 = asyncio.run(memory.events_text("sess_e", "main", keyword="屋里谁在忙活", client=_FakeClient()))
    assert "后房里莉娜在擦水桶" in text2
    assert [len(c) for c in calls] == [1]
    # 摘要变化 → 哈希失效，只重算那一条
    asyncio.run(events.upsert(_event("e1", "后房里莉娜在擦水桶，炉火很旺", time_mark=60)))
    calls.clear()
    asyncio.run(memory.events_text("sess_e", "main", keyword="屋里谁在忙活", client=_FakeClient()))
    assert [len(c) for c in calls] == [1, 1]
    assert calls[0] == ["后房里莉娜在擦水桶，炉火很旺"]


def test_semantic_failure_falls_back_to_keyword_and_recent(env, monkeypatch) -> None:
    _, events, _, memory = env

    async def _fail(texts, *, client=None, transport=None):
        return None

    monkeypatch.setattr(llm_embedding, "embed_texts", _fail)

    async def seed() -> None:
        await events.upsert(_event("e1", "后房里莉娜在擦水桶", time_mark=60))
        await events.upsert(_event("e2", "老霍格在吧台擦杯子", time_mark=120))

    asyncio.run(seed())
    # 语义失败 → FTS 命中仍可用
    text = asyncio.run(memory.events_text("sess_e", "main", keyword="后房里", client=_FakeClient()))
    assert "后房里莉娜在擦水桶" in text
    # 语义失败且关键词无命中 → 用最近事件兜底
    text2 = asyncio.run(memory.events_text("sess_e", "main", keyword="不存在的话题", client=_FakeClient()))
    assert "老霍格" in text2


def test_embedding_disabled_never_calls_network(env, monkeypatch) -> None:
    _, events, _, memory = env
    monkeypatch.setattr(settings, "sik_embedding_model", "")

    async def _boom(*args, **kwargs):
        raise AssertionError("embedding 未启用时不应调用 embed_texts")

    monkeypatch.setattr(llm_embedding, "embed_texts", _boom)
    asyncio.run(events.upsert(_event("e1", "后房里莉娜在擦水桶", time_mark=60)))
    text = asyncio.run(memory.events_text("sess_e", "main", keyword="后房里", client=_FakeClient()))
    assert "后房里莉娜在擦水桶" in text


def test_embed_texts_parses_openai_compatible_response(monkeypatch) -> None:
    llm_embedding.reset_breaker()
    monkeypatch.setattr(settings, "sik_embedding_model", "emb-test")
    monkeypatch.setattr(settings, "sik_embedding_base_url", "http://emb.test/v1")
    monkeypatch.setattr(settings, "sik_embedding_api_key", "secret")
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "data": [
                {"index": 1, "embedding": [1.0, 2.0]},
                {"index": 0, "embedding": [0.5, 0.25]},
            ]
        })

    got = asyncio.run(llm_embedding.embed_texts(
        ["甲", "乙"], transport=httpx.MockTransport(handler)
    ))
    assert got == [[0.5, 0.25], [1.0, 2.0]]
    assert captured["url"] == "http://emb.test/v1/embeddings"
    assert captured["auth"] == "Bearer secret"
    assert captured["body"]["model"] == "emb-test"
    assert captured["body"]["input"] == ["甲", "乙"]

    def fail(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "no embeddings"})

    assert asyncio.run(llm_embedding.embed_texts(
        ["甲"], transport=httpx.MockTransport(fail)
    )) is None

    llm_embedding.reset_breaker()

    def bad_shape(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": []})

    assert asyncio.run(llm_embedding.embed_texts(
        ["甲"], transport=httpx.MockTransport(bad_shape)
    )) is None


def test_embed_texts_failure_open_circuit_breaker(monkeypatch) -> None:
    llm_embedding.reset_breaker()
    monkeypatch.setattr(settings, "sik_embedding_model", "breaker-test")
    monkeypatch.setattr(settings, "sik_embedding_base_url", "http://breaker.test/v1")
    monkeypatch.setattr(settings, "sik_embedding_api_key", "k")
    calls = {"n": 0}

    def fail(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(500)

    transport = httpx.MockTransport(fail)
    assert asyncio.run(llm_embedding.embed_texts(["甲"], transport=transport)) is None
    # 冷却期内不再发请求，直接回落
    assert asyncio.run(llm_embedding.embed_texts(["甲"], transport=transport)) is None
    assert calls["n"] == 1
    llm_embedding.reset_breaker()


def test_session_delete_cleans_embedding_cache(env, monkeypatch) -> None:
    db_path, events, _, memory = env
    calls: list[list[str]] = []
    _install_fake_embed(monkeypatch, {"后房里莉娜在擦水桶": [0.9, 0.1, 0.0],
                                      "屋里谁在忙活": [0.95, 0.2, 0.0]}, calls)
    asyncio.run(events.upsert(_event("e1", "后房里莉娜在擦水桶", time_mark=60)))
    asyncio.run(memory.events_text("sess_e", "main", keyword="屋里谁在忙活", client=_FakeClient()))
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0] == 1
    finally:
        conn.close()
    asyncio.run(SqliteSessionRepo().delete("sess_e"))
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0] == 0
    finally:
        conn.close()
