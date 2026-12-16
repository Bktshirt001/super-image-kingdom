"""存储引擎抽象：SQLite 是默认实现，PostgreSQL 为可选升级路径。"""

from __future__ import annotations

from abc import ABC, abstractmethod


class BaseStorage(ABC):
    @abstractmethod
    async def startup(self) -> None: ...

    @abstractmethod
    async def shutdown(self) -> None: ...

    @abstractmethod
    async def ping(self) -> bool: ...