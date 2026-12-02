"""Publishes the panel to Home Assistant as an MQTT device (auto-discovery)."""
from __future__ import annotations

import asyncio
import json
import logging

import paho.mqtt.client as mqtt

from .config import config
from .hub import hub, loop_ref

log = logging.getLogger("dashboard.mqtt")


class Bridge:
    def __init__(self) -> None:
        self.client: mqtt.Client | None = None
        hub.listeners.append(self._on_state)

    # helpers -------------------------------------------------------------
    @property
    def pid(self) -> str:
        return config.data["panel"]["id"]

    def t(self, suffix: str) -> str:
        return f"dashboard/{self.pid}/{suffix}"

    def _run(self, coro) -> None:
        loop = loop_ref.get("main")
        if loop:
            asyncio.run_coroutine_threadsafe(coro, loop)

    def page_options(self) -> list[str]:
        native = ["printer"] if config.data["moonraker"]["enabled"] and \
            config.data["moonraker"].get("printer_page", True) else []
        return ["home"] + native + [a["id"] for a in config.data["apps"]]

    # lifecycle -----------------------------------------------------------
    def restart(self) -> None:
        self.stop()
        m = config.data["mqtt"]
        if not m["enabled"]:
            return
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"dashboard-{self.pid}")
        if m["username"]:
            c.username_pw_set(m["username"], m["password"])
        c.will_set(self.t("availability"), "offline", retain=True)
        c.on_connect = self._on_connect
        c.on_message = self._on_message
        c.reconnect_delay_set(2, 60)
        try:
            c.connect_async(m["host"], int(m["port"]), keepalive=30)
            c.loop_start()
            self.client = c
        except Exception as e:
            log.warning("MQTT connect failed: %s", e)

    def stop(self) -> None:
        if self.client:
            try:
                self.client.publish(self.t("availability"), "offline", retain=True)
                self.client.loop_stop()
                self.client.disconnect()
            except Exception:
                pass
            self.client = None

    # MQTT callbacks ------------------------------------------------------
    def _on_connect(self, c, _userdata, _flags, rc, _props=None) -> None:
        if rc != 0:
            return
        self._discovery(c)
        c.publish(self.t("availability"), "online", retain=True)
        for s in ("page/set", "screen/set", "reload", "reboot", "alert"):
            c.subscribe(self.t(s))
        self._on_state("page", hub.state["page"])
        self._on_state("screen_on", hub.state["screen_on"])

    def _discovery(self, c) -> None:
        pre = config.data["mqtt"]["discovery_prefix"]
        name = config.data["panel"]["name"]
        dev = {"identifiers": [f"dashboard_{self.pid}"], "name": name,
               "manufacturer": "leonidis2013", "model": "dashboard touch panel"}
        common = {"availability_topic": self.t("availability"), "device": dev}
        ents = {
            ("select", "page"): {"name": "Page", "icon": "mdi:monitor-dashboard",
                                 "command_topic": self.t("page/set"),
                                 "state_topic": self.t("page/state"),
                                 "options": self.page_options()},
            ("switch", "screen"): {"name": "Screen", "icon": "mdi:monitor",
                                   "command_topic": self.t("screen/set"),
                                   "state_topic": self.t("screen/state")},
            ("button", "reload"): {"name": "Reload", "icon": "mdi:refresh",
                                   "command_topic": self.t("reload")},
            ("button", "reboot"): {"name": "Reboot", "icon": "mdi:restart",
                                   "device_class": "restart", "command_topic": self.t("reboot")},
        }
        for (comp, oid), payload in ents.items():
            payload.update(common)
            payload["unique_id"] = f"dashboard_{self.pid}_{oid}"
            c.publish(f"{pre}/{comp}/dashboard_{self.pid}/{oid}/config",
                      json.dumps(payload), retain=True)

    def _on_message(self, _c, _userdata, msg) -> None:
        from . import actions  # late import avoids a cycle
        payload = msg.payload.decode(errors="ignore").strip()
        topic = msg.topic
        if topic == self.t("page/set") and payload in self.page_options():
            self._run(hub.go(payload))
        elif topic == self.t("screen/set"):
            self._run(actions.screen(payload.upper() == "ON"))
        elif topic == self.t("reload"):
            self._run(hub.reload())
        elif topic == self.t("reboot"):
            self._run(actions.reboot())
        elif topic == self.t("alert"):
            try:
                a = json.loads(payload)
            except ValueError:
                a = {"title": payload}
            self._run(hub.alert(a.get("title", "Alert"), a.get("message", ""),
                                a.get("level", "info"), int(a.get("timeout", 0))))

    def _on_state(self, key, value) -> None:
        if not self.client:
            return
        if key == "page":
            self.client.publish(self.t("page/state"), value, retain=True)
        elif key == "screen_on":
            self.client.publish(self.t("screen/state"), "ON" if value else "OFF", retain=True)


bridge = Bridge()
