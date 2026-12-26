"""Real-time event bus and WebSocket connection manager."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from fastapi import WebSocket


class EventBus:
    """Broadcasts structured real-time events to all connected WebSocket clients."""

    def __init__(self) -> None:
        self._connections: dict[WebSocket, dict[str, Any]] = {}
        self._lock = asyncio.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, ws: WebSocket, meta: dict[str, Any] | None = None) -> None:
        await ws.accept()
        async with self._lock:
            self._connections[ws] = meta or {}

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._connections.pop(ws, None)

    @property
    def client_count(self) -> int:
        return len(self._connections)

    def get_clients(self) -> list[dict[str, Any]]:
        return [
            {
                "device_id": meta.get("device_id", ""),
                "device_name": meta.get("device_name", "Unknown"),
                "is_host_desktop": bool(meta.get("is_host_desktop", False)),
                "ip": meta.get("ip", ""),
            }
            for meta in self._connections.values()
        ]

    async def emit(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        host_only: bool = False,
    ) -> None:
        message = json.dumps(
            {
                "type": event_type,
                "payload": payload,
                "ts": time.time(),
            }
        )
        dead: list[WebSocket] = []
        async with self._lock:
            targets = list(self._connections.items())
        for ws, meta in targets:
            if host_only and not meta.get("is_host_desktop"):
                continue
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.pop(ws, None)

    def emit_threadsafe(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        host_only: bool = False,
    ) -> None:
        """Schedule an event broadcast from a worker thread."""
        loop = self._loop
        if loop and loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.emit(event_type, payload, host_only=host_only),
                loop,
            )


event_bus = EventBus()
