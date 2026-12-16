from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class SessionRepo(ABC):
    @abstractmethod
    async def create(self, session_id: str, title: str, world_id: str | None = None,
                     protagonist_id: str | None = None) -> dict[str, Any]: ...

    @abstractmethod
    async def get(self, session_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    async def list(self, limit: int = 100) -> list[dict[str, Any]]: ...

    @abstractmethod
    async def delete(self, session_id: str) -> bool: ...

    @abstractmethod
    async def update(self, session_id: str, **fields: Any) -> None: ...