"""设置仓储：键值表，值统一存 JSON 文本。"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from src.core import db


class SqliteSettingRepo:
    async def get(self, key: str) -> Any | None:
        async with db.read_session() as s:
            r = await s.execute(
                text("SELECT value FROM app_setting WHERE key = :k"), {"k": key}
            )
            row = r.first()
        if not row:
            return None
        try:
            return json.loads(row[0])
        except (TypeError, json.JSONDecodeError):
            return row[0]

    async def set(self, key: str, value: Any) -> None:
        raw = json.dumps(value, ensure_ascii=False)
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO app_setting (key, value, updated_at) VALUES (:k, :v, datetime('now')) "
                    "ON CONFLICT(key) DO UPDATE SET value = :v, updated_at = datetime('now')"
                ),
                {"k": key, "v": raw},
            )

    async def all(self) -> dict[str, Any]:
        async with db.read_session() as s:
            r = await s.execute(text("SELECT key, value FROM app_setting"))
            out: dict[str, Any] = {}
            for k, v in r.all():
                try:
                    out[k] = json.loads(v)
                except (TypeError, json.JSONDecodeError):
                    out[k] = v
            return out