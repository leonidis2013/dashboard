"""Log the panel's Home Assistant frames in with a long-lived access token.

HA's web frontend keeps its login in localStorage ("hassTokens"). A long-lived token is
accepted there as an access token, so we write it into HA's own frame through the local
DevTools connection. The panel then opens HA without a login screen and without
trusted_networks. Only frames whose address matches the configured HA URL are touched.
"""
from __future__ import annotations

import asyncio
import json
import logging
from urllib.parse import urlsplit

import httpx
import websockets

from .cdp import CDP
from .config import config

log = logging.getLogger("dashboard.ha_login")
_done: dict[str, str] = {}  # target id -> url we already confirmed as logged in
_tries: list[float] = []     # recent logins, to stop a reload loop if the token is rejected
status: dict = {"state": "off"}

SCRIPT = """
(() => {
  const want = %(token)s;
  let cur = null;
  try { cur = JSON.parse(localStorage.getItem('hassTokens') || 'null'); } catch (e) {}
  if (cur && cur.access_token === want) return 'ok';
  const o = location.origin;
  localStorage.setItem('hassTokens', JSON.stringify({
    access_token: want, token_type: 'Bearer', expires_in: 1800, refresh_token: '',
    hassUrl: o, clientId: o + '/', expires: 4102444800000 }));
  if (location.pathname.startsWith('/auth/')) location.href = %(target)s;
  else location.reload();
  return 'set';
})()
"""


def _origin(url: str) -> str:
    p = urlsplit(url)
    port = p.port or (443 if p.scheme == "https" else 80)
    return f"{p.scheme}://{(p.hostname or '').lower()}:{port}"


async def _evaluate(ws_url: str, expression: str) -> str | None:
    async with websockets.connect(ws_url, max_size=8 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                  "params": {"expression": expression, "returnByValue": True}}))
        while True:
            m = json.loads(await asyncio.wait_for(ws.recv(), 5))
            if m.get("id") == 1:
                return m.get("result", {}).get("result", {}).get("value")


FAST, SLOW = 4, 20  # seconds: while a frame is being logged in / once everything is logged in


async def loop() -> None:
    interval = FAST
    while True:
        await asyncio.sleep(interval)
        interval = SLOW
        ha = config.data["homeassistant"]
        ha_app = config.app_of("homeassistant")
        if not (ha.get("autologin") and ha.get("token") and ha_app):
            _done.clear()
            status.update(state="off")
            continue
        now = asyncio.get_running_loop().time()
        _tries[:] = [x for x in _tries if now - x < 120]
        if len(_tries) >= 3:
            status.update(state="paused", detail="Home Assistant keeps rejecting the token. "
                          "Check the token, then save settings to try again.")
            continue
        origin = _origin(ha_app["url"])
        target_url = ha_app["url"]
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                targets = (await c.get(CDP + "/json")).json()
        except Exception:
            continue
        if not any(t.get("url", "").startswith("http") and _origin(t["url"]) == origin for t in targets):
            interval = FAST  # HA isn't open yet: catch its frame quickly when it appears
        for t in targets:
            url, tid = t.get("url", ""), t.get("id", "")
            if t.get("type") not in ("iframe", "page") or not url.startswith("http"):
                continue
            if _origin(url) != origin or _done.get(tid) == url or "webSocketDebuggerUrl" not in t:
                continue
            interval = FAST  # a frame we haven't confirmed yet: check again soon
            expr = SCRIPT % {"token": json.dumps(ha["token"]), "target": json.dumps(target_url)}
            try:
                res = await _evaluate(t["webSocketDebuggerUrl"], expr)
                if res == "ok":
                    _done[tid] = url
                    status.update(state="ok", detail="Logged in")
                elif res == "set":
                    _tries.append(now)
                    status.update(state="working", detail="Logging in…")
                    log.info("Logged Home Assistant frame in with the panel token")
            except Exception as e:
                log.debug("HA auto-login skipped for %s: %s", url, e)


def reset() -> None:
    """Called when settings are saved."""
    _done.clear()
    _tries.clear()
