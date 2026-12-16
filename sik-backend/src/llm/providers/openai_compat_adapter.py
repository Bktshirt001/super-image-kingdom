"""OpenAI 兼容适配器。

一套代码覆盖三类提供商：
  - OpenAI / DeepSeek / 任何自建网关：标准 /v1/chat/completions
  - Ollama：http://127.0.0.1:11434/v1
  - Gemini：https://generativelanguage.googleapis.com/v1beta/openai
差异只在 base_url 与 model 名，因此不需要为每家写一个适配器。
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator

import httpx

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.llm_common import ChatMessage, ChatResult, Usage
from src.utils.retry_helper import with_retry


class OpenAICompatAdapter(BaseLLMClient):
    provider = "openai_compat"

    def __init__(self, base_url: str, api_key: str, model: str,
                 supports_json_mode: bool = True, timeout_s: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.supports_json_mode = supports_json_mode
        self.timeout_s = timeout_s

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def chat_completion(
        self,
        messages: list[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
        response_format: str = "text",
        timeout_s: float = 60.0,
    ) -> ChatResult:
        payload: dict = {
            "model": self.model,
            "messages": [m.model_dump() for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        # 不支持 JSON 模式的提供商：静默丢弃该参数，不抛错（E_LLM_PARAM 的策略）
        if response_format == "json_object" and self.supports_json_mode:
            payload["response_format"] = {"type": "json_object"}

        started = time.monotonic()
        async with httpx.AsyncClient(timeout=timeout_s or self.timeout_s) as client:
            async def _call() -> httpx.Response:
                resp = await client.post(
                    f"{self.base_url}/chat/completions", headers=self._headers(), json=payload
                )
                resp.raise_for_status()
                return resp

            resp = await with_retry(_call, retries=2, base_delay=1.5)

        data = resp.json()
        choice = (data.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content") or ""
        usage = data.get("usage") or {}
        return ChatResult(
            content=content,
            usage=Usage(prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
                        completion_tokens=int(usage.get("completion_tokens", 0) or 0)),
            provider=self.provider,
            model=self.model,
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    async def stream_completion(
        self,
        messages: list[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
        response_format: str = "text",
    ) -> AsyncIterator[str]:
        payload: dict = {
            "model": self.model,
            "messages": [m.model_dump() for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        # 不支持 JSON 模式的提供商：静默丢弃该参数
        if response_format == "json_object" and self.supports_json_mode:
            payload["response_format"] = {"type": "json_object"}
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            async with client.stream(
                "POST", f"{self.base_url}/chat/completions",
                headers=self._headers(), json=payload,
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk in ("", "[DONE]"):
                        continue
                    try:
                        delta = json.loads(chunk)["choices"][0].get("delta", {})
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue
                    if delta.get("content"):
                        yield delta["content"]