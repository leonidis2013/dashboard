"""Home page tiles fed from the Home Assistant REST API."""
from __future__ import annotations

import asyncio

import httpx

from .config import config
from .hub import hub


def _client() -> httpx.AsyncClient:
    ha = config.data["homeassistant"]
    return httpx.AsyncClient(
        base_url=config.ha_url(), timeout=5,
        headers={"Authorization": f"Bearer {ha['token']}"})


async def poll_loop() -> None:
    while True:
        ha = config.data["homeassistant"]
        entities = [t["entity_id"] for t in config.data["tiles"] if t.get("entity_id")]
        if not config.ha_url() or not ha["token"] or not entities:
            await asyncio.sleep(5)
            continue
        states = {}
        try:
            async with _client() as c:
                r = await c.get("/api/states")
                r.raise_for_status()
                for s in r.json():
                    if s["entity_id"] in entities:
                        a = s.get("attributes", {})
                        states[s["entity_id"]] = {
                            "state": s["state"],
                            "unit": a.get("unit_of_measurement", ""),
                            "name": a.get("friendly_name", s["entity_id"]),
                        }
            await hub.set("ha", {"online": True, "states": states})
        except Exception:
            await hub.set("ha", {"online": False, "states": {}})
        await asyncio.sleep(3)


async def toggle(entity_id: str) -> dict:
    allowed = {t["entity_id"] for t in config.data["tiles"] if t.get("type") == "toggle"}
    if entity_id not in allowed:
        return {"ok": False, "error": "entity is not a toggle tile"}
    try:
        async with _client() as c:
            r = await c.post("/api/services/homeassistant/toggle", json={"entity_id": entity_id})
        return {"ok": r.status_code < 300}
    except Exception as e:
        return {"ok": False, "error": str(e)}


async def test() -> dict:
    if not config.ha_url():
        return {"ok": False, "error": "No app on the rail has the type Home Assistant"}
    if not config.data["homeassistant"]["token"]:
        return {"ok": False, "error": "No token saved (Passwords tab)"}
    try:
        async with _client() as c:
            r = await c.get("/api/")
        return {"ok": r.status_code == 200, "status": r.status_code}
    except Exception as e:
        return {"ok": False, "error": str(e)}
