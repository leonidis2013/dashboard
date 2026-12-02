"""Checks each app's URL so the launcher can show 'offline' and reload when it returns.

Also keeps per-app detail (HTTP status, response time, whether the site refuses to be
shown in a frame) for the Apps tab in the admin portal.
"""
from __future__ import annotations

import asyncio
import time

import httpx

from .config import config
from .hub import hub

details: dict[str, dict] = {}


def _frame_check(headers: httpx.Headers) -> str | None:
    """Return why the site refuses to be framed, or None if framing looks allowed."""
    xfo = headers.get("x-frame-options", "").strip().upper()
    if xfo in ("DENY", "SAMEORIGIN") or xfo.startswith("ALLOW-FROM"):
        return f"X-Frame-Options: {xfo}"
    for part in headers.get("content-security-policy", "").split(";"):
        part = part.strip()
        if part.lower().startswith("frame-ancestors"):
            sources = part.split()[1:]
            if "*" not in sources:
                return "CSP " + part
    return None


async def check_url(client: httpx.AsyncClient, url: str) -> dict:
    t0 = time.monotonic()
    res: dict = {"checked": int(time.time())}
    try:
        # Stream so endless responses (MJPEG webcams) don't hang: headers are enough.
        async with client.stream("GET", url) as r:
            res.update(ok=r.status_code < 500, status=r.status_code,
                       ms=round((time.monotonic() - t0) * 1000),
                       final_url=str(r.url), frame_blocked=_frame_check(r.headers))
    except httpx.ConnectTimeout:
        res.update(ok=False, error="Timed out connecting")
    except httpx.ConnectError as e:
        msg = str(e)
        if "Name or service not known" in msg or "nodename" in msg or "getaddrinfo" in msg:
            msg = "Name not found (DNS)"
        elif "refused" in msg.lower():
            msg = "Connection refused (wrong port, or service down)"
        res.update(ok=False, error=msg or "Can't connect")
    except httpx.ReadTimeout:
        res.update(ok=False, error="Connected but no response")
    except httpx.UnsupportedProtocol:
        res.update(ok=False, error="URL must start with http:// or https://")
    except Exception as e:
        res.update(ok=False, error=str(e) or type(e).__name__)
    return res


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=4, follow_redirects=True, verify=False)


_fails: dict[str, int] = {}


async def loop() -> None:
    async with client() as c:
        while True:
            apps = config.data["apps"]
            results = await asyncio.gather(*(check_url(c, a["url"]) for a in apps))
            details.clear()
            details.update({a["id"]: r for a, r in zip(apps, results)})
            # Only call an app offline after two failed checks in a row (~30 s), so one slow
            # answer doesn't flash "offline" on the screen.
            health = {}
            for a, r in zip(apps, results):
                _fails[a["id"]] = 0 if r["ok"] else _fails.get(a["id"], 0) + 1
                health[a["id"]] = _fails[a["id"]] < 2
            await hub.set("health", health)
            await asyncio.sleep(15)
