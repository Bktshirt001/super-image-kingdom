"""世界观契约：MD 静态条目、衍生条目、缺口报告。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class WorldEntry(BaseModel):
    entry_id: str
    file: str = ""
    title: str = ""
    tags: list[str] = []
    location: str | None = None
    faction: str | None = None
    importance: int = Field(default=3, ge=0, le=5)
    summary: str = ""
    body: str = ""
    relevance: float = 0.0


class WorldDerived(BaseModel):
    wid: str
    world_id: str = ""
    # 归属于哪个存档/分支；分叉时只搬目标时刻之前的条目
    session_id: str = ""
    branch_id: str = "main"
    source_node_id: str = ""
    parent_topic: str = ""
    summary: str = ""
    confidence: float = Field(default=0.0, ge=0, le=1)
    source: Literal["auto-derived", "manual"] = "auto-derived"
    importance: int = Field(default=3, ge=0, le=5)
    tags: list[str] = []
    conflict_check: Literal["none", "conflict"] = "none"
    status: Literal["active", "pending_review", "rejected", "promoted"] = "pending_review"
    created_at_min: int = 0


class GapReport(BaseModel):
    missing: list[str] = []
    severity: Literal["none", "soft", "hard"] = "none"