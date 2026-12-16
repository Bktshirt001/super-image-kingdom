"""路由依赖：统一从容器取对象，方便测试时替换。"""

from __future__ import annotations

from src.core.di import Container, get_container


def container() -> Container:
    return get_container()