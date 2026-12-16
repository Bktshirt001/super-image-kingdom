"""流式 JSON 生成：边收模型的增量，边回调「已经出现的 segments」。

任务层（旁白 / 台词 / 世界自主运转）本来只调 chat_completion 拿整段 JSON。
这里在它们之上加一层：需要实时显示时走 stream_completion，每收到 16 个字符
就扫描一次不完整的 JSON，把目前看到的对象回调出去；流式不可用或中途出错
就退回普通 chat_completion，保证生成不中断。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.llm_common import ChatMessage
from src.utils.json_partial import scan_segments

PartialCallback = Callable[[list[dict]], Awaitable[None]]
EMIT_EVERY_CHARS = 16


async def complete_json(
    client: BaseLLMClient,
    messages: list[ChatMessage],
    *,
    temperature: float,
    max_tokens: int,
    on_partial: PartialCallback | None = None,
) -> str:
    """生成一段 JSON 文本；给了 on_partial 就走流式并实时回调。"""
    if on_partial is None:
        result = await client.chat_completion(
            messages, temperature=temperature, max_tokens=max_tokens,
            response_format="json_object",
        )
        return result.content

    buffer = ""
    emitted = 0
    try:
        async for piece in client.stream_completion(
            messages, temperature=temperature, max_tokens=max_tokens,
            response_format="json_object",
        ):
            if not piece:
                continue
            buffer += piece
            if len(buffer) - emitted < EMIT_EVERY_CHARS:
                continue
            emitted = len(buffer)
            items = scan_segments(buffer)
            if items:
                await on_partial(items)
    except Exception:  # noqa: BLE001 - 流式不可用/中断：退回非流式调用
        result = await client.chat_completion(
            messages, temperature=temperature, max_tokens=max_tokens,
            response_format="json_object",
        )
        return result.content

    if not buffer.strip():
        result = await client.chat_completion(
            messages, temperature=temperature, max_tokens=max_tokens,
            response_format="json_object",
        )
        return result.content
    items = scan_segments(buffer)
    if items:
        await on_partial(items)
    return buffer
