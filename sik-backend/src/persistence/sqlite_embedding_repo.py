"""向量缓存仓储：按会话/分支/类型缓存 embedding（JSON 文本存 SQLite）。

cache 只是加速层：丢失、换模型、内容变更都可以重算，不参与存档包与快照。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import bindparam, text

from src.core import db


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SqliteEmbeddingRepo:
    async def get_many(self, session_id: str, branch_id: str, kind: str,
                       ref_hashes: dict[str, str], *, model: str = "") -> dict[str, list[float]]:
        """取缓存向量：只返回 model 与 content_hash 都对得上的行。"""
        if not ref_hashes:
            return {}
        sql = text(
            "SELECT ref_id, vector, model, content_hash FROM embedding_cache "
            "WHERE session_id = :sid AND branch_id = :bid AND kind = :kind "
            "AND ref_id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        try:
            async with db.read_session() as s:
                r = await s.execute(sql, {
                    "sid": session_id, "bid": branch_id, "kind": kind,
                    "ids": list(ref_hashes.keys()),
                })
                out: dict[str, list[float]] = {}
                for row in r.mappings():
                    if model and (row["model"] or "") != model:
                        continue
                    if (row["content_hash"] or "") != ref_hashes.get(row["ref_id"]):
                        continue
                    try:
                        vec = json.loads(row["vector"] or "[]")
                    except Exception:  # noqa: BLE001 - 坏缓存按未命中处理
                        continue
                    if isinstance(vec, list) and vec:
                        out[row["ref_id"]] = [float(x) for x in vec]
                return out
        except Exception:  # noqa: BLE001 - 缓存表缺失/损坏时按未命中回落
            return {}

    async def save_many(self, session_id: str, branch_id: str, kind: str,
                        vectors: dict[str, list[float]],
                        hashes: dict[str, str], *, model: str = "") -> int:
        if not vectors:
            return 0
        now = _now()
        rows: list[dict[str, Any]] = []
        for ref_id, vec in vectors.items():
            if not vec:
                continue
            rows.append({
                "sid": session_id, "bid": branch_id, "kind": kind, "rid": ref_id,
                "model": model or "", "hash": hashes.get(ref_id, ""),
                "dim": len(vec),
                "vec": json.dumps(vec, ensure_ascii=False),
                "ts": now,
            })
        if not rows:
            return 0
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO embedding_cache (session_id, branch_id, kind, ref_id, "
                    "model, content_hash, dim, vector, updated_at) "
                    "VALUES (:sid, :bid, :kind, :rid, :model, :hash, :dim, :vec, :ts) "
                    "ON CONFLICT(session_id, branch_id, kind, ref_id) DO UPDATE SET "
                    "model = :model, content_hash = :hash, dim = :dim, vector = :vec, "
                    "updated_at = :ts"
                ),
                rows,
            )
        return len(rows)
