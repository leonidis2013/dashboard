"""Panel configuration: one JSON file in the dashboard-data named volume."""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from urllib.parse import urlsplit

DATA_DIR = Path(os.environ.get("DASHBOARD_DATA", "/data"))
CONFIG_FILE = DATA_DIR / "config.json"
SECRET_KEYS = {("homeassistant", "token"), ("mqtt", "password"), ("smb", "password")}
RESERVED_PAGES = {"home", "settings", "cds"}  # built-in pages; apps can't use these ids
MASK = "********"

DEFAULTS: dict = {
    "panel": {"id": "panel1", "name": "Voron Panel"},
    # Each machine is entered once, as an app. type: "web" | "printer" | "homeassistant".
    # The printer app's address is also where Moonraker is reached; the Home Assistant
    # app's address is used for tiles and auto-login.
    "apps": [
        {"id": "printer", "name": "Printer", "icon": "printer", "type": "printer",
         "url": "http://voron.local/", "keep_loaded": False},
        {"id": "ha", "name": "HA", "icon": "house", "type": "homeassistant",
         "url": "http://homeassistant.local:8123/", "keep_loaded": True},
    ],
    "tiles": [
        # {"entity_id": "sensor.outdoor_temperature", "label": "Outside", "type": "sensor"},
        # {"entity_id": "light.shop", "label": "Shop lights", "type": "toggle"},
    ],
    "display": {
        "home_page": "home",
        "clock_24h": False,
        "keyboard": True,
        "idle_home_seconds": 300,
        "screensaver_seconds": 600,
        "idle_screen_off_seconds": 1800,
        "rotation": 0,
        "output": "",
        "screen_off_command": "",
        "screen_on_command": "",
        "night_off_start": "",
        "night_off_end": "",
    },
    "moonraker": {"hold_to_confirm_ms": 1000,
                  "printer_page": True,
                  "presets": [
                      {"name": "PLA", "extruder": 215, "heater_bed": 60},
                      {"name": "PETG", "extruder": 240, "heater_bed": 80},
                      {"name": "ABS", "extruder": 255, "heater_bed": 105},
                      {"name": "ASA", "extruder": 260, "heater_bed": 105},
                  ]},
    "homeassistant": {"token": "", "autologin": False},
    "weather": {"enabled": True, "source": "auto", "entity_id": "",
                "latitude": "", "longitude": "", "units": "F"},
    "mqtt": {"enabled": False, "host": "homeassistant.local", "port": 1883,
             "username": "", "password": "", "discovery_prefix": "homeassistant"},
    # CD import: rip discs in a USB CD drive, and copy finished albums to a shared folder.
    "cds": {"enabled": True, "auto_import": True, "verify": True, "confirm": True, "eject": True,
            "country": "US"},
    "smb": {"enabled": False, "server": "", "folder": "", "login": True,
            "username": "", "password": "", "keep_local": True},
    "updates": {"repo": "leonidis2013/dashboard", "branch": "main"},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        if CONFIG_FILE.exists():
            try:
                self.data = _merge(DEFAULTS, json.loads(CONFIG_FILE.read_text()))
            except (OSError, ValueError):
                pass
        self._migrate()

    def _migrate(self) -> None:
        """v1.6: printer / Home Assistant addresses now live only on their app."""
        # v1.13.1: the shared folder's address is now two settings, server and folder.
        old_smb = str(self.data["smb"].pop("address", "") or "").replace("/", "\\")
        parts = [p for p in old_smb.split("\\") if p and p.lower() != "smb:"]
        if parts and not self.data["smb"]["server"]:
            self.data["smb"].update(server=parts[0], folder="\\".join(parts[1:]))
        apps = self.data["apps"]
        old_mr = self.data["moonraker"].pop("url", None)
        self.data["moonraker"].pop("enabled", None)
        old_ha = self.data["homeassistant"].pop("url", None)
        self.data["homeassistant"].pop("enabled", None)
        if any("type" in a for a in apps):
            for a in apps:
                a.setdefault("type", "web")
            return
        mr_host = (urlsplit(old_mr).hostname or "") if old_mr else ""
        ha_host = (urlsplit(old_ha).hostname or "") if old_ha else ""
        for a in apps:
            a["type"] = "web"
        def pick(test):
            return next((a for a in apps if a["type"] == "web" and test(a)), None)
        pr = pick(lambda a: mr_host and urlsplit(a["url"]).hostname == mr_host) or \
            pick(lambda a: any(k in (a["id"] + a["name"] + a["url"]).lower()
                               for k in ("voron", "fluidd", "mainsail", "klipper", "printer")))
        if pr:
            pr["type"] = "printer"
        ha = pick(lambda a: ha_host and urlsplit(a["url"]).hostname == ha_host) or \
            pick(lambda a: urlsplit(a["url"]).port == 8123 or "homeassistant" in a["url"])
        if ha:
            ha["type"] = "homeassistant"
        if self.data != self._saved_copy():
            self.save()

    def _saved_copy(self) -> dict:
        try:
            return json.loads(CONFIG_FILE.read_text())
        except (OSError, ValueError):
            return {}

    # The single printer / Home Assistant app --------------------------------
    def app_of(self, kind: str) -> dict | None:
        return next((a for a in self.data["apps"] if a.get("type") == kind), None)

    def printer_url(self) -> str:
        a = self.app_of("printer")
        return a["url"] if a else ""

    def ha_url(self) -> str:
        a = self.app_of("homeassistant")
        if not a:
            return ""
        p = urlsplit(a["url"])
        return f"{p.scheme}://{p.netloc}"

    def save(self) -> None:
        with self._lock:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            tmp = CONFIG_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2))
            tmp.replace(CONFIG_FILE)

    def public(self) -> dict:
        """Config with secrets masked, for the admin portal."""
        d = copy.deepcopy(self.data)
        for sec, key in SECRET_KEYS:
            if d.get(sec, {}).get(key):
                d[sec][key] = MASK
        return d

    def launcher_view(self) -> dict:
        """What the on-screen launcher needs (no secrets, no integration details)."""
        return {
            "panel": self.data["panel"],
            "apps": self.data["apps"],
            "tiles": self.data["tiles"],
            "cds": {"enabled": self.data["cds"]["enabled"]},
            "display": {k: self.data["display"][k] for k in ("home_page", "clock_24h", "keyboard")},
            "moonraker": {"enabled": bool(self.app_of("printer")),
                          **{k: self.data["moonraker"][k] for k in
                             ("hold_to_confirm_ms", "printer_page", "presets")}},
        }

    def update(self, incoming: dict) -> None:
        """Replace config with incoming, keeping secrets that came back masked."""
        merged = _merge(DEFAULTS, incoming)
        for sec, key in SECRET_KEYS:
            if merged.get(sec, {}).get(key) == MASK:
                merged[sec][key] = self.data.get(sec, {}).get(key, "")
        self.data = merged
        self._migrate()  # also handles restoring an older backup
        self.save()

    def full_export(self) -> dict:
        return copy.deepcopy(self.data)


config = Config()
