"""LLM 客户端抽象：上层只认这两个方法，不接触任何厂商 SDK。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from src.core.schemas.llm_common import ChatMessage, ChatResult


class BaseLLMClient(ABC):
    provider: str = "base"

    @abstractmethod
    async def chat_completion(
        self,
        messages: list[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
        response_format: str = "text",
        timeout_s: float = 60.0,
    ) -> ChatResult:
        """统一非流式调用。response_format: text | json_object。"""

    @abstractmethod
    def stream_completion(
        self,
        messages: list[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
        response_format: str = "text",
    ) -> AsyncIterator[str]:
        """统一流式迭代器：逐块吐文本增量。response_format: text | json_object。"""