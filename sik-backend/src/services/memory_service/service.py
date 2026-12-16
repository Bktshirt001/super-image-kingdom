"""记忆服务：热窗口读写 + 上下文压缩 + 事件老化 + 长跃迁硬重置。

设计要点（backend-doc/02）：
- 热窗口存原文，事件库存摘要；两者一起进 Prompt，预算不够时先砍事件。
- 老化是「降级而不是删除」：降级的记忆仍可被召回，只是先看摘要。
- 长跃迁硬重置必须「摘要成功才清空」——摘要失败宁可不重置，也不能把历史弄丢。
"""

from __future__ import annotations

from src.core.schemas.memory import AgingResult, EventMemory
from src.core.schemas.segment import StoredSegment
from src.persistence.sqlite_event_repo import SqliteEventRepo
from src.persistence.sqlite_memory_repo import SqliteMemoryRepo
from src.services.memory_service.aging import (
    LONG_JUMP_MIN,
    age_action,
    should_hard_reset,
)
from src.utils.token_counter import estimate_tokens, fit_within

# 单轮上下文预算（与 settings.turn_token_budget 对齐，演示阶段固定 1200）
HOT_TOKEN_BUDGET = 700
EVENT_TOKEN_BUDGET = 300
EVENT_INJECT_MAX = 6
# 每次对话最多「听说」几条不在场事件（不重复回灌）
RUMOR_MAX = 2


