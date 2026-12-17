"""正在生成轮次的取消开关。

路由层在开始一轮生成前调用 `begin(session_id)` 拿到 event 并传给
produce_turn / produce_tick；`POST /api/sessions/{id}/cancel` 调 `cancel`
把它置位。生成流程在关键 await 点检查它，命中后抛 E_TURN_CANCELLED。
"""

from __future__ import annotations

import asyncio

_active: dict[str, asyncio.Event] = {}


def begin(session_id: str) -> asyncio.Event:
    """登记这一轮生成；同一会话在跑时不应再有第二轮（由路由层的忙检查保证）。"""
    event = asyncio.Event()
    _active[session_id] = event
    return event


def end(session_id: str, event: asyncio.Event) -> None:
    if _active.get(session_id) is event:
        _active.pop(session_id, None)


def cancel(session_id: str) -> bool:
    """给正在生成的轮次发取消信号；没有在跑的轮次返回 False。"""
    event = _active.get(session_id)
    if event is None or event.is_set():
        return False
    event.set()
    return True
