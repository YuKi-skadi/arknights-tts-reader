"""Unified WebSocket event bus for Studio UI synchronization."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

from fastapi import WebSocket


class EventHub:
    """Thread-safe asyncio broadcast hub for typed WebSocket envelopes."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            self._loop = loop

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        with self._lock:
            self._clients.add(websocket)
            if self._loop is None:
                self._loop = asyncio.get_running_loop()

    def disconnect(self, websocket: WebSocket) -> None:
        with self._lock:
            self._clients.discard(websocket)

    async def broadcast(self, event: str, payload: dict[str, Any]) -> None:
        envelope = json.dumps(
            {
                "event": event,
                "ts": int(time.time() * 1000),
                "payload": payload,
            },
            ensure_ascii=False,
        )
        with self._lock:
            targets = list(self._clients)
        if not targets:
            return
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(envelope)
            except Exception:
                dead.append(ws)
        if dead:
            with self._lock:
                for ws in dead:
                    self._clients.discard(ws)

    def emit_sync(self, event: str, payload: dict[str, Any]) -> None:
        """Schedule a broadcast safely from background worker threads."""
        with self._lock:
            loop = self._loop
            has_clients = bool(self._clients)
        if loop is None or not has_clients or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self.broadcast(event, payload), loop)
        except RuntimeError:
            pass
