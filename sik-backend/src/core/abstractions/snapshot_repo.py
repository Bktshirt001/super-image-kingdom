from __future__ import annotations

from abc import ABC, abstractmethod

from src.core.schemas.segment import StoredSegment
from src.core.schemas.timeline import NodeSnapshot


class SnapshotRepo(ABC):
    @abstractmethod
    async def save(self, snapshot: NodeSnapshot) -> None: ...

    @abstractmethod
    async def get(self, node_id: str) -> NodeSnapshot | None: ...

    @abstractmethod
    async def clone(self, src_node_id: str, dst_node_id: str) -> NodeSnapshot | None: ...

    @abstractmethod
    async def archive_segments(self, segments: list[StoredSegment]) -> int: ...

    @abstractmethod
    async def list_archive(self, session_id: str, branch_id: str,
                           since_min: int = 0, limit: int = 500) -> list[StoredSegment]: ...