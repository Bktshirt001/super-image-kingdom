"""角色运行时仓储：SQLite 实现（演示最小集）。

人设暂存在 `character_state.extra` 里（表里没有 notes 列，且人设是过渡方案）：
    extra = {"notes": {...}, "mood": "...", "holdings": [...]}   正常的人设 + 成长状态
    extra = {"notes_raw": "...", "mood": "...", "holdings": [...]} 不是合法 JSON 的原文，原样留存
读出时还原成 CharacterState.notes/mood/holdings，服务层无需感知存储细节。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from src.core import db
from src.core.schemas.character import CharacterState

DEFAULT_MOOD = "未知"


def _notes_to_extra(notes: str, mood: str = "", holdings: list[str] | None = None) -> str:
    raw = (notes or "").strip()
    payload: dict[str, Any] = {}
    if raw:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            payload["notes_raw"] = raw
        else:
            if isinstance(data, dict):
                payload["notes"] = data
            else:
                payload["notes_raw"] = raw
    mood_text = (mood or "").strip()
    if mood_text and mood_text != DEFAULT_MOOD:
        payload["mood"] = mood_text
    clean_holdings = [str(h) for h in (holdings or []) if str(h).strip()]
    if clean_holdings:
        payload["holdings"] = clean_holdings
    return json.dumps(payload, ensure_ascii=False)


def _extra_dict(extra: Any) -> dict[str, Any]:
    if not extra:
        return {}
    try:
        data = json.loads(extra) if isinstance(extra, str) else dict(extra)
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _extra_to_notes(extra: Any) -> str:
    data = _extra_dict(extra)
    notes = data.get("notes")
    if isinstance(notes, dict):
        return json.dumps(notes, ensure_ascii=False)
    raw = data.get("notes_raw")
    return raw if isinstance(raw, str) else ""


def _extra_to_mood(extra: Any) -> str:
    mood = _extra_dict(extra).get("mood")
    return mood if isinstance(mood, str) and mood.strip() else DEFAULT_MOOD


def _extra_to_holdings(extra: Any) -> list[str]:
    holdings = _extra_dict(extra).get("holdings")
    if not isinstance(holdings, list):
        return []
    return [str(h) for h in holdings if str(h).strip()]


class SqliteCharacterRepo:
    async def upsert(self, state: CharacterState) -> None:
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO character_state (session_id, branch_id, char_id, card_id, name, "
                    "tier, memory_level, area_id, relation_score, appear_count, first_appear_min, "
                    "last_triggered_min, last_speech_min, weight, status, extra) VALUES "
                    "(:sid, :bid, :cid, :card, :name, :tier, :ml, :area, :rel, :cnt, :first, "
                    ":last, :speech, :w, :status, :extra) "
                    "ON CONFLICT(session_id, branch_id, char_id) DO UPDATE SET "
                    "name=:name, tier=:tier, memory_level=:ml, area_id=:area, "
                    "relation_score=:rel, appear_count=:cnt, last_triggered_min=:last, "
                    "last_speech_min=:speech, weight=:w, status=:status, extra=:extra"
                ),
                {
                    "sid": state.session_id, "bid": state.branch_id, "cid": state.char_id,
                    "card": state.card_id, "name": state.name, "tier": state.tier,
                    "ml": state.memory_level, "area": state.area_id,
                    "rel": state.relation_score, "cnt": state.appear_count,
                    "first": state.first_appear_min, "last": state.last_triggered_min,
                    "speech": state.last_speech_min, "w": state.weight, "status": state.status,
                    "extra": _notes_to_extra(state.notes, state.mood, state.holdings),
                },
            )

    async def list_active(self, session_id: str, branch_id: str = "main",
                          limit: int = 50) -> list[CharacterState]:
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT session_id, branch_id, char_id, card_id, name, tier, memory_level, "
                    "area_id, relation_score, appear_count, first_appear_min, last_triggered_min, "
                    "last_speech_min, weight, status, extra FROM character_state "
                    "WHERE session_id = :sid AND branch_id = :bid AND status = 'active' "
                    "ORDER BY weight DESC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "n": limit},
            )
            return [_row_to_state(dict(x)) for x in r.mappings()]

    async def list_all(self, session_id: str, branch_id: str = "main",
                       limit: int = 200) -> list[CharacterState]:
        """分支拷贝要连 archived/cold 一起搬，否则新存档会丢人。"""
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT session_id, branch_id, char_id, card_id, name, tier, memory_level, "
                    "area_id, relation_score, appear_count, first_appear_min, last_triggered_min, "
                    "last_speech_min, weight, status, extra FROM character_state "
                    "WHERE session_id = :sid AND branch_id = :bid "
                    "ORDER BY weight DESC LIMIT :n"
                ),
                {"sid": session_id, "bid": branch_id, "n": limit},
            )
            return [_row_to_state(dict(x)) for x in r.mappings()]

    async def get(self, session_id: str, branch_id: str, char_id: str) -> CharacterState | None:
        async with db.read_session() as s:
            r = await s.execute(
                text(
                    "SELECT session_id, branch_id, char_id, card_id, name, tier, memory_level, "
                    "area_id, relation_score, appear_count, first_appear_min, last_triggered_min, "
                    "last_speech_min, weight, status, extra FROM character_state "
                    "WHERE session_id = :sid AND branch_id = :bid AND char_id = :cid"
                ),
                {"sid": session_id, "bid": branch_id, "cid": char_id},
            )
            row = r.mappings().first()
            return _row_to_state(dict(row)) if row else None

    async def touch_speech(self, session_id: str, branch_id: str, char_id: str,
                           now_min: int) -> None:
        async with db.write_session() as s:
            await s.execute(
                text(
                    "UPDATE character_state SET last_speech_min = :now, "
                    "last_triggered_min = :now, appear_count = appear_count + 1 "
                    "WHERE session_id = :sid AND branch_id = :bid AND char_id = :cid"
                ),
                {"now": now_min, "sid": session_id, "bid": branch_id, "cid": char_id},
            )


def _row_to_state(row: dict[str, Any]) -> CharacterState:
    extra = row.get("extra")
    return CharacterState(
        char_id=row["char_id"], session_id=row["session_id"], branch_id=row["branch_id"],
        card_id=row["card_id"], name=row["name"] or "", tier=row["tier"] or "extra",
        memory_level=row["memory_level"] or "L3", area_id=row["area_id"],
        relation_score=int(row["relation_score"] or 0), mood=_extra_to_mood(extra),
        holdings=_extra_to_holdings(extra),
        appear_count=int(row["appear_count"] or 0),
        first_appear_min=int(row["first_appear_min"] or 0),
        last_triggered_min=int(row["last_triggered_min"] or 0),
        last_speech_min=row["last_speech_min"], weight=int(row["weight"] or 3),
        status=row["status"] or "active", notes=_extra_to_notes(extra),
    )