"""dashboard — touch panel launcher + admin portal."""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import actions, auth, cdp, cds, ha_login, health, homeassistant, hostctl, idle, kb_agent, moonraker, weather
from .config import RESERVED_PAGES, config
from .hub import hub, loop_ref
from .mqtt_bridge import bridge

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
VERSION = (ROOT / "VERSION").read_text().strip() if (ROOT / "VERSION").exists() else "dev"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    loop_ref["main"] = asyncio.get_running_loop()
    hub.state["page"] = config.data["display"]["home_page"]
    hub.state["version"] = VERSION  # launcher reloads itself when this changes after an update
    tasks = [asyncio.create_task(fn()) for fn in
             (moonraker.poll_loop, homeassistant.poll_loop, health.loop, idle.loop,
              ha_login.loop, weather.loop, kb_agent.loop)]
    bridge.restart()
    try:
        await run_in_threadpool(cds.importer.start, VERSION)
    except OSError as e:  # e.g. no music storage: the rest of the panel must still work
        logging.getLogger("dashboard.cds").error("CD import is off: %s", e)
    yield
    bridge.stop()
    await run_in_threadpool(cds.importer.shutdown)
    for t in tasks:
        t.cancel()


app = FastAPI(title="dashboard", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def no_stale_static(request: Request, call_next):
    """Make the kiosk re-check CSS/JS on every load so updates show up without a hard reload."""
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


admin = Depends(auth.require_admin)
panel = Depends(auth.require_kiosk_or_admin)


# Pages -------------------------------------------------------------------
@app.get("/")
async def launcher_page():
    return FileResponse(STATIC / "launcher" / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/admin")
async def admin_page():
    return FileResponse(STATIC / "admin" / "index.html", headers={"Cache-Control": "no-store"})


# Launcher ----------------------------------------------------------------
@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    host = ws.client.host if ws.client else ""
    if host not in ("127.0.0.1", "::1") and not auth.valid_session(ws.cookies.get(auth.COOKIE)):
        await ws.close(code=4403)
        return
    await hub.connect(ws)
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            if msg.get("type") == "page":
                await hub.set("page", str(msg.get("page", "home")))
            elif msg.get("type") == "wake":
                await actions.screen(True)
            elif msg.get("type") == "saver_on":
                await hub.set("saver", True)
            elif msg.get("type") == "saver_off":
                await hub.set("saver", False)
            elif msg.get("type") == "kb_text" and auth.is_kiosk_ws(ws):
                await kb_agent.agent.type_text(str(msg.get("text", "")))
            elif msg.get("type") == "kb_key" and auth.is_kiosk_ws(ws):
                await kb_agent.agent.press(str(msg.get("key", "")))
            elif msg.get("type") == "kb_blur" and auth.is_kiosk_ws(ws):
                await kb_agent.agent.blur()
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        hub.disconnect(ws)


@app.websocket("/ws/remote")
async def ws_remote(ws: WebSocket):
    """Admin-only live view + control of the touchscreen (troubleshooting)."""
    if not auth.valid_session(ws.cookies.get(auth.COOKIE)):
        await ws.close(code=4401)
        return
    await ws.accept()
    idle.remote_sessions += 1
    try:
        if not hub.state["screen_on"]:
            await actions.screen(True)  # the browser stops painting while the screen is off
        await cdp.remote_session(ws)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await ws.send_text(json.dumps({"t": "error", "message": str(e)}))
            await ws.close()
        except Exception:
            pass
    finally:
        idle.remote_sessions -= 1


@app.get("/api/launcher", dependencies=[panel])
async def launcher_config():
    return config.launcher_view()


@app.get("/api/kiosk")
async def kiosk_settings(request: Request):
    """Read by start-kiosk.sh on the Pi before Chromium starts."""
    if not auth.is_kiosk(request):
        raise HTTPException(403)
    d = config.data["display"]
    return {"rotation": int(d["rotation"]), "output": d["output"]}


@app.post("/api/printer/action/{action}", dependencies=[panel])
async def printer_action(action: str):
    return await moonraker.command(action)


@app.post("/api/printer/gcode", dependencies=[panel])
async def printer_gcode(body: dict):
    return moonraker.gcode(str(body.get("script", "")), str(body.get("label", "Command")))


@app.post("/api/printer/start", dependencies=[panel])
async def printer_start(body: dict):
    return await moonraker.start_print(str(body.get("filename", "")))


@app.get("/api/printer/files", dependencies=[panel])
async def printer_files():
    try:
        return {"ok": True, "files": await moonraker.files()}
    except Exception as e:
        return {"ok": False, "error": str(e), "files": []}


@app.get("/api/printer/metadata", dependencies=[panel])
async def printer_metadata(filename: str):
    try:
        return {"ok": True, **(await moonraker.metadata(filename))}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/printer/thumb", dependencies=[panel])
async def printer_thumb(filename: str, large: int = 0):
    try:
        res = await moonraker.thumbnail(filename, bool(large))
    except Exception:
        res = None
    if not res:
        raise HTTPException(404)
    return Response(res[0], media_type=res[1], headers={"Cache-Control": "max-age=3600"})


@app.get("/api/printer/webcams", dependencies=[panel])
async def printer_webcams():
    try:
        return {"ok": True, "webcams": await moonraker.webcams()}
    except Exception as e:
        return {"ok": False, "error": str(e), "webcams": []}


@app.post("/api/ha/toggle", dependencies=[panel])
async def ha_toggle(body: dict):
    return await homeassistant.toggle(str(body.get("entity_id", "")))


@app.post("/api/screen", dependencies=[panel])
async def screen(body: dict):
    return await actions.screen(bool(body.get("on", True)))


@app.post("/api/page", dependencies=[panel])
async def set_page(body: dict):
    await hub.go(str(body.get("page", "home")))
    return {"ok": True}


# CD import -----------------------------------------------------------------
def _cd(fn, *args) -> dict:
    try:
        return {"ok": True, "result": fn(*args)}
    except cds.Problem as e:
        return {"ok": False, "error": str(e)}
    except OSError as e:
        return {"ok": False, "error": e.strerror or str(e)}


@app.get("/api/cds", dependencies=[panel])
def cds_list():
    return {"state": cds.importer.snapshot(), "entries": cds.importer.listing()}


@app.post("/api/cds/drive/{what}", dependencies=[panel])
def cds_drive(what: str):
    if what not in ("start", "cancel", "eject"):
        raise HTTPException(404)
    return _cd(cds.importer.command, what)


@app.post("/api/cds/entry/{eid}/save", dependencies=[panel])
def cds_save(eid: str, body: dict):
    return _cd(cds.importer.accept, eid, body)


@app.post("/api/cds/entry/{eid}/lookup", dependencies=[panel])
def cds_lookup(eid: str):
    return _cd(cds.importer.retry_lookup, eid)


@app.post("/api/cds/entry/{eid}/suggest", dependencies=[panel])
def cds_suggest(eid: str, body: dict):
    return _cd(cds.importer.suggest, eid, str(body.get("key", "")))


@app.post("/api/cds/entry/{eid}/search", dependencies=[panel])
def cds_search(eid: str, body: dict):
    return _cd(cds.importer.search, eid, str(body.get("text", "")))


@app.post("/api/cds/entry/{eid}/delete", dependencies=[panel])
def cds_delete(eid: str):
    return _cd(cds.importer.delete, eid)


@app.post("/api/cds/check", dependencies=[admin])
def cds_check(body: dict):
    ids = body.get("ids")
    return _cd(cds.importer.check, ids if isinstance(ids, list) else [], bool(body.get("free")),
               bool(body.get("fetch")))


@app.post("/api/cds/check/stop", dependencies=[admin])
def cds_check_stop():
    return _cd(cds.importer.stop_checks)


@app.post("/api/cds/group", dependencies=[admin])
def cds_group(body: dict):
    return _cd(cds.importer.group, body)


@app.get("/api/cds/entry/{eid}/cover", dependencies=[panel])
def cds_cover(eid: str):
    e = next((e for e in cds.importer.entries if e["id"] == eid and e["cover"]), None)
    path = cds.COVERS / e["cover"] if e else None
    if not path or not path.exists():
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


async def _picture(request: Request, limit: int) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise HTTPException(413, f"That picture is too big ({limit >> 20} MB at most)")
    return bytes(data)


@app.put("/api/cds/entry/{eid}/cover", dependencies=[admin])
async def cds_set_cover(eid: str, request: Request):
    data = await _picture(request, cds.cdmeta.MAX_COVER)
    return await run_in_threadpool(_cd, cds.importer.set_cover, eid, data)


@app.get("/api/cds/entry/{eid}/scan", dependencies=[admin])
def cds_scan_progress(eid: str):
    s = cds.importer.scan
    return s if s.get("id") == eid else {}


@app.post("/api/cds/entry/{eid}/scan", dependencies=[admin])
async def cds_scan_case(eid: str, request: Request):
    data = await _picture(request, 25 << 20)
    return await run_in_threadpool(_cd, cds.importer.scan_case, eid, data)


@app.post("/api/cds/copy/on", dependencies=[panel])
def cds_copy_on():
    return _cd(cds.importer.copy_on)


@app.post("/api/cds/copy", dependencies=[admin])
def cds_copy(body: dict):
    return _cd(cds.importer.copy_again, bool(body.get("everything")), str(body.get("replace", "")))


@app.post("/api/test/smb", dependencies=[admin])
def test_smb():
    from . import smbcopy
    return smbcopy.test(config.data["smb"], cds.importer.copy_folders())


# Auth --------------------------------------------------------------------
@app.get("/api/auth/status")
async def auth_status(request: Request):
    return {"has_password": auth.has_password(),
            "logged_in": auth.valid_session(request.cookies.get(auth.COOKIE))}


def _login_response() -> Response:
    r = JSONResponse({"ok": True})
    r.set_cookie(auth.COOKIE, auth.make_session(), max_age=auth.SESSION_SECONDS,
                 httponly=True, samesite="strict")
    return r


@app.post("/api/auth/setup")
async def auth_setup(body: dict):
    if auth.has_password():
        raise HTTPException(409, "Password already set")
    auth.set_password(str(body.get("password", "")))
    return _login_response()


@app.post("/api/auth/login")
async def auth_login(body: dict):
    await asyncio.sleep(0.5)  # slow down guessing
    if not auth.check_password(str(body.get("password", ""))):
        raise HTTPException(401, "Wrong password")
    return _login_response()


@app.post("/api/auth/logout")
async def auth_logout():
    r = JSONResponse({"ok": True})
    r.delete_cookie(auth.COOKIE)
    return r


@app.post("/api/auth/password", dependencies=[admin])
async def auth_change(body: dict):
    if not auth.check_password(str(body.get("current", ""))):
        raise HTTPException(401, "Current password is wrong")
    auth.set_password(str(body.get("new", "")))
    return {"ok": True}


# Admin -------------------------------------------------------------------
async def _apply(new: dict) -> None:
    old_disp = dict(config.data["display"])
    config.update(new)
    ha_login.reset()
    bridge.restart()
    asyncio.create_task(weather.refresh_now())
    await run_in_threadpool(cds.importer.push)
    cds.importer.wake_copy.set()
    await hub.config_changed()
    d = config.data["display"]
    if (d["rotation"], d["output"]) != (old_disp["rotation"], old_disp["output"]):
        await actions.restart_kiosk()


@app.get("/api/config", dependencies=[admin])
async def get_config():
    return config.public()


@app.put("/api/config", dependencies=[admin])
async def put_config(body: dict):
    ids = [a.get("id") for a in body.get("apps", [])]
    if len(ids) != len(set(ids)) or RESERVED_PAGES & set(ids) or not all(ids):
        raise HTTPException(400, "Every app needs a unique id ('home', 'settings' and 'cds' are reserved)")
    for kind, label in (("printer", "printer"), ("homeassistant", "Home Assistant")):
        if sum(1 for a in body.get("apps", []) if a.get("type") == kind) > 1:
            raise HTTPException(400, f"Only one app can be the {label}")
    await _apply(body)
    return {"ok": True}


@app.get("/api/backup", dependencies=[admin])
async def backup():
    pid = config.data["panel"]["id"]
    return Response(json.dumps(config.full_export(), indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="dashboard-{pid}.json"'})


@app.post("/api/restore", dependencies=[admin])
async def restore(body: dict):
    if "apps" not in body or "display" not in body:
        raise HTTPException(400, "That file doesn't look like a dashboard backup")
    await _apply(body)
    return {"ok": True}


async def _latest_version() -> str | None:
    # Ask git on the Pi (exact and uncached); fall back to GitHub's raw file server.
    r = await hostctl.call("app_latest", timeout=40)
    if r.get("ok") and r.get("version"):
        return r["version"]
    u = config.data["updates"]
    url = f"https://raw.githubusercontent.com/{u['repo']}/{u['branch']}/VERSION"
    try:
        async with httpx.AsyncClient(timeout=4) as c:
            r = await c.get(url)
        return r.text.strip() if r.status_code == 200 else None
    except Exception:
        return None


@app.get("/api/status", dependencies=[admin])
async def status():
    host = await hostctl.call("ping", timeout=2)
    try:
        async with httpx.AsyncClient(timeout=2) as c:
            cdp_ok = (await c.get(cdp.CDP + "/json/version")).status_code == 200
    except Exception:
        cdp_ok = False
    return {"version": VERSION, "latest": await _latest_version(),
            "host_helper": host.get("ok", False), "host": host.get("info", {}),
            "kiosk_browser": cdp_ok, "launchers_connected": len(hub.clients),
            "state": hub.state, "mqtt": bridge.client is not None, "ha_login": ha_login.status}


@app.get("/api/screenshot", dependencies=[admin])
async def screenshot():
    try:
        return Response(await cdp.screenshot(), media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})
    except Exception as e:
        raise HTTPException(503, f"Screenshot unavailable: {e}")


@app.post("/api/system/{action}", dependencies=[panel])
async def system(action: str):
    if action == "reload":
        await hub.reload()
        return {"ok": True}
    if action == "hard_reload":
        try:
            await cdp.hard_reload()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    fns = {"restart_kiosk": actions.restart_kiosk, "reboot": actions.reboot,
           "update": actions.update}
    if action not in fns:
        raise HTTPException(404)
    return await fns[action]()


# Updates (portal and the on-screen Settings page) --------------------------
@app.get("/api/panel/info", dependencies=[panel])
async def panel_info():
    host = await hostctl.call("ping", timeout=3)
    info = host.get("info", {})
    ip = (info.get("ips") or [""])[0]
    return {"version": VERSION, "host_helper": host.get("ok", False), "host": info,
            "portal": f"http://{ip}:8080/admin" if ip else ""}


@app.get("/api/updates", dependencies=[panel])
async def updates_status():
    job = await hostctl.call("job_status", timeout=3)
    os_last = await hostctl.call("os_last", timeout=3)
    return {"version": VERSION, "latest": await _latest_version(),
            "job": job.get("job"), "host_helper": job.get("ok", False),
            "os": os_last.get("result"), "reboot_required": os_last.get("reboot_required", False)}


@app.post("/api/updates/app/check", dependencies=[panel])
async def updates_app_check():
    return await hostctl.call("app_check", timeout=70)


@app.post("/api/updates/app", dependencies=[panel])
async def updates_app(body: dict):
    return await actions.update(bool(body.get("force")))


@app.post("/api/updates/os/check", dependencies=[panel])
async def updates_os_check():
    return await actions.os_check()


@app.post("/api/updates/os/install", dependencies=[panel])
async def updates_os_install(body: dict):
    return await actions.os_update(bool(body.get("reboot")))


@app.post("/api/alert", dependencies=[admin])
async def alert(body: dict):
    await hub.alert(body.get("title", "Test alert"), body.get("message", ""),
                    body.get("level", "info"), int(body.get("timeout", 0)))
    return {"ok": True}


@app.get("/api/health", dependencies=[admin])
async def app_health():
    return health.details


@app.post("/api/health/test", dependencies=[admin])
async def app_health_test(body: dict):
    """Check one URL right now (works for unsaved edits in the Apps tab)."""
    async with health.client() as c:
        return await health.check_url(c, str(body.get("url", "")).strip())


@app.post("/api/test/weather", dependencies=[admin])
async def test_weather():
    return await weather.fetch()


@app.post("/api/test/homeassistant", dependencies=[admin])
async def test_ha():
    return await homeassistant.test()
