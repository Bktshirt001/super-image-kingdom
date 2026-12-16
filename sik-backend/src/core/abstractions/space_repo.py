from __future__ import annotations

from abc import ABC, abstractmethod

from src.core.schemas.space import AreaGraph, CharacterArea


class SpaceRepo(ABC):
    @abstractmethod
    async def get_graph(self, location_id: str) -> AreaGraph | None: ...

    @abstractmethod
    async def save_graph(self, graph: AreaGraph) -> None: ...

    @abstractmethod
    async def get_areas(self, session_id: str, branch_id: str) -> dict[str, str]: ...

    @abstractmethod
    async def save_areas(self, session_id: str, branch_id: str,
                         areas: list[CharacterArea]) -> None: ...

    @abstractmethod
    async def update_area(self, session_id: str, branch_id: str,
                          char_id: str, area_id: str) -> None: ...

    @abstractmethod
    async def restore_areas(self, session_id: str, branch_id: str,
                            areas: dict[str, str]) -> None: ...