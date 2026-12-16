# 10 · LLM 抽象层实现设计（LLMGateway）

## 1. 模块定位与边界

**做什么**
- 提供全系统唯一的模型调用入口，屏蔽厂商差异。
- 适配 OpenAI 兼容（GPT / DeepSeek / Ollama 等）与 Gemini 原生接口。
- 统一 JSON 模式、流式输出、重试退避、故障转移、用量统计、日志。

**不做什么**
- 不写业务 Prompt（在 `llm/prompts/*.j2`）。
- 不做业务判断与阈值计算。
- 不做 Token 预算的最终裁剪（预算器在记忆层，本层只报用量）。

**对外能力**

| 方法 | 用途 |
| --- | --- |
| `chat_completion(messages, **opts)` | 统一非流式调用 |
| `stream_completion(messages, **opts)` | 统一流式迭代器 |
| `profile_for(agent_name)` | 按 Agent 取模型配置 |

---

## 2. 统一契约

```python
# core/schemas/llm_common.py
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
    content: str
    raw_json: dict | None = None
    usage: Usage = Usage()
    provider: str = ""
    model: str = ""
    latency_ms: int = 0
    retry: int = 0
```

**角色纪律**：全系统只用 `system / user / assistant` 三种；厂商差异由适配器转换，业务层不得出现厂商专属角色名。

---

## 3. 抽象基类

```python
# core/abstractions/llm_base.py
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from core.schemas.llm_common import ChatMessage, ChatResult

class BaseLLMClient(ABC):
    provider: str = "base"

    @abstractmethod
    async def chat_completion(
        self,
        messages: list[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
        response_format: str = "text",     # text | json_object
        timeout_s: float = 60.0,
    ) -> ChatResult: ...

    @abstractmethod
    def stream_completion(
        self,
        messages: list[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
    ) -> AsyncIterator[str]: ...
```

---

## 4. 适配器实现

### 4.1 OpenAI 兼容适配器（GPT / DeepSeek / Ollama）

```python
# llm/providers/openai_compat_adapter.py
from openai import AsyncOpenAI

class OpenAICompatAdapter(BaseLLMClient):
    provider = "openai_compat"

    def __init__(self, base_url: str, api_key: str, model: str,
                 supports_json_mode: bool = True):
        self._c = AsyncOpenAI(base_url=base_url, api_key=api_key)
        self._model = model
        self._json_ok = supports_json_mode

    async def chat_completion(self, messages, temperature=0.7, max_tokens=1024,
                              response_format="text", timeout_s=60.0):
        kw = dict(model=self._model, temperature=temperature,
                  max_tokens=max_tokens,
                  messages=[m.model_dump() for m in messages],
                  timeout=timeout_s)
        if response_format == "json_object" and self._json_ok:
            kw["response_format"] = {"type": "json_object"}

        resp = await self._c.chat.completions.create(**kw)
        text = resp.choices[0].message.content or ""
        usage = Usage(prompt_tokens=resp.usage.prompt_tokens,
                      completion_tokens=resp.usage.completion_tokens)
        return ChatResult(content=text, usage=usage,
                          provider=self.provider, model=self._model)
```

**要点**：DeepSeek 与 Ollama 只换 `base_url / api_key / model`，无需新代码；不支持 JSON 模式的模型降级为「靠 Prompt 约束 + 解析容错」。

### 4.2 Gemini 适配器

```python
# llm/providers/gemini_adapter.py
class GeminiAdapter(BaseLLMClient):
    provider = "gemini"

    async def chat_completion(self, messages, temperature=0.7, max_tokens=1024,
                              response_format="text", timeout_s=60.0):
        # 1) system 消息抽出来放进 system_instruction
        system_parts = [m.content for m in messages if m.role == "system"]
        contents = [{"role": "user" if m.role == "user" else "model",
                     "parts": [{"text": m.content}]}
                    for m in messages if m.role != "system"]

        cfg = {"temperature": temperature, "max_output_tokens": max_tokens}
        if response_format == "json_object":
            cfg["response_mime_type"] = "application/json"

        resp = await self._client.generate_content(
            model=self._model,
            contents=contents,
            system_instruction="\n".join(system_parts) or None,
            generation_config=cfg)

        return ChatResult(content=resp.text or "",
                          usage=Usage(prompt_tokens=resp.usage_metadata.prompt_token_count,
                                      completion_tokens=resp.usage_metadata.candidates_token_count),
                          provider=self.provider, model=self._model)
```

**三项必须转换的差异**：`system_instruction`、`generationConfig` 命名、`usageMetadata` 字段名。

---

## 5. 工厂与配置

