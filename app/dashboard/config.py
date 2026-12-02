"""Panel configuration: one JSON file in the dashboard-data named volume."""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

DATA_DIR = Path(os.environ.get("DASHBOARD_DATA", "/data"))
CONFIG_FILE = DATA_DIR / "config.json"
SECRET_KEYS = {("homeassistant", "token"), ("mqtt", "password")}
MASK = "********"

DEFAULTS: dict = {
    "panel": {"id": "panel1", "name": "Voron Panel"},
    "apps": [
        {"id": "fluidd", "name": "Fluidd", "icon": "cube",
         "url": "http://voron.local/", "keep_loaded": False},
        {"id": "ha", "name": "Home", "icon": "house",
         "url": "http://homeassistant.local:8123/lovelace/0?kiosk", "keep_loaded": True},
        {"id": "camera", "name": "Camera", "icon": "camera",
         "url": "http://voron.local/webcam/?action=stream", "keep_loaded": False},
    ],
    "tiles": [
        # {"entity_id": "sensor.outdoor_temperature", "label": "Outside", "type": "sensor"},
        # {"entity_id": "light.shop", "label": "Shop lights", "type": "toggle"},
    ],
    "display": {
        "home_page": "home",
        "idle_home_seconds": 300,
        "idle_screen_off_seconds": 900,
        "rotation": 0,
        "output": "",
        "screen_off_command": "",
        "screen_on_command": "",
        "night_off_start": "",
        "night_off_end": "",
    },
    "moonraker": {"enabled": True, "url": "http://voron.local:7125", "hold_to_confirm_ms": 1000,
                  "printer_page": True,
                  "presets": [
                      {"name": "PLA", "extruder": 215, "heater_bed": 60},
                      {"name": "PETG", "extruder": 240, "heater_bed": 80},
                      {"name": "ABS", "extruder": 255, "heater_bed": 105},
                      {"name": "ASA", "extruder": 260, "heater_bed": 105},
                  ]},
    "homeassistant": {"enabled": False, "url": "http://homeassistant.local:8123", "token": "",
                      "autologin": False},
    "mqtt": {"enabled": False, "host": "homeassistant.local", "port": 1883,
             "username": "", "password": "", "discovery_prefix": "homeassistant"},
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
        # 'printer' is now the built-in touch Printer page: move an old app with that id aside.
        for a in self.data["apps"]:
            if a.get("id") == "printer":
                a["id"] = "fluidd"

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
            "display": {k: self.data["display"][k] for k in ("home_page",)},
            "moonraker": {k: self.data["moonraker"][k] for k in
                          ("enabled", "hold_to_confirm_ms", "printer_page", "presets")},
        }

    def update(self, incoming: dict) -> None:
        """Replace config with incoming, keeping secrets that came back masked."""
        merged = _merge(DEFAULTS, incoming)
        for sec, key in SECRET_KEYS:
            if merged.get(sec, {}).get(key) == MASK:
                merged[sec][key] = self.data.get(sec, {}).get(key, "")
        self.data = merged
        self.save()

    def full_export(self) -> dict:
        return copy.deepcopy(self.data)


config = Config()
