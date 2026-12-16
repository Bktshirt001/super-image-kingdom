"""推荐回答项任务：给玩家三条可以点的下一步行动建议。

设计要点：
- 只读上下文，不写任何状态；失败就返回空列表，前端不显示 chips 而已；
- 每条建议都是「玩家能说 / 能做的事」，不替 NPC 决定反应；
- 最多三条、每条截 60 字，防止模型写成长段剧情。
"""

from __future__ import annotations

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.common import StoryTime
from src.core.schemas.llm_common import ChatMessage
from src.llm.prompt_loader import render
from src.utils.text_helper import parse_json_lenient

SUGGEST_MAX = 3
SUGGEST_LEN_MAX = 60


async def run(
    client: BaseLLMClient,
    *,
    core: str,
    scene: str,
    story_time: StoryTime,
    ctx_text: str,
) -> list[str]:
    """返回最多三条建议；解析失败返回 []。"""
    prompt = render(
        "suggest.j2",
        core=core,
        time=story_time.label(),
        period=story_time.period(),
        scene=scene or "（未指定）",
        hot=ctx_text or "（故事刚刚开始，还没有发生什么）",
    )
    result = await client.chat_completion(
        [ChatMessage(role="user", content=prompt)],
        temperature=0.7,
        max_tokens=260,
        response_format="json_object",
    )
    try:
        data = parse_json_lenient(result.content or "")
    except Exception:  # noqa: BLE001 —— 解析失败就当没有建议，不打断界面
        return []
    raw = data.get("suggestions", []) if isinstance(data, dict) else []
    out: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            text = str(item).strip()
            if not text or text in out:
                continue
            out.append(text[:SUGGEST_LEN_MAX])
            if len(out) >= SUGGEST_MAX:
                break
    return out
