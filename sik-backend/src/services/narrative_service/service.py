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

仍未接入：定稿后实体扫描（自动建档）、世界观衍生。
"""

from __future__ import annotations

import asyncio
import uuid

from src.core.exceptions import E_NARR_EMPTY, E_SESSION_NOT_FOUND, NotFoundError
from src.core.schemas.character import CharacterState
from src.core.schemas.control import RoundState
from src.core.schemas.segment import NarrativeSegment, SpeechSegment, StoredSegment
from src.llm.factory import LLMFactory
from src.llm.tasks import narrative_task, speech_task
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
from src.services.snapshot_service.service import SnapshotService
from src.services.space_service.service import (
    SpaceService,
    default_graph,
    detect_player_move,
)
from src.services.timeline_service.service import TimelineService
from src.services.world_service.service import WorldService
from src.persistence.sqlite_memory_repo import SqliteMemoryRepo
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.utils.token_counter import estimate_tokens

# 演示阶段的硬保护：自动链最多再生成几轮（与控制服务 MAX_AUTO_CHAIN 对齐，防死循环）
MAX_ROUNDS = 4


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

    async def produce_turn(
        self,
        session_id: str,
        user_input: str,
        *,
        scene: str = "",
        profile=None,
        branch_id: str = "main",
        mode: str = "player",
    ) -> dict:
        session = await self._sessions.get(session_id)
        if session is None:
            raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")

        story_time = await self._timeline.current(session_id)
        client = LLMFactory.get(profile)

        # 1) 耗时标注 → 推进时间 → 落节点（整轮唯一一次推进）
        #    玩家没明说时间时，让模型从这句话里读跨度（llm_estimated），失败回落规则默认
        duration = await self._timeline.estimate_duration(
            user_input, "交谈", story_time=story_time, client=client, scene=scene
        )
        new_time = await self._timeline.advance(session_id, duration.duration_min)
        node = await self._timeline.commit_turn(
            session_id, new_time, duration.duration_min, "交谈", scene or None
        )

        # 2) 上下文三件套
        ctx_text = await self._memory.hot_text(session_id, branch_id)
        events_text = await self._memory.events_text(
            session_id, branch_id, keyword=user_input
        )
        if events_text:
            ctx_text = f"{ctx_text}\n\n【相关往事】\n{events_text}" if ctx_text else \
                f"【相关往事】\n{events_text}"
        core = await self._world.load_core(session.get("world_id"))
        world_hits = await self._world.search(session.get("world_id"), user_input, limit=3)
        if world_hits:
            lines = "\n".join(f"- {h['title']}：{h['summary']}" for h in world_hits)
            ctx_text = (f"{ctx_text}\n\n【世界观相关】\n{lines}" if ctx_text
                        else f"【世界观相关】\n{lines}")
        states = await self._characters.list_states(session_id, branch_id, limit=POOL_MAX)
        recent_speeches = await self._memory.recent_speech_texts(session_id, branch_id, n=3)

        # 2.5) 听觉空间：区域图（按场景复用）+ 角色位置（按存档）
        location_id = (scene or "default_scene").strip()
        protagonist = session.get("protagonist_id") or "player"
        # 主角有卡但不是 NPC：不进调度池，也不会被台词任务选中
        npc_states = [s for s in states if s.char_id != protagonist]
        graph, positions, player_area = await self._prepare_space(
            session_id, branch_id, location_id, scene, npc_states, protagonist, client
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

        while True:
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

            narratives, speeches = await asyncio.gather(
                narrative_task.run(client, ctx_text=ctx_text, core=core,
                                   scene=scene, story_time=new_time, user_input=user_input,
                                   passive=passive_briefs),
                speech_task.run(client, candidates=speaker_briefs, ctx_text=ctx_text,
                                core=core, scene=scene, user_input=user_input),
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
                loop=detect_loop(speech_texts(segments), recent_speeches),
            )
            if decision.signal != "continue":
                break
            if round_state.chain_count + 1 >= MAX_ROUNDS:
                decision = decision.model_copy(update={"signal": "stop",
                                                       "reason": "max_rounds"})
                break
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
            "llm": {
                "provider": getattr(client, "provider", "unknown"),
                "model": getattr(client, "model", "unknown"),
                "prompt_tokens_est": estimate_tokens(ctx_text),
            },
        }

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
