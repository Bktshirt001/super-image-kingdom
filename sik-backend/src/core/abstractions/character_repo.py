from __future__ import annotations

from abc import ABC, abstractmethod

from src.core.schemas.character import CharacterState


class CharacterRepo(ABC):
    @abstractmethod
    async def upsert(self, state: CharacterState) -> None: ...

    @abstractmethod
    async def get(self, session_id: str, branch_id: str, char_id: str) -> CharacterState | None: ...

    @abstractmethod
    async def get_many(self, session_id: str, branch_id: str,
                       char_ids: list[str]) -> list[CharacterState]: ...

    @abstractmethod
    async def find_by_name(self, session_id: str, branch_id: str,
                           name: str) -> CharacterState | None: ...

    @abstractmethod
    async def list_active(self, session_id: str, branch_id: str,
                          tier: str | None = None, limit: int = 200) -> list[CharacterState]: ...

    @abstractmethod
    async def touch_speech(self, session_id: str, branch_id: str,
                           char_id: str, now_min: int) -> None: ...

    @abstractmethod
    async def delete(self, session_id: str, branch_id: str, char_id: str) -> bool: ...

    @abstractmethod
    async def list_all(self, session_id: str, branch_id: str) -> list[CharacterState]: ...