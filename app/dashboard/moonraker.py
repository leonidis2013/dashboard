"""Printer: status, controls, files and webcams via the Voron's Moonraker API."""
from __future__ import annotations

import asyncio
import logging
from urllib.parse import quote, urlsplit

import httpx

from .config import config
from .hub import hub

log = logging.getLogger("dashboard.moonraker")

# Macros that already have their own buttons or only make sense inside a print.
HIDDEN_MACROS = {"PAUSE", "RESUME", "CANCEL_PRINT", "PRINT_START", "PRINT_END", "START_PRINT",
                 "END_PRINT", "M600", "SET_PAUSE_NEXT_LAYER", "SET_PAUSE_AT_LAYER",
                 "SET_PRINT_STATS_INFO"}

_objects: dict = {"heaters": [], "sensors": [], "macros": [], "has": [], "loaded": 0.0}


_try = {"i": 0}  # which candidate address is in use


def _candidates() -> list[str]:
    """Moonraker is normally reachable through the printer's web UI address
    (Fluidd/Mainsail proxy it); if not, try Moonraker's own port 7125."""
    url = config.printer_url()
    if not url:
        return []
    p = urlsplit(url)
    c = [f"{p.scheme}://{p.netloc}"]
    if p.port != 7125:
        c.append(f"http://{p.hostname}:7125")
    return c


def _base() -> str:
    c = _candidates()
    return c[_try["i"] % len(c)] if c else ""


def _next_candidate() -> None:
    _try["i"] += 1
    _objects["loaded"] = 0.0


def web_base() -> str:
    """Printer's web server (Fluidd/nginx) — where webcams and thumbnails live."""
    p = urlsplit(config.printer_url())
    return f"{p.scheme}://{p.netloc}"


def _label(obj: str) -> str:
    name = obj.split(" ", 1)[-1]
    return {"extruder": "Hotend", "heater_bed": "Bed"}.get(name, name.replace("_", " ").title())


async def _discover(client: httpx.AsyncClient) -> None:
    r = await client.get(_base() + "/printer/objects/list")
    objs = r.json()["result"]["objects"]
    _objects["heaters"] = [o for o in objs if o in ("extruder", "heater_bed")
                           or o.startswith("heater_generic ")]
    _objects["sensors"] = [o for o in objs if o.startswith(("temperature_sensor ", "temperature_fan "))]
    _objects["macros"] = sorted(
        m for m in (o.split(" ", 1)[1].upper() for o in objs if o.startswith("gcode_macro "))
        if not m.startswith("_") and m not in HIDDEN_MACROS)
    _objects["has"] = [k for k in ("quad_gantry_level", "z_tilt", "bed_mesh", "fan", "motion_report")
                       if k in objs]
    _objects["loaded"] = asyncio.get_running_loop().time()


def _query_body() -> dict:
    q = {"print_stats": None, "display_status": None, "webhooks": None,
         "virtual_sdcard": ["progress"],
         "toolhead": ["homed_axes", "position", "axis_minimum", "axis_maximum"],
         "gcode_move": ["speed_factor", "extrude_factor", "gcode_position"]}
    if "fan" in _objects["has"]:
        q["fan"] = ["speed"]
    if "motion_report" in _objects["has"]:
        q["motion_report"] = ["live_velocity"]
    if "quad_gantry_level" in _objects["has"]:
        q["quad_gantry_level"] = ["applied"]
    if "z_tilt" in _objects["has"]:
        q["z_tilt"] = ["applied"]
    for h in _objects["heaters"]:
        q[h] = ["temperature", "target", "power"]
    for s in _objects["sensors"]:
        q[s] = ["temperature"]
    return {"objects": q}


# Poll fast only while it matters: during a print the progress bar and E-stop state must be
# fresh; when the printer is idle a few seconds is plenty; when it's off, check now and then.
POLL_PRINTING, POLL_IDLE, POLL_OFFLINE = 1.5, 3.0, 10.0