```python
# llm/factory.py
class LLMFactory:
    _instances: dict[str, BaseLLMClient] = {}

    @classmethod
    def get(cls, profile_name: str, cfg) -> BaseLLMClient:
        if profile_name in cls._instances:
            return cls._instances[profile_name]
        p = cfg.llm_profiles[profile_name]
        client = (OpenAICompatAdapter(p.base_url, p.api_key, p.model)
                  if p.provider == "openai_compat"
                  else GeminiAdapter(p.api_key, p.model))
        cls._instances[profile_name] = client
        return client
```

```yaml
llm_profiles:
  cheap:
    provider: openai_compat
    base_url: "https://api.deepseek.com/v1"
    model: "deepseek-chat"
  strong:
    provider: openai_compat
    base_url: "https://api.openai.com/v1"
    model: "gpt-4o-mini"
  gemini:
    provider: gemini
    model: "gemini-2.0-flash"

agent_profiles:            # 按 Agent 分配模型
  narrative: strong
  speech: strong
  orchestrator: strong
  event_summarize: cheap
  space_extract: cheap
  world_derive: cheap
```

**分配建议**：摘要、空间抽取、衍生用便宜模型；旁白与对话用强模型；编排在需要模型判断时才用强模型。

---

## 6. 横切能力

### 6.1 重试与退避

```python
async def with_retry(fn, *, retries=2, base_delay=1.5):
    for i in range(retries + 1):
        try:
            return await fn()
        except (RateLimitError, TimeoutError) as e:
            if i == retries:
                raise AppError("E_LLM_TIMEOUT", str(e))
            await asyncio.sleep(base_delay ** i)
        except AuthError as e:
            raise AppError("E_LLM_AUTH", str(e))     # 认证错误不重试
```

### 6.2 故障转移

配置 `fallback: [strong, cheap]`：主 profile 连续失败达阈值，自动切备用，并在响应中标记 `provider` 便于观测。

### 6.3 JSON 解析容错

```python
def parse_json_lenient(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)        # 剥离 Markdown 围栏/说明文字
        if m:
            return json.loads(m.group(0))
        raise AppError("E_LLM_FORMAT", "输出非法 JSON")
```

**纪律**：解析成功不等于可用，必须再过 Pydantic 校验；两次失败即放弃该项，不让脏数据入库。

### 6.4 用量与日志

每条调用写一条结构化日志（见 `00-模块总览` 第 6 节），字段含 `task / provider / model / usage / latency / retry / schema_ok`。

---

## 7. 流式输出

- 适配器各自实现 `stream_completion`，对外统一 `AsyncIterator[str]`。
- 业务层流式仅用于**旁白整段渲染**与前端体验；结构化片段（`speech` 等）建议非流式，避免半截 JSON 无法校验。
- 流式过程中不落库，结束后统一校验入库。

---

## 8. 错误处理

| 错误码 | 场景 | 处理 |
| --- | --- | --- |
| `E_LLM_TIMEOUT` | 超时/限流耗尽重试 | 上层降级（单路生成失败） |
| `E_LLM_AUTH` | 密钥无效 | 立即失败并告警 |
| `E_LLM_FORMAT` | 输出非法 JSON | 重试一次，仍失败丢弃该段 |
| `E_LLM_PARAM` | 传了不支持的参数 | 适配器丢弃并告警，不抛错 |
| `E_LLM_FALLBACK` | 主备皆失败 | 返回兜底文案，标记降级 |

---

## 9. 配置项

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `llm.retries` | 2 | 重试次数 |
| `llm.backoff_base` | 1.5 | 退避基数 |
| `llm.timeout_s` | 60 | 单次超时 |
| `llm.max_prompt_tokens_guard` | 8000 | 超限前置告警 |
| `llm.fallback` | [] | 故障转移链 |
| `llm.log_usage` | true | 是否记录用量 |

---

## 10. 测试要点

1. 两个适配器返回同一 `ChatResult` 结构（字段无缺）。
2. JSON 模式参数映射正确（OpenAI `response_format` / Gemini `response_mime_type`）。
3. system 消息在 Gemini 被搬到 `system_instruction`。
4. 限流触发重试并最终成功；认证失败不重试。
5. `parse_json_lenient` 能处理 Markdown 围栏包裹的 JSON。
6. 不支持的参数被丢弃而非抛异常。
7. 用量统计与日志字段完整。

---

## 11. 与其它模块的契约

| 关系 | 内容 |
| --- | --- |
| ← 各 tasks | 只调 `chat_completion` / `stream_completion`，不接触厂商 SDK |
| → 记忆/世界观/空间/角色 | 提供结构化生成（由各 task 解析后传回） |
| → 运维 | 用量日志、失败率、慢请求 |
| 独立 | 可单测、可替换、可灰度（按 profile 切模型） |
