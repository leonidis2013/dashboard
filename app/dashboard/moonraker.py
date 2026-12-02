"""Printer status strip and E-stop via the Voron's Moonraker API."""
from __future__ import annotations

import asyncio

import httpx

from .config import config
from .hub import hub

QUERY = ("/printer/objects/query?print_stats=state,filename,print_duration,info"
         "&display_status=progress&extruder=temperature,target"
         "&heater_bed=temperature,target&webhooks=state,state_message")


def _base() -> str:
    return config.data["moonraker"]["url"].rstrip("/")


async def poll_loop() -> None:
    async with httpx.AsyncClient(timeout=4) as client:
        while True:
            m = config.data["moonraker"]
            if not m["enabled"]:
                await hub.set("printer", {"online": False, "disabled": True})
                await asyncio.sleep(5)
                continue
            try:
                r = await client.get(_base() + QUERY)
                st = r.json()["result"]["status"]
                ps, ds = st.get("print_stats", {}), st.get("display_status", {})
                ex, bed = st.get("extruder", {}), st.get("heater_bed", {})
                progress = float(ds.get("progress") or 0)
                dur = float(ps.get("print_duration") or 0)
                eta = int(dur / progress - dur) if progress > 0.01 else None
                info = ps.get("info") or {}
                await hub.set("printer", {
                    "online": True,
                    "klippy": st.get("webhooks", {}).get("state", "unknown"),
                    "message": st.get("webhooks", {}).get("state_message", ""),
                    "state": ps.get("state", "standby"),
                    "file": ps.get("filename", ""),
                    "progress": round(progress * 100, 1),
                    "eta_seconds": eta,
                    "layer": info.get("current_layer"),
                    "layers": info.get("total_layer"),
                    "hotend": [round(ex.get("temperature", 0)), round(ex.get("target", 0))],
                    "bed": [round(bed.get("temperature", 0)), round(bed.get("target", 0))],
                })
            except Exception:
                await hub.set("printer", {"online": False})
            await asyncio.sleep(2)


async def command(action: str) -> dict:
    paths = {
        "estop": "/printer/emergency_stop",
        "pause": "/printer/print/pause",
        "resume": "/printer/print/resume",
        "cancel": "/printer/print/cancel",
        "firmware_restart": "/printer/firmware_restart",
    }
    if action not in paths:
        return {"ok": False, "error": "unknown action"}
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.post(_base() + paths[action])
        return {"ok": r.status_code < 300, "status": r.status_code}
    except Exception as e:
        return {"ok": False, "error": str(e)}
