"""`SikCard` 标准 JSON：`.sik` 容器的唯一内容契约。

转换器与打包器都以此为边界：转换器只产出标准 JSON，打包器只认标准 JSON。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class SikMeta(BaseModel):
    card_id: str
    name: str
    aliases: list[str] = []
    tags: list[str] = []
    created: str = ""
    source: str = "manual"           # manual | translated
    source_ref: dict | None = None
    fingerprint: str = ""
    needs_review: bool = False


class SikProfile(BaseModel):
    identity: str = "未知"
    appearance: str = "未知"
    personality: str = "未知"
    speech_style: str = "未知"
    relation_to_user: str = "未知"
    first_scene: str = "未知"
    key_details: list[str] = []
    talkativeness: int = 0


class SikOpening(BaseModel):
    first_mes: str = ""
    mes_example: str = ""


class SikLore(BaseModel):
    title: str = ""
    keys: list[str] = []
    content: str = ""
    enabled: bool = True
    priority: int = 10


class SikAssets(BaseModel):
    avatar: str | None = None
    extra: list[str] = []


class SikCard(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_name: str = Field(default="sik-character", alias="schema")
    schema_version: str = "1.0"
    meta: SikMeta
    profile: SikProfile = SikProfile()
    opening: SikOpening = SikOpening()
    lore: list[SikLore] = []
    assets: SikAssets = SikAssets()