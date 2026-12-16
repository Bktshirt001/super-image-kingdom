"""检索抽象：FTS5 是默认实现，向量检索是可选升级。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class Hit:
    key: str
    score: float
    text: str = ""


class BaseRetriever(ABC):
    @abstractmethod
    async def search_events(self, session_id: str, query: str, limit: int = 20) -> list[Hit]: ...

    @abstractmethod
    async def similar_names(self, name: str, limit: int = 3) -> list[Hit]: ...