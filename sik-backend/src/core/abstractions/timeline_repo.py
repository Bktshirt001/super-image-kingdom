from __future__ import annotations

from abc import ABC, abstractmethod

from src.core.schemas.timeline import TimelineNode


class TimelineRepo(ABC):
    @abstractmethod
    async def get_current_minutes(self, session_id: str) -> int: ...

    @abstractmethod
    async def set_current_minutes(self, session_id: str, minutes: int) -> None: ...

    @abstractmethod
    async def insert_node(self, node: TimelineNode) -> None: ...

    @abstractmethod
    async def get_node(self, node_id: str) -> TimelineNode | None: ...

    @abstractmethod
    async def get_head(self, session_id: str, branch_id: str) -> TimelineNode | None: ...

    @abstractmethod
    async def list_nodes(self, session_id: str, branch_id: str | None = None) -> list[TimelineNode]: ...

    @abstractmethod
    async def list_children(self, node_id: str) -> list[str]: ...

    @abstractmethod
    async def mark_descendants_deprecated(self, node_id: str) -> int: ...

    @abstractmethod
    async def restore_descendants(self, node_id: str) -> int: ...

    @abstractmethod
    async def list_branches(self, session_id: str) -> list[str]: ...