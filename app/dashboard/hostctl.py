"""Client for dashboard-hostd, the small root helper on the Pi (reboot, screen, idle, update)."""
from __future__ import annotations

import asyncio
import json
import os

SOCKET = os.environ.get("DASHBOARD_HOST_SOCKET", "/run/dashboard/host.sock")


async def call(cmd: str, timeout: float = 5.0, **args) -> dict:
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(SOCKET), timeout)
    except (OSError, asyncio.TimeoutError):
        return {"ok": False, "error": "host helper not reachable"}
    try:
        writer.write((json.dumps({"cmd": cmd, **args}) + "\n").encode())
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout)
        return json.loads(line or b"{}")
    except (OSError, ValueError, asyncio.TimeoutError) as e:
        return {"ok": False, "error": str(e) or "timeout"}
    finally:
        writer.close()
