from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class SikRepo(ABC):
    @abstractmethod
    async def save_card(self, card_id: str, name: str, sha256: str,
                        file_path: str, source: str = "native",
                        origin_ref: dict | None = None, tags: list[str] | None = None,
                        world_id: str = "demo") -> None: ...

    @abstractmethod
    async def get_card_meta(self, card_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    async def list_cards(self, query: str = "", limit: int = 200,
                         world_id: str | None = None) -> list[dict[str, Any]]: ...

    @abstractmethod
    async def delete_card(self, card_id: str) -> bool: ...

    @abstractmethod
    async def find_by_fingerprint(self, sha256: str) -> dict[str, Any] | None: ...

    @abstractmethod
    async def create_task(self, task_id: str, filename: str) -> None: ...

    @abstractmethod
    async def update_task(self, task_id: str, status: str,
                          error_code: str | None = None,
                          preview: dict | None = None) -> None: ...

    @abstractmethod
    async def get_task(self, task_id: str) -> dict[str, Any] | None: ...