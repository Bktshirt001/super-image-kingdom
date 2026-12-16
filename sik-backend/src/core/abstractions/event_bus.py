"""事件总线抽象：领域层只发事件，不关心是 WebSocket 还是别的东西。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class EventPublisher(ABC):
    @abstractmethod
    async def publish(self, session_id: str, event: dict[str, Any]) -> None: ...


class NullPublisher(EventPublisher):
    """无订阅者时的空实现，保证领域代码不写 if None。"""

    async def publish(self, session_id: str, event: dict[str, Any]) -> None:
        return None