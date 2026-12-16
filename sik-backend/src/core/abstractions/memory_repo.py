from __future__ import annotations

from abc import ABC, abstractmethod

from src.core.schemas.memory import EventMemory
from src.core.schemas.segment import StoredSegment


class MemoryRepo(ABC):
    # ---- 热窗口 ----
    @abstractmethod
    async def next_seq(self, session_id: str, branch_id: str) -> int: ...

    @abstractmethod
    async def append_hot(self, segments: list[StoredSegment]) -> int: ...

    @abstractmethod
    async def get_hot_segments(self, session_id: str, branch_id: str,
                               since_min: int = 0, limit: int = 500) -> list[StoredSegment]: ...

    @abstractmethod
    async def recent_segments(self, session_id: str, branch_id: str, limit: int) -> list[StoredSegment]: ...

    @abstractmethod
    async def clear_hot(self, session_id: str, branch_id: str) -> int: ...

    # ---- 事件记忆 ----
    @abstractmethod
    async def save_events(self, events: list[EventMemory]) -> int: ...

    @abstractmethod
    async def search_events(self, session_id: str, branch_id: str, query: str,
                            limit: int = 30) -> list[EventMemory]: ...

    @abstractmethod
    async def get_events(self, event_ids: list[str]) -> list[EventMemory]: ...

    @abstractmethod
    async def touch_event(self, event_id: str, now_min: int) -> None: ...

    @abstractmethod
    async def list_events(self, session_id: str, branch_id: str,
                          status: str | None = None, limit: int = 200) -> list[EventMemory]: ...

    @abstractmethod
    async def save_event_state(self, event: EventMemory) -> None: ...