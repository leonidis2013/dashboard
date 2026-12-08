"""On-screen keyboard support for every page on the panel, including apps in frames.

Keeps one DevTools connection (localhost only) to the kiosk browser. A small script is
placed in every page and frame; it reports when a text field gets or loses focus and what
kind of field it is. The launcher shows the matching pop-up keyboard, and the keys it sends
come back here and are typed into the focused field by the browser itself, so focus never
leaves the field (works inside Home Assistant, Fluidd and other cross-origin apps).
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging

import httpx
import websockets

from .cdp import CDP, _KEYS
from .config import config
from .hub import hub

log = logging.getLogger("dashboard.keyboard")
BINDING = "__dashKb"

FOCUS_SCRIPT = r"""
(() => {
  if (window.__dashKbInstalled) return;
  window.__dashKbInstalled = true;
  const SKIP = ['checkbox','radio','button','submit','reset','file','range','color','image','hidden'];
  const deep = (el) => { while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement; return el; };
  const editable = (el) => !!el && !el.disabled && !el.readOnly && (el.isContentEditable || el.tagName === 'TEXTAREA' ||
    (el.tagName === 'INPUT' && !SKIP.includes((el.type || 'text').toLowerCase())));
  let last = '';
  const send = (o) => { const s = JSON.stringify(o); if (s !== last) { last = s; try { window.__dashKb(s); } catch (e) {} } };
  const report = () => {
    const el = deep(document.activeElement);
    // Focus is inside a child frame: that frame reports for itself.
    if (el && (el.tagName === 'IFRAME' || el.tagName === 'FRAME') && document.hasFocus()) return;
    if (!editable(el) || !document.hasFocus()) return send({ show: false });
    const t = (el.type || 'text').toLowerCase();
    const im = (el.getAttribute('inputmode') || '').toLowerCase();
    let kind = 'text';
    if (['number', 'tel'].includes(t) || ['numeric', 'decimal', 'tel'].includes(im)) kind = 'numeric';
    else if (t === 'email' || im === 'email') kind = 'email';
    else if (t === 'url' || im === 'url') kind = 'url';
    const r = el.getBoundingClientRect();
    send({ show: true, kind, password: t === 'password', multiline: el.tagName === 'TEXTAREA' || el.isContentEditable,
           low: (r.top + r.bottom) / 2 > innerHeight * 0.5, nonce: Date.now() });
  };
  document.addEventListener('focusin', () => setTimeout(report, 0), true);
  document.addEventListener('focusout', () => setTimeout(report, 60), true);
  window.addEventListener('blur', () => setTimeout(report, 60));
})();
"""


class Agent:
    def __init__(self) -> None:
        self.ws = None
        self.ids = itertools.count(1)
        self.pending: dict[int, asyncio.Future] = {}
        self.launcher_session: str | None = None
        self.sessions: set[str] = set()

    async def call(self, method: str, params: dict | None = None, session: str | None = None,
                   wait: bool = True) -> dict:
        mid = next(self.ids)
        msg = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        fut = asyncio.get_running_loop().create_future() if wait else None
        if fut:
            self.pending[mid] = fut
        await self.ws.send(json.dumps(msg))
        if not fut:
            return {}
        try:
            return await asyncio.wait_for(fut, 5)
        finally:
            self.pending.pop(mid, None)

    async def setup_session(self, session: str, ttype: str, url: str) -> None:
        if session in self.sessions:
            return
        self.sessions.add(session)
        if ttype == "page" and ":8080" in url:
            self.launcher_session = session
        try:
            # Frames inside this page that run in their own process show up as new sessions.
            await self.call("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False,
                                                     "flatten": True}, session)
            await self.call("Runtime.enable", {}, session)
            await self.call("Runtime.addBinding", {"name": BINDING}, session)
            await self.call("Page.enable", {}, session)
            await self.call("Page.addScriptToEvaluateOnNewDocument", {"source": FOCUS_SCRIPT}, session)
            await self.call("Runtime.evaluate", {"expression": FOCUS_SCRIPT}, session)
        except Exception as e:
            log.debug("keyboard setup skipped for %s: %s", url, e)

    async def on_event(self, m: dict) -> None:
        method, p = m.get("method"), m.get("params", {})
        if method == "Target.attachedToTarget":
            info = p.get("targetInfo", {})
            if info.get("type") in ("page", "iframe"):
                asyncio.create_task(self.setup_session(p["sessionId"], info["type"], info.get("url", "")))
        elif method == "Target.detachedFromTarget":
            self.sessions.discard(p.get("sessionId"))
            if p.get("sessionId") == self.launcher_session:
                self.launcher_session = None
        elif method == "Target.targetCreated":
            info = p.get("targetInfo", {})
            if info.get("type") == "page":
                asyncio.create_task(self.call("Target.attachToTarget",
                                              {"targetId": info["targetId"], "flatten": True}, wait=False))
        elif method == "Runtime.bindingCalled" and p.get("name") == BINDING:
            if not config.data["display"].get("keyboard", True):
                return
            try:
                data = json.loads(p.get("payload") or "{}")
            except ValueError:
                return
            await hub.send({"type": "kb", **data})

    async def run_once(self) -> None:
        async with httpx.AsyncClient(timeout=3) as c:
            url = (await c.get(CDP + "/json/version")).json()["webSocketDebuggerUrl"]
        async with websockets.connect(url, max_size=16 * 1024 * 1024) as ws:
            self.ws, self.sessions, self.launcher_session = ws, set(), None
            reader = asyncio.create_task(self._read())
            try:
                await self.call("Target.setDiscoverTargets", {"discover": True})
                await reader
            finally:
                reader.cancel()
                self.ws = None

    async def _read(self) -> None:
        async for raw in self.ws:
            m = json.loads(raw)
            if "id" in m and m["id"] in self.pending:
                fut = self.pending[m["id"]]
                if not fut.done():
                    fut.set_result(m.get("result", {}))
            elif "method" in m:
                await self.on_event(m)

    # Typing ------------------------------------------------------------------
    async def type_text(self, text: str) -> None:
        if self.ws and self.launcher_session and text:
            await self.call("Input.insertText", {"text": text[:500]}, self.launcher_session, wait=False)

    async def press(self, key: str, mods: int = 0) -> None:
        if not (self.ws and self.launcher_session) or key not in _KEYS:
            return
        vk, code, text = _KEYS[key]
        down = {"type": "keyDown" if text else "rawKeyDown", "key": key, "code": code,
                "windowsVirtualKeyCode": vk, "modifiers": mods}
        if text:
            down["text"] = text
        await self.call("Input.dispatchKeyEvent", down, self.launcher_session, wait=False)
        await self.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": key, "code": code,
                                                   "windowsVirtualKeyCode": vk, "modifiers": mods},
                        self.launcher_session, wait=False)


    async def blur(self) -> None:
        """Keyboard closed by hand: take focus out of the field (in whichever frame has it)."""
        for sess in list(self.sessions):
            try:
                await self.call("Runtime.evaluate", {"expression":
                    "(()=>{let e=document.activeElement;while(e&&e.shadowRoot&&e.shadowRoot.activeElement)"
                    "e=e.shadowRoot.activeElement;if(e&&e.blur&&e!==document.body)e.blur();})()"}, sess, wait=False)
            except Exception:
                pass


agent = Agent()


async def loop() -> None:
    while True:
        try:
            await agent.run_once()
        except Exception as e:
            log.debug("keyboard agent: %s", e)
        await asyncio.sleep(3)
