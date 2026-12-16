"""发言控制契约：轮次状态与裁决信号。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class RoundState(BaseModel):
    chain_count: int = Field(default=0, ge=0)
    total_duration: int = Field(default=0, ge=0)
    speech_count: int = Field(default=0, ge=0)
    token_used: int = Field(default=0, ge=0)
    mode: Literal["player", "auto"] = "player"


class ControlDecision(BaseModel):
    signal: Literal["stop", "continue", "break"] = "stop"
    hit_hard_limit: bool = False
    reason: str = ""
    add_closing_narrative: bool = False