"""记忆契约：事件记忆 + 本轮上下文包。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class EventMemory(BaseModel):
    event_id: str
    session_id: str
    branch_id: str = "main"
    time_mark: int = 0
    participants: list[str] = []
    summary: str = ""
    importance: int = Field(default=3, ge=0, le=10)
    tags: list[str] = []
    memory_level: Literal["L1", "L2", "L3"] = "L2"
    last_triggered_min: int = 0
    trigger_count: int = 0
    status: Literal["active", "archived", "cold"] = "active"


class ContextPack(BaseModel):
    hot_segments: list[dict] = []
    events: list[EventMemory] = []
    l1_digest: str = ""
    budget: dict = {}
    story_time: dict = {}

    def rendered(self) -> str:
        """给 Prompt 用的紧凑文本，避免把结构体直接塞进上下文。"""
        parts: list[str] = []
        if self.l1_digest:
            parts.append(f"【长期记忆】{self.l1_digest}")
        if self.events:
            lines = [f"- {e.summary}" for e in self.events]
            parts.append("【相关往事】\n" + "\n".join(lines))
        return "\n\n".join(parts)


class AgingResult(BaseModel):
    kept: list[str] = []
    dropped: list[str] = []
    downgraded: list[str] = []