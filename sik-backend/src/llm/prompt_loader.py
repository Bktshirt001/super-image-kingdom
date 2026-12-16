"""Prompt 模板加载：Prompt 只允许放在 llm/prompts/*.j2，禁止写在代码字符串里。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"

_env = Environment(
    loader=FileSystemLoader(str(PROMPT_DIR)),
    undefined=StrictUndefined,
    autoescape=False,
    trim_blocks=True,
    lstrip_blocks=True,
)


@lru_cache(maxsize=32)
def _template(name: str):  # noqa: ANN202
    return _env.get_template(name)


def render(name: str, **kwargs: object) -> str:
    return _template(name).render(**kwargs)