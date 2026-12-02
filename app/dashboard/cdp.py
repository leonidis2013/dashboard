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


# Remote control: live screencast out, mouse/keyboard in ------------------------
_KEYS = {  # key -> (windowsVirtualKeyCode, code, text)
    "Enter": (13, "Enter", "\r"), "Backspace": (8, "Backspace", ""), "Tab": (9, "Tab", ""),
    "Escape": (27, "Escape", ""), "Delete": (46, "Delete", ""), "Home": (36, "Home", ""),
    "End": (35, "End", ""), "PageUp": (33, "PageUp", ""), "PageDown": (34, "PageDown", ""),
    "ArrowLeft": (37, "ArrowLeft", ""), "ArrowUp": (38, "ArrowUp", ""),
    "ArrowRight": (39, "ArrowRight", ""), "ArrowDown": (40, "ArrowDown", ""),
}


async def remote_session(client) -> None:
    """Bridge an admin websocket to the kiosk: frames out, input in. Ends when either side closes."""
    import asyncio

    url = await _launcher_ws()
    if not url:
        raise RuntimeError("kiosk browser not found")
    async with websockets.connect(url, max_size=64 * 1024 * 1024) as cdp:
        ids = iter(range(1000, 10**9))
        size = {"w": 1920, "h": 1080}
        screencast = {"format": "jpeg", "quality": 60, "maxWidth": 1600, "maxHeight": 1600}

        async def send(method: str, params: dict | None = None) -> None:
            await cdp.send(json.dumps({"id": next(ids), "method": method, "params": params or {}}))

        async def frames_out() -> None:
            async for raw in cdp:
                m = json.loads(raw)
                if m.get("method") == "Page.loadEventFired":
                    # The launcher reloaded (e.g. after an update): restart the stream.
                    await send("Page.stopScreencast")
                    await send("Page.startScreencast", screencast)
                    await client.send_text(json.dumps({"t": "reloaded"}))
                    continue
                if m.get("method") != "Page.screencastFrame":
                    continue
                p = m["params"]
                md = p.get("metadata", {})
                size["w"], size["h"] = md.get("deviceWidth", size["w"]), md.get("deviceHeight", size["h"])
                await send("Page.screencastFrameAck", {"sessionId": p["sessionId"]})
                await client.send_text(json.dumps({"t": "frame", "data": p["data"],
                                                   "w": size["w"], "h": size["h"]}))

        async def input_in() -> None:
            while True:
                m = json.loads(await client.receive_text())
                t = m.get("t")
                x, y = float(m.get("x", 0)) * size["w"], float(m.get("y", 0)) * size["h"]
                if t == "mouse":
                    await send("Input.dispatchMouseEvent", {
                        "type": m["type"], "x": x, "y": y,
                        "button": "left" if m["type"] != "mouseMoved" or m.get("down") else "none",
                        "buttons": 1 if m.get("down") or m["type"] == "mousePressed" else 0,
                        "clickCount": 1})
                elif t == "wheel":
                    await send("Input.dispatchMouseEvent", {
                        "type": "mouseWheel", "x": x, "y": y,
                        "deltaX": float(m.get("dx", 0)), "deltaY": float(m.get("dy", 0))})
                elif t == "text":
                    await send("Input.insertText", {"text": str(m.get("text", ""))[:2000]})
                elif t == "key":
                    key, mods = str(m.get("key", "")), int(m.get("mods", 0))
                    if key in _KEYS:
                        vk, code, text = _KEYS[key]
                    elif len(key) == 1:
                        vk, code, text = ord(key.upper()), "Key" + key.upper() if key.isalpha() else "", ""
                    else:
                        continue
                    down = {"type": "keyDown" if text else "rawKeyDown", "key": key, "code": code,
                            "windowsVirtualKeyCode": vk, "modifiers": mods}
                    if text:
                        down["text"] = text
                    await send("Input.dispatchKeyEvent", down)
                    await send("Input.dispatchKeyEvent", {"type": "keyUp", "key": key, "code": code,
                                                         "windowsVirtualKeyCode": vk, "modifiers": mods})

        await send("Page.enable")
        await send("Page.startScreencast", screencast)
        tasks = [asyncio.create_task(frames_out()), asyncio.create_task(input_in())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            try:
                await send("Page.stopScreencast")
            except Exception:
                pass
