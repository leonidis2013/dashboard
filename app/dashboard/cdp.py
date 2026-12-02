"""Chrome DevTools Protocol (localhost only): live screenshots and hard reloads of the kiosk."""
from __future__ import annotations

import base64
import json
import os

import httpx
import websockets

CDP = os.environ.get("DASHBOARD_CDP", "http://127.0.0.1:9222")


async def _launcher_ws() -> str | None:
    async with httpx.AsyncClient(timeout=3) as c:
        targets = (await c.get(CDP + "/json")).json()
    for t in targets:
        if t.get("type") == "page" and ":8080" in t.get("url", ""):
            return t["webSocketDebuggerUrl"]
    pages = [t for t in targets if t.get("type") == "page"]
    return pages[0]["webSocketDebuggerUrl"] if pages else None


async def _call(method: str, params: dict | None = None) -> dict:
    url = await _launcher_ws()
    if not url:
        raise RuntimeError("kiosk browser not found")
    async with websockets.connect(url, max_size=32 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(await ws.recv())
            if msg.get("id") == 1:
                if "error" in msg:
                    raise RuntimeError(msg["error"].get("message", "CDP error"))
                return msg.get("result", {})


async def screenshot() -> bytes:
    res = await _call("Page.captureScreenshot", {"format": "jpeg", "quality": 70})
    return base64.b64decode(res["data"])


async def hard_reload() -> None:
    await _call("Page.reload", {"ignoreCache": True})
