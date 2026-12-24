"""Shared live state and the websocket link to the on-screen launcher."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from fastapi import WebSocket


class Hub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.state: dict[str, Any] = {
            "page": "home",
            "screen_on": True,
            "saver": False,
            "printer": {"online": False},
            "ha": {},
            "weather": {},
            "health": {},
            "cds": {},
            "idle_seconds": 0,
        }
        self.listeners: list[Callable[[str, Any], None]] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)
        await ws.send_text(json.dumps({"type": "state", "state": self.state}))

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def send(self, msg: dict) -> None:
        text = json.dumps(msg)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    async def set(self, key: str, value: Any) -> None:
        if self.state.get(key) == value:
            return
        self.state[key] = value
        await self.send({"type": "patch", "key": key, "value": value})
        for fn in self.listeners:
            try:
                fn(key, value)
            except Exception:
                pass

    # Commands pushed to the launcher -------------------------------------
    async def go(self, page: str) -> None:
        await self.set("page", page)
        await self.send({"type": "go", "page": page})

    async def reload(self) -> None:
        await self.send({"type": "reload"})

    async def alert(self, title: str, message: str = "", level: str = "info",
                    timeout: int = 0) -> None:
        await self.send({"type": "alert", "title": title, "message": message,
                         "level": level, "timeout": timeout})

    async def config_changed(self) -> None:
        await self.send({"type": "config"})


hub = Hub()
loop_ref: dict[str, asyncio.AbstractEventLoop] = {}
