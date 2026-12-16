"""任务队列抽象：内存实现与 Arq 实现共享同一签名。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable

TaskFn = Callable[[dict[str, Any]], Awaitable[None]]


class BaseTaskQueue(ABC):
    @abstractmethod
    async def enqueue(self, task_name: str, payload: dict[str, Any]) -> str:
        """投递任务，返回 job_id。"""

    @abstractmethod
    def register(self, task_name: str, fn: TaskFn) -> None:
        """注册任务处理器（内存队列必需；Arq 走 worker 模块）。"""

    @abstractmethod
    async def start(self) -> None:
        ...

    @abstractmethod
    async def stop(self) -> None:
        ...

    @abstractmethod
    def size(self) -> int:
        ...