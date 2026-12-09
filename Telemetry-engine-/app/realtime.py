"""WebSocket connection manager: pushes every new reading to all open dashboards."""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import WebSocket

log = logging.getLogger("telemetry.ws")


class ConnectionManager:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    @property
    def count(self) -> int:
        return len(self._clients)

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._clients.add(ws)
        log.info("dashboard connected (%d open)", self.count)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)
        log.info("dashboard disconnected (%d open)", self.count)

    async def broadcast(self, message: dict) -> None:
        """Send one JSON message to every client; clients that fail are dropped."""
        if not self._clients:
            return
        text = json.dumps(message, separators=(",", ":"))
        async with self._lock:
            clients = list(self._clients)
        results = await asyncio.gather(*(c.send_text(text) for c in clients), return_exceptions=True)
        dead = [c for c, r in zip(clients, results) if isinstance(r, Exception)]
        if dead:
            async with self._lock:
                for c in dead:
                    self._clients.discard(c)
