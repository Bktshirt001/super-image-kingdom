"""角色契约：运行时状态（存档）与注入用精简快照（brief）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Tier = Literal["main", "supporting", "extra"]


class CharacterState(BaseModel):
    char_id: str
    session_id: str
    branch_id: str = "main"
    card_id: str | None = None
    name: str = ""
    tier: Tier = "extra"
    memory_level: Literal["L1", "L2", "L3"] = "L3"
    area_id: str | None = None
    relation_score: int = Field(default=0, ge=-2, le=2)
    mood: str = "未知"
    holdings: list[str] = []
    appear_count: int = 0
    first_appear_min: int = 0
    last_triggered_min: int = 0
    last_speech_min: int | None = None
    weight: int = Field(default=3, ge=0, le=10)
    status: Literal["active", "archived", "cold"] = "active"
    notes: str = ""


class CharacterBrief(BaseModel):
    """注入用：只给必要字段，绝不注入完整人设。"""

    char_id: str
    name: str
    tier: str = "supporting"
    identity: str = "未知"
    appearance: str = "未知"
    personality: str = "未知"
    speech_style: str = "未知"
    relation: str = "未知"
    relation_score: int = 0
    mood: str = "未知"
    holdings: list[str] = []
    area_id: str | None = None
    pose_hint: str = ""

    def to_card(self) -> str:
        appearance = f"；外貌{self.appearance}" if self.appearance and self.appearance != "未知" else ""
        mood = f"；此刻情绪{self.mood}" if self.mood and self.mood != "未知" else ""
        holdings = f"；身上带着{'、'.join(self.holdings[:6])}" if self.holdings else ""
        return (
            f"{self.name}（{self.identity}）：性格{self.personality}{appearance}；"
            f"说话风格{self.speech_style}；与主角关系{self.relation}{mood}{holdings}"
        )


class Mention(BaseModel):
    """旁白/对话中抽出的实体提及，用于建档与去重。"""

    name: str
    char_id: str | None = None
    identity: str = ""
    appearance: str = ""
    personality: str = ""
    speech_style: str = ""
    details: list[str] = []
    tier_hint: Tier = "supporting"
    sample: str = ""


class CharacterUpdate(BaseModel):
    """轮末从剧情里抽取的角色成长：关系分变化 / 情绪 / 持有物。"""

    char_id: str
    relation_delta: int = Field(default=0, ge=-1, le=1)
    mood: str = ""
    holdings_add: list[str] = []
    holdings_remove: list[str] = []