class MemoryService:
    def __init__(self, repo: SqliteMemoryRepo,
                 events: SqliteEventRepo | None = None) -> None:
        self._repo = repo
        self._events = events

    # ---------------------------------------------------------------- 热窗口
    async def append_turn_segments(self, session_id: str, branch_id: str,
                                   segments: list[StoredSegment]) -> int:
        return await self._repo.append_hot(segments)

    async def recent(self, session_id: str, branch_id: str = "main",
                     limit: int = 12) -> list[StoredSegment]:
        return await self._repo.recent_segments(session_id, branch_id, limit)

    async def hot_text(self, session_id: str, branch_id: str = "main",
                       limit: int = 12) -> str:
        """把近期片段压成「角色名：内容」的紧凑文本，超出预算则保留最近的部分。"""
        segments = await self.recent(session_id, branch_id, limit)
        lines: list[str] = []
        for seg in segments:
            s = seg.segment
            if s.type == "speech":
                lines.append(f"{s.name}：{s.text}")
            else:
                lines.append(f"（旁白）{s.content}")

        # 从最近往前装，保证最新内容一定在
        picked: list[str] = []
        used = 0
        for line in reversed(lines):
            cost = estimate_tokens(line) + 1
            if used + cost > HOT_TOKEN_BUDGET:
                break
            picked.append(line)
            used += cost
        return fit_within("\n".join(reversed(picked)), HOT_TOKEN_BUDGET)

    async def count(self, session_id: str, branch_id: str = "main") -> int:
        return await self._repo.count(session_id, branch_id)

    async def recent_speech_texts(self, session_id: str, branch_id: str = "main",
                                  n: int = 3) -> list[str]:
        """最近 n 条台词原文，供发言控制的循环检测比对。"""
        segments = await self.recent(session_id, branch_id, limit=20)
        texts = [s.segment.text for s in segments if s.segment.type == "speech"]
        return texts[-n:]

    # ---------------------------------------------------------------- 事件记忆
    async def save_event(self, event: EventMemory) -> str:
        if self._events is None:
            return ""
        return await self._events.upsert(event)

    async def events_text(self, session_id: str, branch_id: str = "main",
                          keyword: str = "", limit: int = EVENT_INJECT_MAX) -> str:
        """召回相关往事（关键词命中优先，不够再用最近的补），压成「- 摘要」列表。"""
        if self._events is None:
            return ""
        picked: list[EventMemory] = []
        seen: set[str] = set()
        if keyword:
            for e in await self._events.search(session_id, keyword, branch_id, limit=limit):
                picked.append(e)
                seen.add(e.event_id)
        if len(picked) < limit:
            for e in await self._events.recent(session_id, branch_id, limit=limit * 2):
                if e.event_id in seen:
                    continue
                picked.append(e)
                if len(picked) >= limit:
                    break
        if not picked:
            return ""
        lines = [f"- {e.summary}" for e in picked[:limit]]
        return fit_within("\n".join(lines), EVENT_TOKEN_BUDGET)

    async def take_rumors(self, session_id: str, branch_id: str = "main",
                          *, now_min: int = 0, limit: int = RUMOR_MAX) -> list[EventMemory]:
        """不在场事件「传闻回灌」：取还没听说过的那几条（tags 含 tick，trigger_count=0），
        并立刻标记为已听过（trigger_count+1），所以只会回灌一次，不会每轮复读。"""
        if self._events is None:
            return []
        lister = getattr(self._events, "list_rumors", None)
        if lister is None:
            return []
        try:
            events = await lister(session_id, branch_id, limit=limit)
        except Exception:
            return []
        events = list(events)[:limit]
        if not events:
            return []
        touch = getattr(self._events, "touch", None)
        if touch is not None:
            try:
                await touch([e.event_id for e in events], now_min)
            except Exception:
                pass
        return events

    async def age_events(self, session_id: str, branch_id: str = "main",
                         now_min: int = 0, limit: int = 200) -> AgingResult:
        """按年龄给事件降级：archive/cold 只是移出上下文，不删数据。"""
        if self._events is None:
            return AgingResult()
        events = await self._events.recent(session_id, branch_id, limit=limit)
        result = AgingResult()
        to_cold: list[str] = []
        to_archive: list[str] = []
        for e in events:
            age = max(0, now_min - e.time_mark)
            triggered = bool(e.last_triggered_min)
            action = age_action(age, triggered)
            if action == "cold":
                to_cold.append(e.event_id)
            elif action in ("drop_l3", "summary_only_l2"):
                to_archive.append(e.event_id)
            else:
                result.kept.append(e.event_id)
        if to_archive:
            await self._events.set_status(to_archive, "archived")
            result.downgraded.extend(to_archive)
        if to_cold:
            await self._events.set_status(to_cold, "cold")
            result.dropped.extend(to_cold)
        return result

    # ---------------------------------------------------------------- 长跃迁
    async def transcript_for_summary(self, session_id: str, branch_id: str = "main",
                                     limit: int = 40) -> str:
        """把热窗口原文拼成可读记录，供摘要任务使用。"""
        segments = await self._repo.recent_segments(session_id, branch_id, limit)
        lines: list[str] = []
        for seg in segments:
            s = seg.segment
            if s.type == "speech":
                lines.append(f"{s.name}：{s.text}")
            else:
                lines.append(s.content)
        return "\n".join(lines)

    async def maybe_reset_on_long_jump(
        self,
        session_id: str,
        branch_id: str = "main",
        *,
        duration_min: int,
        story_min: int,
        client=None,
        participants: list[str] | None = None,
        threshold: int = LONG_JUMP_MIN,
        force: bool = False,
    ) -> dict:
        """长跃迁：摘要 → 落事件 → 热窗口整批归档 → 清空。

        返回 {"reset": bool, "reason": str, "event_id": str|""}。
        任何一步失败都不清空热窗口（宁可上下文变长，也不能丢历史）。
        """
        if not force and not should_hard_reset(duration_min, threshold):
            return {"reset": False, "reason": "short_gap", "event_id": ""}
        if await self._repo.count(session_id, branch_id) == 0:
            return {"reset": False, "reason": "empty_hot", "event_id": ""}

        provider = getattr(client, "provider", "") if client is not None else ""
        if client is None or provider == "mock":
            # 演示模型不会摘要：按「摘要失败宁可不重置」处理，热窗口保留
            return {"reset": False, "reason": "summarize_unavailable", "event_id": ""}

        transcript = await self.transcript_for_summary(session_id, branch_id)
        from src.llm.tasks import event_summarize_task

        try:
            event = await event_summarize_task.run(
                client,
                session_id=session_id,
                branch_id=branch_id,
                story_min=story_min,
                transcript=transcript,
                participants=participants,
            )
        except Exception:  # noqa: BLE001 - 摘要失败不得影响本轮落库结果
            return {"reset": False, "reason": "summarize_failed", "event_id": ""}
        if event is None:
            return {"reset": False, "reason": "summarize_failed", "event_id": ""}

        event_id = await self.save_event(event)
        await self._repo.archive_hot(session_id, branch_id)
        await self._repo.clear_hot(session_id, branch_id)
        return {"reset": True, "reason": "long_jump", "event_id": event_id}
