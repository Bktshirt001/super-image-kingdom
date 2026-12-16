"""片段契约：B（旁白）与 A（对话）产出的唯一形态。

前端的渲染规则只看 type 字段，不做任何语义猜测。
"""

from __future__ import annotations

from typing import Literal, Union

from pydantic import BaseModel, Field


class NarrativeSegment(BaseModel):
    type: Literal["narrative"] = "narrative"
    content: str = Field(min_length=1, max_length=600)
    duration: int = Field(default=1, ge=0, le=1440)
    time_weight: float = Field(default=5.0, ge=0, le=10)


class SpeechSegment(BaseModel):
    type: Literal["speech"] = "speech"
    char_id: str
    name: str
    avatar_ref: str | None = None
    action: str | None = Field(default=None, max_length=200)
    text: str = Field(min_length=1, max_length=400)
    duration: int = Field(default=1, ge=0, le=120)
    time_weight: float = Field(default=5.0, ge=0, le=10)


Segment = Union[NarrativeSegment, SpeechSegment]


class StoredSegment(BaseModel):
    """落库形态：带寻址信息，供 seq 对齐与断线补齐。"""

    seg_id: str
    session_id: str
    branch_id: str = "main"
    node_id: str | None = None
    seq: int = 0
    story_min: int = 0
    segment: Segment


class TurnResult(BaseModel):
    segments: list[Segment] = []
    signal: Literal["stop", "continue", "break"] = "stop"
    total_duration: int = 0
    chain_count: int = 0
    hit_hard_limit: bool = False
    dropped: list[str] = []

    def speech_segments(self) -> list[SpeechSegment]:
        return [s for s in self.segments if isinstance(s, SpeechSegment)]


def segment_from_payload(payload: dict) -> Segment:
    """按 type 字段还原片段，未知类型抛错（前端同样规则）。"""
    t = payload.get("type")
    if t == "narrative":
        return NarrativeSegment.model_validate(payload)
    if t == "speech":
        return SpeechSegment.model_validate(payload)
    raise ValueError(f"unknown segment type: {t}")