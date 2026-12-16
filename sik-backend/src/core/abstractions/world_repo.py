from __future__ import annotations

from abc import ABC, abstractmethod

from src.core.schemas.world import WorldDerived


class WorldRepo(ABC):
    @abstractmethod
    async def save_derived(self, entry: WorldDerived) -> None: ...

    @abstractmethod
    async def get_derived(self, wid: str) -> WorldDerived | None: ...

    @abstractmethod
    async def find_derived(self, world_id: str, topic: str) -> WorldDerived | None: ...

    @abstractmethod
    async def list_derived(self, world_id: str, status: str | None = None) -> list[WorldDerived]: ...

    @abstractmethod
    async def set_status(self, wid: str, status: str) -> None: ...

    @abstractmethod
    async def search_derived(self, world_id: str, text: str, limit: int = 5) -> list[WorldDerived]: ...