def _unreachable(reason: str) -> dict:
    # One steady message for both candidate addresses, so the screen doesn't get a new
    # update every time the poller switches between them.
    return {"online": False, "error": f"Can't reach the printer at {' or '.join(_candidates())} ({reason})"}


async def poll_loop() -> None:
    async with httpx.AsyncClient(timeout=4) as client:
        while True:
            delay = POLL_OFFLINE
            if not config.app_of("printer"):
                await hub.set("printer", {"online": False, "disabled": True})
                await asyncio.sleep(5)
                continue
            try:
                now = asyncio.get_running_loop().time()
                if not _objects["loaded"] or now - _objects["loaded"] > 60:
                    try:
                        await _discover(client)
                    except Exception:
                        _objects["loaded"] = 0.0  # Klipper not ready yet; basic status still works
                r = await client.post(_base() + "/printer/objects/query", json=_query_body())
                if r.status_code in (401, 403):
                    raise RuntimeError("Moonraker refused the panel (add its network to "
                                       "trusted_clients in moonraker.conf)")
                if r.status_code == 404:
                    _next_candidate()
                    raise RuntimeError("Moonraker not found at " + " or ".join(_candidates()))
                st = r.json()["result"]["status"]
                shaped = _shape(st)
                await hub.set("printer", shaped)
                delay = POLL_PRINTING if shaped["state"] in ("printing", "paused") else POLL_IDLE
            except httpx.ConnectError as e:
                _next_candidate()
                await hub.set("printer", _unreachable(
                    "name not found" if "name" in str(e).lower() else "connection failed"))
            except httpx.TimeoutException:
                _next_candidate()
                await hub.set("printer", _unreachable("no answer"))
            except Exception as e:
                await hub.set("printer", {"online": False, "error": str(e) or type(e).__name__})
            await asyncio.sleep(delay)


def _shape(st: dict) -> dict:
    ps, ds = st.get("print_stats", {}), st.get("display_status", {})
    th, gm = st.get("toolhead", {}), st.get("gcode_move", {})
    progress = float(ds.get("progress") or st.get("virtual_sdcard", {}).get("progress") or 0)
    dur = float(ps.get("print_duration") or 0)
    eta = int(dur / progress - dur) if progress > 0.01 else None
    info = ps.get("info") or {}
    heaters = []
    for h in _objects["heaters"]:
        v = st.get(h, {})
        heaters.append({"id": h, "name": _label(h), "temp": round(v.get("temperature", 0), 1),
                        "target": round(v.get("target", 0)), "power": round(v.get("power", 0) * 100)})
    sensors = [{"id": s, "name": _label(s), "temp": round(st.get(s, {}).get("temperature", 0), 1)}
               for s in _objects["sensors"]]
    ex = st.get("extruder", {})
    bed = st.get("heater_bed", {})
    pos = gm.get("gcode_position") or th.get("position") or [0, 0, 0, 0]
    return {
        "online": True,
        "klippy": st.get("webhooks", {}).get("state", "unknown"),
        "message": st.get("webhooks", {}).get("state_message", "") or ds.get("message") or "",
        "state": ps.get("state", "standby"),
        "file": ps.get("filename", ""),
        "progress": round(progress * 100, 1),
        "elapsed_seconds": int(ps.get("total_duration") or 0),
        "eta_seconds": eta,
        "layer": info.get("current_layer"),
        "layers": info.get("total_layer"),
        "filament_mm": round(float(ps.get("filament_used") or 0)),
        "hotend": [round(ex.get("temperature", 0)), round(ex.get("target", 0))],
        "bed": [round(bed.get("temperature", 0)), round(bed.get("target", 0))],
        "heaters": heaters,
        "sensors": sensors,
        "homed": th.get("homed_axes", ""),
        "position": [round(float(x), 2) for x in pos[:3]],
        "speed_factor": round(float(gm.get("speed_factor", 1)) * 100),
        "flow_factor": round(float(gm.get("extrude_factor", 1)) * 100),
        "fan": round(float(st.get("fan", {}).get("speed", 0)) * 100),
        "leveled": bool(st.get("quad_gantry_level", st.get("z_tilt", {})).get("applied")),
        "macros": _objects["macros"],
        "has": _objects["has"],
    }


