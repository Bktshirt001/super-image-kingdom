"""耗时估算任务：玩家没明说时间时，让模型从这句话里读出跨度。

设计要点：
- 只在「规则层没拿到玩家显式声明」时调用，一次 turn 最多一次；
- 输出走 `DurationResult(source="llm_estimated")`，调用方拿到 None 就退回规则默认；
- 任何异常都不抛出——时间轴宁可多给 30 分钟，也不能因为一次模型抖动让整轮失败。
"""

from __future__ import annotations

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.llm_common import ChatMessage
from src.core.schemas.timeline import DurationResult
from src.llm.prompt_loader import render
from src.utils.text_helper import parse_json_lenient

ESTIMATE_MIN = 1
ESTIMATE_MAX = 1440


def _as_int(value: object) -> int | None:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


async def run(
    client: BaseLLMClient,
    *,
    user_input: str,
    story_label: str,
    scene: str = "",
) -> DurationResult | None:
    """成功返回 llm_estimated 的耗时；解析失败/越界返回 None（调用方回落规则）。"""
    if not user_input.strip():
        return None
    prompt = render(
        "duration_estimate.j2",
        user_input=user_input,
        story_label=story_label,
        scene=scene or "（未指定）",
    )
    result = await client.chat_completion(
        [ChatMessage(role="user", content=prompt)],
        temperature=0.1, max_tokens=120, response_format="json_object",
    )
    data = parse_json_lenient(result.content or "")
    minutes = _as_int(data.get("duration_min"))
    if minutes is None or minutes <= 0:
        return None
    reason = str(data.get("reason", "")).strip()[:40]
    return DurationResult(
        duration_min=max(ESTIMATE_MIN, min(ESTIMATE_MAX, minutes)),
        source="llm_estimated",
        note=reason or "模型估算",
    )
