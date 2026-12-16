"""LLM 统一契约：任何厂商适配器都必须吐出这些类型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class ChatResult(BaseModel):
    content: str = ""
    raw_json: dict | None = None
    usage: Usage = Usage()
    provider: str = ""
    model: str = ""
    latency_ms: int = 0
    retry: int = 0


class LLMProfile(BaseModel):
    """一个模型配置档案，存在 app_setting 的 llm.profiles 里。"""

    name: str = "default"
    provider: Literal["openai_compat", "gemini"] = "openai_compat"
    base_url: str = "https://api.deepseek.com/v1"
    api_key: str = ""
    model: str = "deepseek-chat"
    supports_json_mode: bool = True
    max_tokens: int = 1024
    temperature: float = 0.8