"""Idle handling: back to home after a while, then screen off; any touch wakes it.

Touch activity comes from dashboard-hostd, which watches the Pi's input devices directly.
That is the only reliable way: touches inside an iframe never reach the launcher page.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import time

from . import hostctl
from .config import config
from .hub import hub

_awake_since = time.monotonic()
remote_sessions = 0  # while someone is remote-controlling, never blank or go home


async def set_screen(on: bool) -> dict:
    global _awake_since
    d = config.data["display"]
    res = await hostctl.call("screen", on=on, output=d["output"],
                             command=d["screen_on_command"] if on else d["screen_off_command"])
    if on:
        _awake_since = time.monotonic()
    await hub.set("screen_on", on)  # launcher also blanks itself, so this works even without DPMS
    return res


def _night() -> bool:
    d = config.data["display"]
    if not d["night_off_start"] or not d["night_off_end"]:
        return False
    try:
        now = dt.datetime.now().time()
        start = dt.time.fromisoformat(d["night_off_start"])
        end = dt.time.fromisoformat(d["night_off_end"])
    except ValueError:
        return False
    return start <= now < end if start < end else (now >= start or now < end)


async def loop() -> None:
    global _awake_since
    prev_idle = 0.0
    while True:
        await asyncio.sleep(1)
        r = await hostctl.call("idle", timeout=2)
        if not r.get("ok"):
            continue
        idle = float(r["idle_seconds"])
        hub.state["idle_seconds"] = int(idle)
        touched = idle < prev_idle
        prev_idle = idle
        d = config.data["display"]

        if remote_sessions > 0:
            _awake_since = time.monotonic()
            if hub.state.get("saver"):
                await hub.set("saver", False)
            continue

        if not hub.state["screen_on"]:
            if touched:
                await hub.set("saver", False)
                await set_screen(True)
            continue

        # Screen saver: any touch ends it; it starts after the set idle time.
        if touched and hub.state.get("saver"):
            await hub.set("saver", False)
        saver_after = int(d.get("screensaver_seconds") or 0)
        if saver_after and idle >= saver_after and not hub.state.get("saver") \
                and time.monotonic() - _awake_since >= saver_after:
            await hub.go(d["home_page"])
            await hub.set("saver", True)

        off_after = int(d["idle_screen_off_seconds"] or 0)
        if _night():
            off_after = min(off_after, 60) if off_after else 60
        awake_for = time.monotonic() - _awake_since
        if off_after and idle >= off_after and awake_for >= off_after:
            await hub.go(d["home_page"])
            await set_screen(False)
            continue

        home_after = int(d["idle_home_seconds"] or 0)
        if home_after and idle >= home_after and hub.state["page"] != d["home_page"]:
            await hub.go(d["home_page"])
