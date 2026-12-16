from __future__ import annotations

from abc import ABC, abstractmethod


class SettingRepo(ABC):
    @abstractmethod
    async def get(self, key: str) -> str | None: ...

    @abstractmethod
    async def set(self, key: str, value: str) -> None: ...

    @abstractmethod
    async def all(self) -> dict[str, str]: ...