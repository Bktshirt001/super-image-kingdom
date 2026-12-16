"""适配器工厂：按配置档案产出客户端，并做实例缓存。

没有可用配置时不报错，直接返回 MockAdapter —— 让首次启动的人也能看到完整链路。
"""

from __future__ import annotations

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.llm_common import LLMProfile
from src.llm.providers.mock_adapter import MockAdapter
from src.llm.providers.openai_compat_adapter import OpenAICompatAdapter


class LLMFactory:
    _instances: dict[str, BaseLLMClient] = {}

    @classmethod
    def _key(cls, profile: LLMProfile) -> str:
        return f"{profile.provider}|{profile.base_url}|{profile.model}|{bool(profile.api_key)}"

    @classmethod
    def get(cls, profile: LLMProfile | None) -> BaseLLMClient:
        if profile is None or not profile.model:
            return MockAdapter("尚未配置模型")
        if profile.provider == "mock":
            return MockAdapter()

        key = cls._key(profile)
        if key in cls._instances:
            return cls._instances[key]

        if not profile.base_url:
            client: BaseLLMClient = MockAdapter("缺少 base_url")
        elif not profile.api_key and "127.0.0.1" not in profile.base_url and "localhost" not in profile.base_url:
            # 云端提供商没有 Key 时不要静默失败，降级为演示模型并保留原因
            client = MockAdapter("缺少 API Key")
        else:
            client = OpenAICompatAdapter(
                base_url=profile.base_url, api_key=profile.api_key,
                model=profile.model, supports_json_mode=profile.supports_json_mode,
            )
        cls._instances[key] = client
        return client

    @classmethod
    def reset(cls) -> None:
        cls._instances.clear()