"""会话路由：创建 / 列表 / 详情 / 删除 / 片段补齐 / 时间轴。"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from src.api.deps import container
from src.core.di import Container
from src.core.exceptions import (E_BAD_REQUEST, E_SESSION_NOT_FOUND, E_SIK_NO_CARD,
                                 AppError, NotFoundError)
from src.core.schemas.common import StoryTime
from src.core.schemas.segment import StoredSegment
from src.services.character_service.service import CharacterService
from src.services.narrative_service.opening import build_opening_segments
from src.utils.world_paths import check_world_id

router = APIRouter(prefix="/api/sessions", tags=["session"])


class CreateSessionIn(BaseModel):
    title: str = Field(default="未命名冒险", max_length=60)
    world_id: str | None = "demo"
    demo: bool = False
    cards: list[str] = Field(default_factory=list, description=".sik 卡 id，创建时直接上场")
    opening: bool = Field(default=True, description="把角色卡的 first_mes 自动发成开场片段")


class AttachCardIn(BaseModel):
    card_id: str


def _ensure_world(c: Container, world_id: str | None) -> str:
    wid = check_world_id(world_id)
    if wid != "demo" and not any(w["world_id"] == wid for w in c.world.list_worlds()):
        raise AppError(E_BAD_REQUEST, f"世界不存在：{wid}")
    return wid


async def _attach_card(c: Container, session_id: str, card_id: str,
                       *, world_id: str | None = None) -> dict:
    meta = await c.sik.meta_of(card_id)
    if meta is None:
        raise NotFoundError(E_SIK_NO_CARD, "卡不存在", detail={"card_id": card_id})
    card_world = meta.get("world_id")
    if world_id and card_world and card_world != world_id:
        raise AppError(
            E_BAD_REQUEST,
            f"角色卡 {card_id} 属于世界 {card_world}，当前会话世界是 {world_id}",
        )
    card = await c.sik.get_card(card_id)
    state = CharacterService.state_from_card(card, session_id)
    await c.character_repo.upsert(state)
    tags = list(card.meta.tags or [])
    if any(t in ("主角", "protagonist", "player") for t in tags):
        await c.session_repo.update(session_id, protagonist_id=state.char_id)
    return {"char_id": state.char_id, "name": state.name, "tier": state.tier,
            "talkativeness": CharacterService.profile_dict(state).get("talkativeness")}


@router.post("")
async def create_session(body: CreateSessionIn, c: Container = Depends(container)) -> dict:
    session_id = f"sess_{uuid.uuid4().hex[:12]}"
    world_id = _ensure_world(c, body.world_id)
    # 快速开局（demo:true）自动带上的卡来自世界自己的 world.json（demo_cards），
    # 不在代码里写死任何题材的 NPC；玩家额外传的 cards 一起合并、去重
    card_ids = list(body.cards)
    if body.demo:
        for cid in c.world.demo_cards(world_id):
            if cid not in card_ids:
                card_ids.append(cid)
    # 先校验带上的卡，再落库：避免出现「会话建了但卡不属于这个世界」的半成品
    for card_id in card_ids:
        meta = await c.sik.meta_of(card_id)
        if meta is None:
            raise NotFoundError(E_SIK_NO_CARD, "卡不存在", detail={"card_id": card_id})
        card_world = meta.get("world_id")
        if card_world and card_world != world_id:
            raise AppError(
                E_BAD_REQUEST,
                f"角色卡 {card_id} 属于世界 {card_world}，当前会话世界是 {world_id}",
            )
    session = await c.session_repo.create(
        session_id=session_id, title=body.title, world_id=world_id, protagonist_id="player"
    )

    attached = []
    for card_id in card_ids:
        attached.append(await _attach_card(c, session_id, card_id, world_id=world_id))
    # 开场白：角色卡的 first_mes 自动发成开场片段（用 0 分钟的「开场」节点）
    opening_segments = 0
    if body.opening and card_ids:
        cards = []
        for card_id in card_ids:
            try:
                cards.append(await c.sik.get_card(card_id))
            except Exception:  # noqa: BLE001 - 某张卡读不到不应让开局失败
                continue
        segments = build_opening_segments(cards)
        if segments:
            node = await c.timeline.commit_turn(
                session_id, StoryTime.from_minutes(0), 0, "开场",
                c.world.default_scene(world_id) or None,
            )
            seq = await c.memory_repo.next_seq(session_id, "main")
            stored = [
                StoredSegment(
                    seg_id=f"seg_{uuid.uuid4().hex[:12]}",
                    session_id=session_id,
                    branch_id="main",
                    node_id=node.node_id,
                    seq=seq + i,
                    story_min=0,
                    segment=seg,
                )
                for i, seg in enumerate(segments)
            ]
            await c.memory.append_turn_segments(session_id, "main", stored)
            opening_segments = len(segments)
    # attach 可能把 protagonist_id 改成了卡里的主角，重新读一次再返回
    fresh = await c.session_repo.get(session_id)
    if fresh is not None:
        session = fresh
    if attached:
        session["cards"] = attached
    if opening_segments:
        session["opening_segments"] = opening_segments
    return session


@router.post("/{session_id}/cards")
async def attach_card(session_id: str, body: AttachCardIn,
                      c: Container = Depends(container)) -> dict:
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
    info = await _attach_card(c, session_id, body.card_id, world_id=session.get("world_id"))
    return {"ok": True, "character": info}


@router.get("")
async def list_sessions(world_id: str | None = None,
                        c: Container = Depends(container)) -> list[dict]:
    wid = check_world_id(world_id) if world_id else None
    return await c.session_repo.list(world_id=wid)


@router.get("/{session_id}")
async def get_session(session_id: str, c: Container = Depends(container)) -> dict:
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
    story_time = await c.timeline.current(session_id)
    return {
        "session": session,
        "story_time": story_time.model_dump(),
        "story_label": story_time.label(),
        "segment_count": await c.memory.count(session_id),
    }


@router.delete("/{session_id}")
async def delete_session(session_id: str, c: Container = Depends(container)) -> dict:
    ok = await c.session_repo.delete(session_id)
    if not ok:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
    return {"ok": True}


@router.get("/{session_id}/segments")
async def list_segments(session_id: str, since_seq: int = Query(default=0, ge=0),
                        c: Container = Depends(container)) -> dict:
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")

    # 热窗口 + 归档合并：长跃迁硬重置把旧片段搬进归档表，前端仍要能翻到
    items = await c.memory_repo.list_segments(
        session_id, session["branch_id"], since_seq=since_seq, limit=500
    )
    payload = [{
        "seg_id": s.seg_id, "seq": s.seq, "story_min": s.story_min,
        "node_id": s.node_id, "segment": s.segment.model_dump(),
    } for s in items]

    story_time = await c.timeline.current(session_id)
    return {"items": payload, "story_time": story_time.model_dump()}


@router.get("/{session_id}/timeline")
async def list_timeline(session_id: str, c: Container = Depends(container)) -> dict:
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
    nodes = await c.timeline.list_nodes(session_id)
    return {"items": [{
        "node_id": n.node_id, "parent_id": n.parent_id, "branch_id": n.branch_id,
        "story_min": n.story_time.total_minutes, "story_label": n.story_time.label(),
        "action_type": n.action_type, "duration_min": n.duration_min, "status": n.status,
    } for n in nodes]}


@router.get("/{session_id}/characters")
async def list_characters(session_id: str, c: Container = Depends(container)) -> dict:
    """当前角色状态：关系分、情绪、持有物、所在区域（剧情页面板用）。"""
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
    protagonist = session.get("protagonist_id") or ""
    states = await c.characters.list_states(
        session_id, session.get("branch_id") or "main", limit=100
    )
    items = []
    for s in states:
        profile = CharacterService.profile_dict(s)
        items.append({
            "char_id": s.char_id,
            "card_id": s.card_id,
            "name": s.name or s.char_id,
            "identity": profile.get("identity", ""),
            "tier": s.tier,
            "relation": profile.get("relation", ""),
            "relation_score": s.relation_score,
            "mood": s.mood,
            "holdings": list(s.holdings),
            "area_id": s.area_id,
            "appear_count": s.appear_count,
            "last_speech_min": s.last_speech_min,
            "status": s.status,
            "is_protagonist": s.char_id == protagonist,
        })
    return {"ok": True, "items": items, "count": len(items)}


@router.get("/{session_id}/events")
async def list_events(session_id: str, keyword: str = Query(default="", max_length=60),
                      limit: int = Query(default=100, ge=1, le=300),
                      c: Container = Depends(container)) -> dict:
    """记忆 / 传闻：事件记忆列表，关键词命中优先；offscreen 标记不在场事件。"""
    session = await c.session_repo.get(session_id)
    if session is None:
        raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
    kw = keyword.strip()
    if kw:
        events = await c.event_repo.search(session_id, kw, session["branch_id"], limit=limit)
    else:
        events = await c.event_repo.recent(session_id, session["branch_id"], limit=limit)
    items = []
    for e in events:
        items.append({
            "event_id": e.event_id,
            "time_mark": e.time_mark,
            "story_label": StoryTime.from_minutes(e.time_mark).label(),
            "summary": e.summary,
            "importance": e.importance,
            "tags": e.tags,
            "participants": e.participants,
            "memory_level": e.memory_level,
            "status": e.status,
            "offscreen": "tick" in (e.tags or []),
        })
    return {"ok": True, "items": items, "count": len(items)}