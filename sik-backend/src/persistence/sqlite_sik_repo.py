"""`.sik` 卡库仓储：只登记元信息与文件路径，卡内容始终以文件为准。"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from src.core import db
from src.core.abstractions.sik_repo import SikRepo


def _row_to_meta(row) -> dict[str, Any]:
    return {
        "card_id": row["card_id"],
        "name": row["name"],
        "sha256": row["sha256"],
        "file_path": row["file_path"],
        "source": row["source"],
        "origin_ref": json.loads(row["origin_ref"]) if row["origin_ref"] else None,
        "tags": json.loads(row["tags"] or "[]"),
        "created_at": row["created_at"],
    }


class SqliteSikRepo(SikRepo):
    async def save_card(self, card_id: str, name: str, sha256: str,
                        file_path: str, source: str = "native",
                        origin_ref: dict | None = None,
                        tags: list[str] | None = None) -> None:
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO sik_card (card_id, name, sha256, file_path, source, "
                    "origin_ref, tags) VALUES (:cid, :name, :sha, :path, :src, :origin, :tags) "
                    "ON CONFLICT(card_id) DO UPDATE SET name=:name, sha256=:sha, "
                    "file_path=:path, source=:src, origin_ref=:origin, tags=:tags"
                ),
                {
                    "cid": card_id, "name": name, "sha": sha256, "path": file_path,
                    "src": source,
                    "origin": json.dumps(origin_ref, ensure_ascii=False) if origin_ref else None,
                    "tags": json.dumps(tags or [], ensure_ascii=False),
                },
            )

    async def get_card_meta(self, card_id: str) -> dict[str, Any] | None:
        async with db.read_session() as s:
            r = await s.execute(
                text("SELECT card_id, name, sha256, file_path, source, origin_ref, tags, "
                     "created_at FROM sik_card WHERE card_id = :cid"),
                {"cid": card_id},
            )
            row = r.mappings().first()
            return _row_to_meta(row) if row else None

    async def list_cards(self, query: str = "", limit: int = 200) -> list[dict[str, Any]]:
        sql = ("SELECT card_id, name, sha256, file_path, source, origin_ref, tags, created_at "
               "FROM sik_card")
        params: dict[str, Any] = {"limit": max(1, min(limit, 500))}
        if query:
            sql += " WHERE name LIKE :q OR tags LIKE :q"
            params["q"] = f"%{query}%"
        sql += " ORDER BY created_at DESC LIMIT :limit"
        async with db.read_session() as s:
            r = await s.execute(text(sql), params)
            return [_row_to_meta(row) for row in r.mappings()]

    async def delete_card(self, card_id: str) -> bool:
        async with db.write_session() as s:
            r = await s.execute(text("DELETE FROM sik_card WHERE card_id = :cid"), {"cid": card_id})
            return bool(r.rowcount)

    async def find_by_fingerprint(self, sha256: str) -> dict[str, Any] | None:
        async with db.read_session() as s:
            r = await s.execute(
                text("SELECT card_id, name, sha256, file_path, source, origin_ref, tags, "
                     "created_at FROM sik_card WHERE sha256 = :sha"),
                {"sha": sha256},
            )
            row = r.mappings().first()
            return _row_to_meta(row) if row else None

    # ---- 转换任务（一期只做登记，转换器二期实现） ----
    async def create_task(self, task_id: str, filename: str) -> None:
        async with db.write_session() as s:
            await s.execute(
                text("INSERT INTO converter_task (task_id, filename, status) "
                     "VALUES (:tid, :fn, 'queued')"),
                {"tid": task_id, "fn": filename},
            )

    async def update_task(self, task_id: str, status: str,
                          error_code: str | None = None,
                          preview: dict | None = None) -> None:
        async with db.write_session() as s:
            await s.execute(
                text("UPDATE converter_task SET status=:st, error_code=:err, preview=:pv "
                     "WHERE task_id = :tid"),
                {
                    "tid": task_id, "st": status, "err": error_code,
                    "pv": json.dumps(preview, ensure_ascii=False) if preview else None,
                },
            )

    async def get_task(self, task_id: str) -> dict[str, Any] | None:
        async with db.read_session() as s:
            r = await s.execute(
                text("SELECT task_id, filename, status, error_code, preview, created_at "
                     "FROM converter_task WHERE task_id = :tid"),
                {"tid": task_id},
            )
            row = r.mappings().first()
            if not row:
                return None
            return {
                "task_id": row["task_id"], "filename": row["filename"],
                "status": row["status"], "error_code": row["error_code"],
                "preview": json.loads(row["preview"]) if row["preview"] else None,
                "created_at": row["created_at"],
            }
