"""WebSocket 通道：按会话广播事件。

事件类型：
  turn_start / segment / turn_end / error
前端以 seq 去重；断线后可用 GET /segments 补齐。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter()


class ConnectionManager:
    def __init__(self) -> None:
        self._rooms: dict[str, set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, session_id: str, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._rooms.setdefault(session_id, set()).add(ws)

    async def disconnect(self, session_id: str, ws: WebSocket) -> None:
        async with self._lock:
            room = self._rooms.get(session_id)
            if room:
                room.discard(ws)
                if not room:
                    self._rooms.pop(session_id, None)

    async def broadcast(self, session_id: str, event: dict[str, Any]) -> None:
        async with self._lock:
            targets = list(self._rooms.get(session_id, ()))
        payload = json.dumps(event, ensure_ascii=False)
        for ws in targets:
            try:
                await ws.send_text(payload)
            except Exception:  # noqa: BLE001 - 单个连接异常不影响其它连接
                await self.disconnect(session_id, ws)


manager = ConnectionManager()


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket, session_id: str = "") -> None:
    if not session_id:
        await ws.close(code=1008)
        return
    await manager.connect(session_id, ws)
    try:
        await ws.send_text(json.dumps({"type": "hello", "session_id": session_id}, ensure_ascii=False))
        while True:
            raw = await ws.receive_text()
            if raw == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        await manager.disconnect(session_id, ws)