"""System actions shared by the portal, the launcher and MQTT."""
from __future__ import annotations

from . import hostctl, idle
from .hub import hub


async def screen(on: bool) -> dict:
    return await idle.set_screen(on)


async def reboot() -> dict:
    await hub.alert("Rebooting", "The panel will be back in about a minute.", "warn")
    return await hostctl.call("reboot")


async def restart_kiosk() -> dict:
    return await hostctl.call("restart_kiosk")


async def update() -> dict:
    await hub.alert("Updating", "Pulling the latest version from GitHub and rebuilding.", "info", 15)
    return await hostctl.call("update", timeout=10)
