"""依赖注入容器：唯一装配点。

只在这里 import 具体实现；service 与 api 只看到「一堆已装配好的对象」。
换存储 / 换模型商时，改动收敛在本文件。
"""

from __future__ import annotations

from functools import lru_cache

from src.core.schemas.llm_common import LLMProfile
from src.core.settings import settings
from src.persistence.sqlite_character_repo import SqliteCharacterRepo
from src.persistence.sqlite_world_derived_repo import SqliteWorldDerivedRepo
from src.persistence.sqlite_embedding_repo import SqliteEmbeddingRepo
from src.persistence.sqlite_event_repo import SqliteEventRepo
from src.persistence.sqlite_memory_repo import SqliteMemoryRepo
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.persistence.sqlite_setting_repo import SqliteSettingRepo
from src.persistence.sqlite_sik_repo import SqliteSikRepo
from src.persistence.sqlite_snapshot_repo import SqliteSnapshotRepo
from src.persistence.sqlite_space_repo import SqliteSpaceRepo
from src.persistence.sqlite_timeline_repo import SqliteTimelineRepo
from src.services.character_service.service import CharacterService
from src.services.attention_service.service import AttentionService
from src.services.converter_service.service import ConverterService
from src.services.importer_service.service import ZipImporter
from src.services.memory_service.service import MemoryService
from src.services.narrative_service.service import NarrativeService
from src.services.save_service.service import SaveService
from src.services.sik_service.service import SikService
from src.services.snapshot_service.service import SnapshotService
from src.services.space_service.service import SpaceService
from src.services.timeline_service.service import TimelineService
from src.services.world_service.service import WorldService

LLM_SETTING_KEY = "llm.profile"


class Container:
    def __init__(self) -> None:
        self.settings = settings

        # ---- 仓储 ----
        self.session_repo = SqliteSessionRepo()
        self.memory_repo = SqliteMemoryRepo()
        self.timeline_repo = SqliteTimelineRepo()
        self.character_repo = SqliteCharacterRepo()
        self.setting_repo = SqliteSettingRepo()
        self.space_repo = SqliteSpaceRepo()
        self.event_repo = SqliteEventRepo()
        self.snapshot_repo = SqliteSnapshotRepo()
        self.sik_repo = SqliteSikRepo()
        self.world_derived_repo = SqliteWorldDerivedRepo()
        self.embedding_repo = SqliteEmbeddingRepo()

        # ---- 服务 ----
        self.timeline = TimelineService(self.session_repo, self.timeline_repo)
        self.memory = MemoryService(
            self.memory_repo, self.event_repo, embeddings=self.embedding_repo
        )
        self.world = WorldService(
            derived_repo=self.world_derived_repo,
            sik_repo=self.sik_repo,
            session_repo=self.session_repo,
        )
        self.characters = CharacterService(self.character_repo)
        self.attention = AttentionService(self.characters)
        self.space = SpaceService(self.space_repo)
        self.sik = SikService(self.sik_repo, self.settings.worlds_dir)
        self.converter = ConverterService(self.sik, self.sik_repo, world=self.world)
        self.importer = ZipImporter(self.world, self.sik)
        self.save = SaveService(self.world, self.sik, worlds_dir=self.settings.worlds_dir)
        self.snapshots = SnapshotService(
            self.snapshot_repo,
            session_repo=self.session_repo,
            timeline_repo=self.timeline_repo,
            memory_repo=self.memory_repo,
            character_repo=self.character_repo,
            space_repo=self.space_repo,
            event_repo=self.event_repo,
            derived_repo=self.world_derived_repo,
        )
        self.narrative = NarrativeService(
            sessions=self.session_repo,
            timeline=self.timeline,
            memory=self.memory,
            memory_repo=self.memory_repo,
            characters=self.characters,
            world=self.world,
            attention=self.attention,
            space=self.space,
            snapshots=self.snapshots,
            derived_repo=self.world_derived_repo,
        )

    # ---- 模型配置：存在 app_setting，每次读取都很便宜 ----
    async def llm_profile(self) -> LLMProfile | None:
        raw = await self.setting_repo.get(LLM_SETTING_KEY)
        if not raw:
            return None
        try:
            return LLMProfile.model_validate(raw)
        except Exception:  # noqa: BLE001 - 配置损坏不应阻断游戏
            return None

    async def save_llm_profile(self, profile: LLMProfile) -> None:
        await self.setting_repo.set(LLM_SETTING_KEY, profile.model_dump())


@lru_cache
def get_container() -> Container:
    return Container()