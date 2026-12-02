"""Checks each app's URL so the launcher can show 'offline' and reload when it returns."""
from __future__ import annotations

import asyncio

import httpx

from .config import config
from .hub import hub


async def _check(client: httpx.AsyncClient, url: str) -> bool:
    try:
        # Stream so endless responses (MJPEG webcams) don't hang: headers are enough.
        async with client.stream("GET", url) as r:
            return r.status_code < 500
    except Exception:
        return False


async def loop() -> None:
    async with httpx.AsyncClient(timeout=4, follow_redirects=True, verify=False) as client:
        while True:
            apps = config.data["apps"]
            results = await asyncio.gather(*(_check(client, a["url"]) for a in apps))
            await hub.set("health", {a["id"]: ok for a, ok in zip(apps, results)})
            await asyncio.sleep(15)
