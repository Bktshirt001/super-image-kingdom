"""空间抽取：把场景描述切成离散区域图（cheap 档任务，失败由调用方降级）。"""

from __future__ import annotations

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.llm_common import ChatMessage
from src.core.schemas.space import AreaGraph
from src.llm.prompt_loader import render
from src.utils.text_helper import parse_json_lenient


async def run(
    client: BaseLLMClient,
    *,
    location_id: str,
    scene: str,
    names: list[str] | None = None,
) -> AreaGraph | None:
    """返回未校验的原始图；结构不对就返回 None（调用方走降级链）。"""
    user_prompt = render("space_extract.j2", scene=scene or "未知场景",
                         names=names or [])
    result = await client.chat_completion(
        [ChatMessage(role="user", content=user_prompt)],
        temperature=0.3, max_tokens=600, response_format="json_object",
    )
    data = parse_json_lenient(result.content)
    if not isinstance(data, dict) or not isinstance(data.get("areas"), list):
        return None

    # 交给 SpaceService.validate_graph 修结构：这里只做最小转换
    return AreaGraph.model_validate({
        "location_id": location_id,
        "areas": [a for a in data.get("areas", []) if isinstance(a, dict)],
        "adjacency": [e for e in data.get("adjacency", []) if isinstance(e, dict)],
        "default_area": data.get("default_area"),
    })