# Commands ---------------------------------------------------------------------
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


def _error_text(r: httpx.Response) -> str:
    try:
        return r.json()["error"]["message"]
    except Exception:
        return f"HTTP {r.status_code}"


async def _run_gcode(script: str, label: str) -> None:
    # Moonraker answers only when the G-code finishes (homing/QGL can take minutes).
    try:
        async with httpx.AsyncClient(timeout=None) as client:
            r = await client.post(_base() + "/printer/gcode/script", params={"script": script})
        if r.status_code >= 300:
            await hub.alert(f"{label} failed", _error_text(r), "error", 30)
    except Exception as e:
        await hub.alert(f"{label} failed", str(e), "error", 30)


def gcode(script: str, label: str = "Command") -> dict:
    """Run G-code in the background; errors come back to the screen as an alert."""
    script = script.strip()
    if not script:
        return {"ok": False, "error": "empty"}
    asyncio.create_task(_run_gcode(script, label))
    return {"ok": True}


async def start_print(filename: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(_base() + "/printer/print/start", params={"filename": filename})
        return {"ok": r.status_code < 300, "error": None if r.status_code < 300 else _error_text(r)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


async def files() -> list[dict]:
    async with httpx.AsyncClient(timeout=8) as client:
        r = await client.get(_base() + "/server/files/list", params={"root": "gcodes"})
    items = [f for f in r.json()["result"] if f.get("path", "").lower().endswith((".gcode", ".g", ".gco"))]
    items.sort(key=lambda f: f.get("modified", 0), reverse=True)
    return [{"path": f["path"], "size": f.get("size", 0), "modified": f.get("modified", 0)}
            for f in items[:200]]


async def metadata(filename: str) -> dict:
    async with httpx.AsyncClient(timeout=8) as client:
        r = await client.get(_base() + "/server/files/metadata", params={"filename": filename})
    m = r.json().get("result", {})
    return {"estimated_time": m.get("estimated_time"), "filament_total": m.get("filament_total"),
            "filament_type": m.get("filament_type"), "layer_height": m.get("layer_height"),
            "object_height": m.get("object_height"), "slicer": m.get("slicer"),
            "thumbs": [t.get("relative_path") for t in sorted(
                m.get("thumbnails") or [], key=lambda t: t.get("width", 0))]}


async def thumbnail(filename: str, large: bool) -> tuple[bytes, str] | None:
    meta = await metadata(filename)
    thumbs = [t for t in meta["thumbs"] if t]
    if not thumbs:
        return None
    rel = thumbs[-1] if large else thumbs[0]
    folder = filename.rsplit("/", 1)[0] + "/" if "/" in filename else ""
    async with httpx.AsyncClient(timeout=8) as client:
        r = await client.get(_base() + "/server/files/gcodes/" + quote(folder + rel))
    if r.status_code != 200:
        return None
    return r.content, r.headers.get("content-type", "image/png")


async def webcams() -> list[dict]:
    async with httpx.AsyncClient(timeout=5) as client:
        r = await client.get(_base() + "/server/webcams/list")
    out = []
    for w in r.json().get("result", {}).get("webcams", []):
        if not w.get("enabled", True):
            continue

        def absolute(u: str) -> str:
            if not u:
                return ""
            return u if u.startswith("http") else web_base() + ("" if u.startswith("/") else "/") + u

        out.append({"name": w.get("name", "Camera"), "service": w.get("service", ""),
                    "stream": absolute(w.get("stream_url", "")),
                    "snapshot": absolute(w.get("snapshot_url", "")),
                    "flip_h": w.get("flip_horizontal", False), "flip_v": w.get("flip_vertical", False),
                    "rotation": w.get("rotation", 0)})
    return out
