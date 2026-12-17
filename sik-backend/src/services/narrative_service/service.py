"""行文编排服务（演示最小集 + 控制服务接入）。

一轮的完整链路：
  1. 读会话与当前剧情时间；
  2. 标注本轮耗时（玩家明说就照办，没明说就让模型读这句话的跨度）并推进时间、
     落时间轴节点（**整轮只推进一次**）；
  3. 取热窗口上下文 + 世界观核心 + 在场角色；
  4. 注意力调度：给在场 NPC 打分，选出本轮可开口的人（speakers）与只做反应的（passive）；
  5. B 路旁白 与 A 路台词 并行生成；
  6. C 路合并、校验；
  7. 发言控制裁决：硬上限 / 循环检测 / 玩家信号 → stop | continue | break；
     continue 时回到第 4 步再生成一轮（自动链，最多 max_auto_chain 轮）；
  8. 玩家自己的那句话作为一条 speech 片段排在本轮最前（`build_player_segment`，有引号就拆动作/台词）；
  9. 全部片段按 seq 连续落库；
 10. 记忆老化（事件降级）与长跃迁硬重置（摘要→归档→清空热窗口）；
 11. 落节点快照（记忆摘要 / 角色状态 / 位置 / 图版本），供回溯与分叉使用。

时间模型说明：自动链追加的轮次不重复推进时间——「一回合只推进一次」是时间轴的铁律，
片段自身的 duration 只表示叙事时长，不参与剧情时钟。玩家片段 duration=0，不占时长，
也不占 max_segments 的 8 段生成预算（否则玩家自己的话会被挤掉）。

 11. 节点快照。
 12. 轮末实体扫描：本轮新出现的有名人物按 0.85 相似度去重后自动建档（mock/失败静默跳过）。
 13. 轮末世界观衍生：从剧情里提炼可复用的新设定写入 world_derived（待人工确认后生效）；
     快照记录本节点新增的衍生 id，分叉时这些条目会一起复制。

仍未接入：向量检索、世界观衍生条目自动回写 md（现在是人工确认后在检索层生效）。
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress

# 流式阶段回调：{type:"draft", kind, round, items}，由路由层转发到 WebSocket
OnEvent = Callable[[dict], Awaitable[None]]

from src.core.exceptions import (
    E_NARR_EMPTY,
    E_SESSION_NOT_FOUND,
    E_TURN_CANCELLED,
    AppError,
    NotFoundError,
)
from src.core.schemas.character import CharacterState
from src.core.schemas.control import RoundState
from src.core.schemas.memory import EventMemory
from src.core.schemas.segment import NarrativeSegment, SpeechSegment, StoredSegment
from src.llm.factory import LLMFactory
from src.llm.tasks import (
    character_update_task,
    entity_match_task,
    entity_scan_task,
    narrative_task,
    speech_task,
    suggest_task,
    world_derive_task,
    world_tick_task,
)
from src.services.attention_service.service import (
    POOL_MAX,
    AttentionService,
    npc_state_of,
    select_candidates,
)
from src.services.character_service.service import CharacterService
from src.services.control_service.service import (
    CLOSING_TEXT,
    accumulate,
    decide,
    detect_loop,
    speech_texts,
)
from src.services.memory_service.service import MemoryService
from src.services.narrative_service.orchestrator import closing_narrative, orchestrate, total_duration
from src.services.narrative_service.player_segment import build_player_segment
from src.services.narrative_service.tick import (
    MAX_TICK_AREAS,
    TICK_SILENCE_TEXT,
    clamp_tick_minutes,
    group_states_by_area,
    is_audible,
    offscreen_importance,
    offscreen_summary,
    pick_tick_areas,
)
from src.services.snapshot_service.service import SnapshotService
from src.services.timeline_service.action_type import infer_action_type
from src.services.space_service.service import (
    SpaceService,
    default_graph,
    detect_player_move,
)
from src.services.timeline_service.service import TimelineService
from src.services.world_service.service import WorldService
from src.persistence.sqlite_memory_repo import SqliteMemoryRepo
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.utils.text_helper import new_id, similarity
from src.utils.token_counter import estimate_tokens

# 演示阶段的硬保护：自动链最多再生成几轮（与控制服务 MAX_AUTO_CHAIN 对齐，防死循环）
MAX_ROUNDS = 4


def _with_round_context(base: str, segments: list) -> str:
    """把本轮已生成的片段追加进上下文：自动链的下一轮要看到刚发生的事，且不要重复。"""
    lines: list[str] = []
    for seg in segments:
        if isinstance(seg, NarrativeSegment):
            lines.append(seg.content)
        elif isinstance(seg, SpeechSegment):
            lines.append(f"{seg.name}：{seg.text}")
    if not lines:
        return base
    extra = "\n".join(lines)
    if len(extra) > 1200:
        extra = extra[-1200:]
    block = f"【本回合刚发生（接着往下写，不要重复）】\n{extra}"
    return f"{base}\n\n{block}" if base else block


def _attach_avatar_refs(segments: list, states: list[CharacterState]) -> list:
    """给带卡角色的台词挂上头像地址（前端气泡会取 /api/sik/<card_id>/avatar）。"""
    card_of = {s.char_id: s.card_id for s in states if s.card_id}
    out: list = []
    for seg in segments:
        if isinstance(seg, SpeechSegment) and not seg.avatar_ref:
            card_id = card_of.get(seg.char_id)
            if card_id:
                seg = seg.model_copy(update={"avatar_ref": f"/api/sik/{card_id}/avatar"})
        out.append(seg)
    return out


def _raise_if_cancelled(cancel_event: asyncio.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise AppError(E_TURN_CANCELLED, "已停止生成", status=409)


async def _await_cancellable(awaitable, cancel_event: asyncio.Event | None):
    """等待一个协程；取消开关被置位时立刻取消它并抛 E_TURN_CANCELLED。"""
    if cancel_event is None:
        return await awaitable
    task = asyncio.ensure_future(awaitable)
    cancel_wait = asyncio.create_task(cancel_event.wait())
    try:
        done, _ = await asyncio.wait(
            {task, cancel_wait}, return_when=asyncio.FIRST_COMPLETED
        )
        if task in done:
            return task.result()
        task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await task
        raise AppError(E_TURN_CANCELLED, "已停止生成", status=409)
    except asyncio.CancelledError:
        task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await task
        raise
    finally:
        cancel_wait.cancel()
        with suppress(asyncio.CancelledError):
            await cancel_wait


class NarrativeService:
    def __init__(
        self,
        *,
        sessions: SqliteSessionRepo,
        timeline: TimelineService,
        memory: MemoryService,
        memory_repo: SqliteMemoryRepo,
        characters: CharacterService,
        world: WorldService,
        attention: AttentionService | None = None,
        space: SpaceService | None = None,
        snapshots: SnapshotService | None = None,
        derived_repo=None,
    ) -> None:
        self._sessions = sessions
        self._timeline = timeline
        self._memory = memory
        self._memory_repo = memory_repo
        self._characters = characters
        self._world = world
        self._attention = attention or AttentionService(characters)
        self._space = space
        self._snapshots = snapshots
        self._derived = derived_repo

    async def produce_turn(
        self,
        session_id: str,
        user_input: str,
        *,
        scene: str = "",
        profile=None,
        branch_id: str = "main",
        mode: str = "player",
        on_event: OnEvent | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> dict:
        session = await self._sessions.get(session_id)
        if session is None:
            raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
        _raise_if_cancelled(cancel_event)
        # 玩家没传 scene 时用「这个世界的默认场景」（world.json），不写死任何题材
        scene = await self._resolve_scene(session, scene)
        scene_text = scene or "（未指定场景）"

        story_time = await self._timeline.current(session_id)
        client = LLMFactory.get(profile)

        # 1) 耗时标注 → 推进时间 → 落节点（整轮唯一一次推进）
        #    玩家没明说时间时，让模型从这句话里读跨度（llm_estimated），失败回落规则默认
        action_type = infer_action_type(user_input)
        duration = await _await_cancellable(
            self._timeline.estimate_duration(
                user_input, action_type, story_time=story_time, client=client, scene=scene_text
            ),
            cancel_event,
        )
        new_time = await self._timeline.advance(session_id, duration.duration_min)
        node = await self._timeline.commit_turn(
            session_id, new_time, duration.duration_min, action_type, scene or None
        )

        # 2) 上下文三件套：热窗口 + 「听来的传闻」（不在场事件只回灌一次）+ 线索往事
        ctx_text = await self._memory.hot_text(session_id, branch_id)
        rumors = await self._memory.take_rumors(
            session_id, branch_id, now_min=new_time.total_minutes
        )
        if rumors:
            rumor_lines = "\n".join(f"- {e.summary}" for e in rumors)
            block = (
                "【你后来听人说起（你当时不在场，只能以转述口吻提及，不要当成亲眼所见）】\n"
                f"{rumor_lines}"
            )
            ctx_text = f"{ctx_text}\n\n{block}" if ctx_text else block
        events_text = await self._memory.events_text(
            session_id, branch_id, keyword=user_input, client=client
        )
        if events_text:
            ctx_text = f"{ctx_text}\n\n【相关往事】\n{events_text}" if ctx_text else \
                f"【相关往事】\n{events_text}"
        core = await self._world.load_core(
            session.get("world_id"), session_id=session_id, branch_id=branch_id
        )
        world_hits = await self._world.search(
            session.get("world_id"), user_input, limit=3,
            session_id=session_id, branch_id=branch_id,
        )
        if world_hits:
            lines = "\n".join(f"- {h['title']}：{h['summary']}" for h in world_hits)
            ctx_text = (f"{ctx_text}\n\n【世界观相关】\n{lines}" if ctx_text
                        else f"【世界观相关】\n{lines}")
        states = await self._characters.list_states(session_id, branch_id, limit=POOL_MAX)
        lore_text = self._character_lore(states, f"{user_input} {scene_text}")
        recent_speeches = await self._memory.recent_speech_texts(session_id, branch_id, n=3)

        # 2.5) 听觉空间：区域图（按场景复用）+ 角色位置（按存档）
        location_id = (scene or "default_scene").strip()
        protagonist = session.get("protagonist_id") or "player"
        # 主角有卡但不是 NPC：不进调度池，也不会被台词任务选中
        npc_states = [s for s in states if s.char_id != protagonist]
        graph, positions, player_area = await _await_cancellable(
            self._prepare_space(
                session_id, branch_id, location_id, scene_text, npc_states, protagonist, client
            ),
            cancel_event,
        )
        names = {s.char_id: s.name for s in npc_states if s.name}
        player_name = await self._characters.name_of(session_id, protagonist) or "玩家"
        names.setdefault(protagonist, player_name)

        # 3) 生成循环：玩家模式一轮即停；自动模式按控制裁决继续
        round_state = RoundState(mode="auto" if mode == "auto" else "player")
        collected: list = []
        dropped: list[str] = []
        spoken: set[str] = set()
        candidates = None
        decision = None

        loop_ctx = ctx_text
        loop_recent = list(recent_speeches)

        while True:
            _raise_if_cancelled(cancel_event)
            candidates = select_candidates(
                [npc_state_of(s, area_id=positions.get(s.char_id)) for s in npc_states],
                topic=user_input,
                graph=graph,                       # 听觉空间：按 hear_cost 折算空间分
                center_area=player_area,           # 对话中心默认在主角所在区
                player_area=player_area,
                now_min=new_time.total_minutes,
                just_spoke=spoken,                 # 本回合已开过口的人按「刚说过」算冷却
            )
            speaker_briefs, passive_briefs = AttentionService.briefs_for(candidates, states)

            round_no = round_state.chain_count + 1
            narrative_partial = None
            speech_partial = None
            if on_event is not None:
                async def _emit_draft(kind: str, items: list[dict], _r: int = round_no) -> None:
                    await on_event({"type": "draft", "kind": kind, "round": _r, "items": items})

                narrative_partial = lambda items: _emit_draft("narrative", items)
                speech_partial = lambda items: _emit_draft("speech", items)

            narratives, speeches = await _await_cancellable(
                asyncio.gather(
                    narrative_task.run(client, ctx_text=loop_ctx, core=core,
                                       scene=scene_text, story_time=new_time, user_input=user_input,
                                       passive=passive_briefs, lore_text=lore_text,
                                       on_partial=narrative_partial),
                    speech_task.run(client, candidates=speaker_briefs, ctx_text=loop_ctx,
                                    core=core, scene=scene_text, user_input=user_input,
                                    lore_text=lore_text, on_partial=speech_partial),
                ),
                cancel_event,
            )

            segments, round_dropped = orchestrate(narratives, speeches)
            dropped.extend(round_dropped)

            if not segments:
                break

            collected.extend(segments)
            round_state = accumulate(round_state, segments)
            spoken |= {s.char_id for s in segments if isinstance(s, SpeechSegment)}

            decision = decide(
                round_state,
                mode=round_state.mode,
                loop=detect_loop(speech_texts(segments), loop_recent),
            )
            if decision.signal != "continue":
                break
            if round_state.chain_count + 1 >= MAX_ROUNDS:
                decision = decision.model_copy(update={"signal": "stop",
                                                       "reason": "max_rounds"})
                break
            # 自动链：下一轮要看到这一轮刚发生的事，并把它当成最近的对话来查重
            loop_ctx = _with_round_context(loop_ctx, segments)
            loop_recent = [*loop_recent, *speech_texts(segments)][-3:]
            round_state = round_state.model_copy(
                update={"chain_count": round_state.chain_count + 1}
            )

        # 4) 收尾：完全没内容时给一句兜底旁白；触顶/复读时补一句收尾旁白
        if not collected:
            collected = [closing_narrative("四周安静下来，没有人接话。")]
            dropped.append(E_NARR_EMPTY)
        elif decision is not None and decision.add_closing_narrative:
            collected.append(closing_narrative(CLOSING_TEXT))

        # 4.5) 玩家自己的那句话：永远排在本轮最前面（否则聊天记录里只有旁白和 NPC 在说话）
        player_segment = build_player_segment(
            user_input, char_id=protagonist, name=player_name
        )
        if player_segment is not None:
            collected = [player_segment, *collected]
        collected = _attach_avatar_refs(collected, states)

        # 5) 落库：seq 连续，story_min 统一为本轮结束时刻
        seq = await self._memory_repo.next_seq(session_id, branch_id)
        stored: list[StoredSegment] = []
        for seg in collected:
            stored.append(StoredSegment(
                seg_id=f"seg_{uuid.uuid4().hex[:12]}",
                session_id=session_id,
                branch_id=branch_id,
                node_id=node.node_id,
                seq=seq,
                story_min=new_time.total_minutes,
                segment=seg,
            ))
            seq += 1
        await self._memory.append_turn_segments(session_id, branch_id, stored)

        speaker_ids = [s.char_id for s in collected if isinstance(s, SpeechSegment)]
        if speaker_ids:
            await self._characters.touch_speakers(
                session_id, branch_id, speaker_ids, new_time.total_minutes
            )

        # 6) 增量移动：玩家原话里的移动优先，其次从本轮旁白里读「谁走到哪」（最多 2 人/轮）
        if self._space is not None and graph.areas:
            narrative_text = "".join(
                s.content for s in collected if isinstance(s, NarrativeSegment)
            )
            player_move = detect_player_move(user_input, graph)
            positions = await self._space.apply_and_save(
                session_id, branch_id, graph, positions, narrative_text, names,
                player_move=player_move, protagonist=protagonist,
            )

        # 6.2) 角色成长：从本轮剧情抽取关系/情绪/持有物的变化并写回
        growth = await self._update_growth(
            client, npc_states, collected, user_input=user_input
        )
        # 6.3) 实体扫描：本轮新出现的有名人物自动建档（按 0.85 相似度去重）
        new_characters = await self._scan_entities(
            client, session_id, branch_id, collected,
            states=states, story_min=new_time.total_minutes, user_input=user_input,
        )
        # 6.4) 世界观衍生：剧情里提炼出的新设定写入 world_derived（待人工确认）
        derived = await self._derive_world(
            client, session_id, branch_id,
            world_id=session.get("world_id") or "",
            node_id=node.node_id, story_min=new_time.total_minutes,
            segments=collected, scene=scene_text, user_input=user_input,
        )

        # 6.5) 记忆老化：事件降级零 Token；长跃迁需真实模型摘要，摘要失败则不清空
        aged = await self._memory.age_events(
            session_id, branch_id, new_time.total_minutes
        )
        reset = await self._memory.maybe_reset_on_long_jump(
            session_id, branch_id,
            duration_min=duration.duration_min,
            story_min=new_time.total_minutes,
            client=client,
            participants=list(names.values()),
        )

        # 7) 节点快照：回溯/分叉唯一的依据（记忆摘要 + 角色状态 + 位置 + 图版本 + 热窗口尾巴）
        if self._snapshots is not None:
            await self._snapshots.capture(
                session_id=session_id,
                branch_id=branch_id,
                node_id=node.node_id,
                story_time=new_time,
                memory_digest=events_text or f"{new_time.label()} · 本轮 {len(collected)} 段剧情",
                positions=positions,
                graph_version=graph.graph_version,
                derived_world_ids=[d["wid"] for d in derived],
                hot_tail=[s.model_dump(mode="json") for s in stored[-3:]],
            )

        await self._sessions.update(session_id, state="idle")

        return {
            "node_id": node.node_id,
            "story_time": new_time.model_dump(),
            "story_label": new_time.label(),
            "period": new_time.period(),
            "duration_min": duration.duration_min,
            "duration_source": duration.source,
            "duration_note": duration.note,
            "action_type": action_type,
            "segments": [s.model_dump() for s in collected],
            "total_duration": total_duration(collected),
            "dropped": dropped,
            "seq_from": stored[0].seq if stored else 0,
            "seq_to": stored[-1].seq if stored else 0,
            "signal": decision.signal if decision else "stop",
            "chain_count": round_state.chain_count,
            "hit_hard_limit": bool(decision and decision.hit_hard_limit),
            "attention": {
                "center_area": candidates.center_area if candidates else None,
                "speakers": [n.model_dump() for n in candidates.speakers] if candidates else [],
                "passive": [n.model_dump() for n in candidates.passive] if candidates else [],
                "scores": [s.model_dump() for s in candidates.scores] if candidates else [],
            },
            "space": {
                "location_id": location_id,
                "player_area": positions.get(protagonist) or player_area,
                "areas": [a.model_dump() for a in graph.areas],
                "positions": positions,
            },
            "memory": {
                "aged_kept": len(aged.kept),
                "aged_downgraded": len(aged.downgraded),
                "aged_dropped": len(aged.dropped),
                "reset": reset,
            },
            "growth": growth,
            "new_characters": new_characters,
            "world_derived": derived,
            "rumors": [e.summary for e in rumors],
            "llm": {
                "provider": getattr(client, "provider", "unknown"),
                "model": getattr(client, "model", "unknown"),
                "prompt_tokens_est": estimate_tokens(ctx_text),
            },
        }

    async def produce_tick(
        self,
        session_id: str,
        *,
        minutes: int | None = None,
        scene: str = "",
        profile=None,
        branch_id: str = "main",
        on_event: OnEvent | None = None,
        max_areas: int | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> dict:
        """世界自主运转：玩家不说话，时间照走，NPC 在各自区域里活动。

        只有「听得见」的区域（同区 hear_cost=0、相邻=1）才变成剧情片段；
        听不见的区域不打断剧情，写成一条事件记忆，之后可以被角色「听说过」。
        """
        session = await self._sessions.get(session_id)
        if session is None:
            raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
        _raise_if_cancelled(cancel_event)
        scene = await self._resolve_scene(session, scene)
        scene_text = scene or "（未指定场景）"

        client = LLMFactory.get(profile)
        elapsed = clamp_tick_minutes(minutes)

        # 1) 推进时间 + 落节点（一次 tick 只推进一次，动作类型「等待」）
        new_time = await self._timeline.advance(session_id, elapsed)
        node = await self._timeline.commit_turn(
            session_id, new_time, elapsed, "等待", scene or None
        )

        # 2) 上下文：热窗口 + 往事 + 世界观核心
        ctx_text = await self._memory.hot_text(session_id, branch_id)
        events_text = await self._memory.events_text(
            session_id, branch_id, keyword="", client=client
        )
        if events_text:
            ctx_text = (
                f"{ctx_text}\n\n【相关往事】\n{events_text}"
                if ctx_text
                else f"【相关往事】\n{events_text}"
            )
        core = await self._world.load_core(
            session.get("world_id"), session_id=session_id, branch_id=branch_id
        )

        states = await self._characters.list_states(session_id, branch_id, limit=POOL_MAX)
        lore_text = self._character_lore(states, scene_text)
        location_id = (scene or "default_scene").strip()
        protagonist = session.get("protagonist_id") or "player"
        npc_states = [s for s in states if s.char_id != protagonist]

        graph, positions, player_area = await _await_cancellable(
            self._prepare_space(
                session_id, branch_id, location_id, scene_text, npc_states, protagonist, client
            ),
            cancel_event,
        )
        names = {s.char_id: s.name for s in npc_states if s.name}
        player_name = await self._characters.name_of(session_id, protagonist) or "玩家"
        names.setdefault(protagonist, player_name)

        # 3) 按区域演算：听得见的进剧情流，听不见的进事件记忆
        groups = group_states_by_area(npc_states, positions, graph)
        tick_areas = pick_tick_areas(
            graph, groups, player_area, max_areas=max_areas or MAX_TICK_AREAS
        )
        collected: list = []
        offscreen_segments: list = []
        offscreen_events: list[dict] = []
        heard_areas: list[str] = []

        for area_index, area_id in enumerate(tick_areas):
            _raise_if_cancelled(cancel_event)
            area_name = graph.area_name(area_id)
            briefs = [self._characters.brief_from_state(s) for s in groups.get(area_id, [])]
            audible = is_audible(graph, player_area, area_id)
            tick_partial = None
            if on_event is not None:
                async def _emit_tick(items: list[dict], _aid: str = area_id,
                                     _aname: str = area_name,
                                     _round: int = area_index + 1) -> None:
                    await on_event({
                        "type": "draft", "kind": "tick", "area_id": _aid,
                        "area_name": _aname, "round": _round, "items": items,
                    })

                tick_partial = _emit_tick
            segments = await _await_cancellable(
                world_tick_task.run(
                    client,
                    area_id=area_id,
                    area_name=area_name,
                    scene=scene_text,
                    story_time=new_time,
                    elapsed_min=elapsed,
                    core=core,
                    ctx_text=ctx_text,
                    briefs=briefs,
                    audible=audible,
                    lore_text=lore_text,
                    on_partial=tick_partial,
                ),
                cancel_event,
            )
            if not segments:
                continue
            if audible:
                collected.extend(segments)
                heard_areas.append(area_id)
                continue
            offscreen_segments.extend(segments)
            event = EventMemory(
                event_id=f"evt_{uuid.uuid4().hex[:12]}",
                session_id=session_id,
                branch_id=branch_id,
                time_mark=new_time.total_minutes,
                participants=[
                    s.char_id for s in segments if isinstance(s, SpeechSegment)
                ],
                summary=offscreen_summary(area_name, segments),
                importance=offscreen_importance(segments),
                tags=["tick", area_id],
            )
            event_id = await self._memory.save_event(event)
            offscreen_events.append({
                "area_id": area_id,
                "area_name": area_name,
                "segments": len(segments),
                "event_id": event_id,
            })

        if not collected:
            collected = [closing_narrative(TICK_SILENCE_TEXT)]
        collected = _attach_avatar_refs(collected, states)

        # 4) 落库（seq 连续，story_min 统一为本段结束时刻）
        seq = await self._memory_repo.next_seq(session_id, branch_id)
        stored: list[StoredSegment] = []
        for seg in collected:
            stored.append(StoredSegment(
                seg_id=f"seg_{uuid.uuid4().hex[:12]}",
                session_id=session_id,
                branch_id=branch_id,
                node_id=node.node_id,
                seq=seq,
                story_min=new_time.total_minutes,
                segment=seg,
            ))
            seq += 1
        await self._memory.append_turn_segments(session_id, branch_id, stored)

        # 5) 说过话的人（含听不见的区域）刷新冷却与出场计数
        speaker_ids = [
            s.char_id
            for s in [*collected, *offscreen_segments]
            if isinstance(s, SpeechSegment)
        ]
        if speaker_ids:
            await self._characters.touch_speakers(
                session_id, branch_id, speaker_ids, new_time.total_minutes
            )

        # 6) 增量移动：从本段所有旁白里读「谁走到哪」（听不见的区域也会动）
        if self._space is not None and graph.areas:
            narrative_text = "".join(
                s.content
                for s in [*collected, *offscreen_segments]
                if isinstance(s, NarrativeSegment)
            )
            positions = await self._space.apply_and_save(
                session_id, branch_id, graph, positions, narrative_text, names,
                protagonist=protagonist,
            )

        # 6.5) 角色成长：听不见的区域里发生的戏也会影响 NPC 的关系与情绪
        growth = await self._update_growth(
            client, npc_states, [*collected, *offscreen_segments]
        )
        # 6.6) 实体扫描：听不见区域里出现的新人物也自动建档
        new_characters = await self._scan_entities(
            client, session_id, branch_id, [*collected, *offscreen_segments],
            states=states, story_min=new_time.total_minutes,
        )
        # 6.7) 世界观衍生：听不见区域里发生的事也可能带出新设定
        derived = await self._derive_world(
            client, session_id, branch_id,
            world_id=session.get("world_id") or "",
            node_id=node.node_id, story_min=new_time.total_minutes,
            segments=[*collected, *offscreen_segments], scene=scene_text,
        )

        # 7) 记忆老化与长跃迁（阈值 240 分钟，4 小时以上的跳过会触发摘要归档）
        aged = await self._memory.age_events(
            session_id, branch_id, new_time.total_minutes
        )
        reset = await self._memory.maybe_reset_on_long_jump(
            session_id, branch_id,
            duration_min=elapsed,
            story_min=new_time.total_minutes,
            client=client,
            participants=list(names.values()),
        )

        # 8) 节点快照
        if self._snapshots is not None:
            await self._snapshots.capture(
                session_id=session_id,
                branch_id=branch_id,
                node_id=node.node_id,
                story_time=new_time,
                memory_digest=events_text
                or f"{new_time.label()} · 时间流逝 {elapsed} 分钟",
                positions=positions,
                graph_version=graph.graph_version,
                derived_world_ids=[d["wid"] for d in derived],
                hot_tail=[s.model_dump(mode="json") for s in stored[-3:]],
            )

        await self._sessions.update(session_id, state="idle")

        return {
            "node_id": node.node_id,
            "story_time": new_time.model_dump(),
            "story_label": new_time.label(),
            "period": new_time.period(),
            "duration_min": elapsed,
            "duration_source": "time_passed",
            "duration_note": "时间流逝",
            "segments": [s.model_dump() for s in collected],
            "total_duration": total_duration(collected),
            "dropped": [],
            "seq_from": stored[0].seq if stored else 0,
            "seq_to": stored[-1].seq if stored else 0,
            "signal": "stop",
            "chain_count": 0,
            "hit_hard_limit": False,
            "tick": {
                "minutes": elapsed,
                "heard_areas": heard_areas,
                "offscreen": offscreen_events,
                "offscreen_count": len(offscreen_events),
                "heard_segments": len(collected),
            },
            "space": {
                "location_id": location_id,
                "player_area": positions.get(protagonist) or player_area,
                "areas": [a.model_dump() for a in graph.areas],
                "positions": positions,
            },
            "memory": {
                "aged_kept": len(aged.kept),
                "aged_downgraded": len(aged.downgraded),
                "aged_dropped": len(aged.dropped),
                "reset": reset,
            },
            "growth": growth,
            "new_characters": new_characters,
            "world_derived": derived,
            "llm": {
                "provider": getattr(client, "provider", "unknown"),
                "model": getattr(client, "model", "unknown"),
                "prompt_tokens_est": estimate_tokens(ctx_text),
            },
        }

    def _character_lore(self, states: list[CharacterState], query: str) -> str:
        """角色卡 lore 正文 / 对话示例 → prompt 块（老测试的假 characters 无此方法时返回空）。"""
        builder = getattr(self._characters, "lore_text", None)
        if builder is None:
            return ""
        try:
            return builder(states, query)
        except Exception:  # noqa: BLE001 - 设定注入失败不能拦生成
            return ""

    async def _update_growth(
        self,
        client,
        states: list[CharacterState],
        segments: list,
        *,
        user_input: str = "",
    ) -> list[dict]:
        """轮末角色成长：模型抽变化、规则写回；mock 或失败时静默跳过。"""
        if not states or getattr(client, "provider", "") == "mock":
            return []
        lines: list[str] = []
        if user_input:
            lines.append(f"玩家行动：{user_input}")
        for seg in segments:
            if isinstance(seg, NarrativeSegment):
                lines.append(seg.content)
            elif isinstance(seg, SpeechSegment):
                lines.append(f"{seg.name}：{seg.text}")
        transcript = "\n".join(lines)[:1200]
        if not transcript.strip():
            return []
        participants = [
            {
                "char_id": s.char_id,
                "name": s.name or s.char_id,
                "relation_score": s.relation_score,
                "mood": s.mood,
                "holdings": list(s.holdings),
            }
            for s in states
        ]
        try:
            updates = await character_update_task.run(
                client, transcript=transcript, participants=participants
            )
        except Exception:
            return []
        if not updates:
            return []
        return await self._characters.apply_updates(states, updates)

    async def _scan_entities(
        self,
        client,
        session_id: str,
        branch_id: str,
        segments: list,
        *,
        states: list[CharacterState],
        story_min: int,
        user_input: str = "",
    ) -> list[dict]:
        """轮末实体扫描：本轮新出现的有名人物自动建档（0.85 去重）；mock/失败静默跳过。"""
        if getattr(client, "provider", "") == "mock":
            return []
        lines: list[str] = []
        if user_input:
            lines.append(f"玩家行动：{user_input}")
        for seg in segments:
            if isinstance(seg, NarrativeSegment):
                lines.append(seg.content)
            elif isinstance(seg, SpeechSegment):
                lines.append(f"{seg.name}：{seg.text}")
        transcript = "\n".join(lines)[:1600]
        if not transcript.strip():
            return []
        known = [s.name for s in states if s.name]
        try:
            mentions = await entity_scan_task.run(
                client, transcript=transcript, known_names=known
            )
        except Exception:
            return []
        if not mentions:
            return []
        if states:
            known_profiles: list[dict] = []
            for state in states[:20]:
                profile = CharacterService.profile_dict(state)
                known_profiles.append({
                    "name": state.name or state.char_id,
                    "identity": profile.get("identity", ""),
                    "appearance": profile.get("appearance", ""),
                    "personality": profile.get("personality", ""),
                })
            try:
                existing_names = await entity_match_task.run(
                    client, mentions=mentions, known=known_profiles
                )
            except Exception:
                existing_names = []
            if existing_names:
                skip = set(existing_names)
                mentions = [m for m in mentions if m.name not in skip]
                if not mentions:
                    return []
        try:
            created = await self._characters.create_new_mentions(
                session_id, mentions, branch_id=branch_id,
                story_min=story_min, existing_states=states,
            )
        except Exception:
            return []
        return [
            {
                "char_id": s.char_id,
                "name": s.name,
                "identity": CharacterService.profile_dict(s).get("identity", "未知"),
                "tier": s.tier,
            }
            for s in created
        ]

    async def _derive_world(
        self,
        client,
        session_id: str,
        branch_id: str,
        segments: list,
        *,
        world_id: str,
        node_id: str,
        story_min: int,
        scene: str = "",
        user_input: str = "",
    ) -> list[dict]:
        """轮末世界观衍生：剧情里出现的新设定写入 world_derived（待人工确认）。"""
        repo = getattr(self, "_derived", None)
        if repo is None or getattr(client, "provider", "") == "mock":
            return []
        lines: list[str] = []
        if user_input:
            lines.append(f"玩家行动：{user_input}")
        for seg in segments:
            if isinstance(seg, NarrativeSegment):
                lines.append(seg.content)
            elif isinstance(seg, SpeechSegment):
                lines.append(f"{seg.name}：{seg.text}")
        transcript = "\n".join(lines)[:1200]
        if not transcript.strip():
            return []
        try:
            existing = await repo.list_derived(
                world_id, session_id=session_id, branch_id=branch_id, limit=80
            )
        except Exception:
            existing = []
        known = [
            f"{d.parent_topic}：{d.summary}" if d.parent_topic else d.summary
            for d in existing
        ]
        try:
            core = await self._world.load_core(
                world_id, session_id=session_id, branch_id=branch_id
            )
        except Exception:
            core = ""
        try:
            items = await world_derive_task.run(
                client, transcript=transcript, core=core, known=known, scene=scene
            )
        except Exception:
            return []
        created: list[dict] = []
        seen = list(known)
        for item in items:
            summary = (item.summary or "").strip()
            if not summary:
                continue
            if any(summary in s or similarity(summary, s) >= 0.85 for s in seen):
                continue
            d = item.model_copy(update={
                "wid": new_id("wdr"),
                "world_id": world_id,
                "session_id": session_id,
                "branch_id": branch_id,
                "source_node_id": node_id,
                "source": "auto-derived",
                "status": "pending_review",
                "created_at_min": story_min,
            })
            try:
                wid = await repo.save(d)
            except Exception:
                continue
            if not wid:
                continue
            d = d.model_copy(update={"wid": wid})
            created.append(d)
            seen.append(f"{d.parent_topic}：{summary}" if d.parent_topic else summary)
        return [
            {
                "wid": d.wid,
                "parent_topic": d.parent_topic,
                "summary": d.summary,
                "importance": d.importance,
                "confidence": d.confidence,
                "tags": d.tags,
                "status": d.status,
            }
            for d in created
        ]

    async def _resolve_scene(self, session: dict, scene: str | None) -> str:
        """玩家没传场景时，回落到这个世界的默认场景（world.json 的 default_scene）。"""
        text = (scene or "").strip()
        if text:
            return text
        raw = self._world.default_scene(session.get("world_id")) if self._world else ""
        return (raw or "").strip()

    async def suggest_replies(
        self,
        session_id: str,
        *,
        scene: str = "",
        profile=None,
        branch_id: str = "main",
    ) -> list[str]:
        """给玩家三条下一步可选行动建议（只读上下文，不改任何状态）。"""
        session = await self._sessions.get(session_id)
        if session is None:
            raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
        scene = await self._resolve_scene(session, scene)
        client = LLMFactory.get(profile)
        story_time = await self._timeline.current(session_id)
        hot = await self._memory.hot_text(session_id, branch_id, limit=8)
        core = await self._world.load_core(
            session.get("world_id"), session_id=session_id, branch_id=branch_id
        )
        try:
            return await suggest_task.run(
                client,
                core=core,
                scene=scene or "（未指定场景）",
                story_time=story_time,
                ctx_text=hot,
            )
        except Exception:
            return []

    async def _prepare_space(
        self,
        session_id: str,
        branch_id: str,
        location_id: str,
        scene: str,
        states: list[CharacterState],
        protagonist: str,
        client,
    ):
        """取区域图 + 位置。没有空间服务时降级成单区图（空间分恒 0）。"""
        if self._space is None:
            graph = default_graph(location_id)
            return graph, {}, graph.default_area

        graph = await self._space.ensure_graph(
            location_id,
            scene=scene,
            names=[s.name for s in states if s.name],
            client=client,
        )
        positions = await self._space.assign(
            session_id, branch_id, graph,
            [protagonist, *[s.char_id for s in states]],
        )
        player_area = positions.get(protagonist) or graph.default_area
        return graph, positions, player_area
