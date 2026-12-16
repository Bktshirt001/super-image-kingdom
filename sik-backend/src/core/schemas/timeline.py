"""时间轴契约：耗时、节点、快照。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from src.core.schemas.common import StoryTime


class DurationResult(BaseModel):
    duration_min: int = Field(ge=0)
    source: Literal["player_declared", "llm_estimated", "rule_default", "fallback"]
    corrected: bool = False
    note: str = ""


class TimelineNode(BaseModel):
    node_id: str
    session_id: str
    parent_id: str | None = None
    branch_id: str = "main"
    branch_root: str | None = None
    story_time: StoryTime = StoryTime()
    action_type: str = "交谈"
    duration_min: int = 0
    location: str | None = None
    user_input: str = ""
    segments_ref: str | None = None
    snapshot_ref: str | None = None
    status: Literal["active", "deprecated", "archived"] = "active"
    children: list[str] = []


class NodeSnapshot(BaseModel):
    node_id: str
    story_time: StoryTime = StoryTime()
    memory_digest: str = ""
    event_ids: list[str] = []
    character_states: list[dict] = []
    area_graph_version: str | None = None
    character_areas: dict[str, str] = {}
    derived_world_ids: list[str] = []
    hot_tail: list[dict] = []
    created_at: str = ""


class JumpResult(BaseModel):
    mode: Literal["view", "replay", "fork"]
    node_id: str
    branch_id: str
    story_time: StoryTime
    deprecated_count: int = 0