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


async def update(force: bool = False) -> dict:
    res = await hostctl.call("job_start", name="app_update", args={"force": force}, timeout=15)
    if res.get("ok"):
        await hub.alert("Updating", "Getting the latest version. The panel will refresh by itself.",
                        "info", 20)
    return res


async def os_check() -> dict:
    return await hostctl.call("job_start", name="os_check", timeout=15)


async def os_update(reboot: bool) -> dict:
    res = await hostctl.call("job_start", name="os_update", args={"reboot": reboot}, timeout=15)
    if res.get("ok"):
        await hub.alert("Updating system", "Installing operating system updates in the background.",
                        "info", 20)
    return res
