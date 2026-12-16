"""注意力调度契约：候选池、打分明细。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class NpcState(BaseModel):
    char_id: str
    name: str = ""
    area_id: str | None = None
    talkativeness: int = Field(default=0, ge=-3, le=2)
    relation_score: int = Field(default=0, ge=-2, le=2)
    last_speech_min: int | None = None
    appear_count: int = 0
    passive_only: bool = False
    interest_tags: list[str] = []
    roles: list[str] = []


class ScoreBreakdown(BaseModel):
    char_id: str
    name: str = ""
    topic: float = 0
    personality: float = 0
    relation: float = 0
    spatial: float = 0
    cooldown: float = 0
    total: float = 0


class CandidateSet(BaseModel):
    speakers: list[NpcState] = []
    passive: list[NpcState] = []
    scores: list[ScoreBreakdown] = []
    center_area: str | None = None