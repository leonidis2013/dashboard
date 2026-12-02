"""Weather for the home screen: Home Assistant's weather entity, or Open-Meteo as a fallback."""
from __future__ import annotations

import asyncio
import logging

import httpx

from . import homeassistant
from .config import config
from .hub import hub

log = logging.getLogger("dashboard.weather")

# WMO weather codes (Open-Meteo) -> Home Assistant condition names
WMO = {0: "sunny", 1: "sunny", 2: "partlycloudy", 3: "cloudy", 45: "fog", 48: "fog",
       51: "rainy", 53: "rainy", 55: "rainy", 56: "snowy-rainy", 57: "snowy-rainy",
       61: "rainy", 63: "rainy", 65: "pouring", 66: "snowy-rainy", 67: "snowy-rainy",
       71: "snowy", 73: "snowy", 75: "snowy", 77: "snowy", 80: "rainy", 81: "rainy", 82: "pouring",
       85: "snowy", 86: "snowy", 95: "lightning-rainy", 96: "lightning-rainy", 99: "lightning-rainy"}


def _r(v):
    try:
        return round(float(v))
    except (TypeError, ValueError):
        return None


async def _from_ha() -> dict | None:
    w = config.data["weather"]
    if not (config.ha_url() and config.data["homeassistant"]["token"]):
        return None
    async with homeassistant._client() as c:
        entity = w.get("entity_id")
        if not entity:
            states = (await c.get("/api/states")).json()
            ents = [s["entity_id"] for s in states if s["entity_id"].startswith("weather.")]
            if not ents:
                return None
            entity = ents[0]
        s = (await c.get(f"/api/states/{entity}")).json()
        a = s.get("attributes", {})
        daily = []
        try:
            r = await c.post("/api/services/weather/get_forecasts?return_response",
                             json={"entity_id": entity, "type": "daily"})
            data = r.json()
            fc = (data.get("service_response") or data).get(entity, {}).get("forecast", [])
            for d in fc[:6]:
                daily.append({"date": d.get("datetime", "")[:10], "condition": d.get("condition", ""),
                              "hi": _r(d.get("temperature")), "lo": _r(d.get("templow")),
                              "precip": _r(d.get("precipitation_probability"))})
        except Exception as e:
            log.debug("HA forecast failed: %s", e)
        return {
            "ok": True, "source": f"Home Assistant ({entity})",
            "current": {"condition": s.get("state", ""), "temp": _r(a.get("temperature")),
                        "feels": _r(a.get("apparent_temperature")),
                        "unit": a.get("temperature_unit", "°"), "humidity": _r(a.get("humidity")),
                        "wind": (f"{_r(a.get('wind_speed'))} {a.get('wind_speed_unit', '')}".strip()
                                 if a.get("wind_speed") is not None else "")},
            "daily": daily,
        }


async def _from_open_meteo() -> dict | None:
    w = config.data["weather"]
    if not (str(w.get("latitude")).strip() and str(w.get("longitude")).strip()):
        return None
    f = w.get("units", "F") == "F"
    params = {
        "latitude": w["latitude"], "longitude": w["longitude"], "timezone": "auto", "forecast_days": 6,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "temperature_unit": "fahrenheit" if f else "celsius", "wind_speed_unit": "mph" if f else "kmh",
    }
    async with httpx.AsyncClient(timeout=8) as c:
        d = (await c.get("https://api.open-meteo.com/v1/forecast", params=params)).json()
    cur, day = d["current"], d["daily"]
    cond = WMO.get(cur.get("weather_code"), "cloudy")
    if cond == "sunny" and not cur.get("is_day", 1):
        cond = "clear-night"
    return {
        "ok": True, "source": "Open-Meteo",
        "current": {"condition": cond, "temp": _r(cur.get("temperature_2m")),
                    "feels": _r(cur.get("apparent_temperature")), "unit": "°F" if f else "°C",
                    "humidity": _r(cur.get("relative_humidity_2m")),
                    "wind": f"{_r(cur.get('wind_speed_10m'))} {'mph' if f else 'km/h'}"},
        "daily": [{"date": day["time"][i], "condition": WMO.get(day["weather_code"][i], "cloudy"),
                   "hi": _r(day["temperature_2m_max"][i]), "lo": _r(day["temperature_2m_min"][i]),
                   "precip": _r(day["precipitation_probability_max"][i])}
                  for i in range(len(day["time"]))],
    }


async def fetch() -> dict:
    src = config.data["weather"].get("source", "auto")
    errors = []
    for name, fn in (("homeassistant", _from_ha), ("open-meteo", _from_open_meteo)):
        if src not in ("auto", name):
            continue
        try:
            res = await fn()
            if res:
                return res
        except Exception as e:
            errors.append(f"{name}: {e}")
    return {"ok": False, "error": "; ".join(errors) or
            "No weather source: add a weather entity in Home Assistant, or set a location in the portal"}


async def loop() -> None:
    while True:
        if config.data["weather"].get("enabled", True):
            await hub.set("weather", await fetch())
        else:
            await hub.set("weather", {"ok": False, "disabled": True})
        await asyncio.sleep(600)


async def refresh_now() -> None:
    await hub.set("weather", await fetch())
