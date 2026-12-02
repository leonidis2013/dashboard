#!/usr/bin/env python3
"""dashboard-hostd: small root helper on the Pi for things a container shouldn't do itself.

- watches touch/input devices so the panel knows how long it's been idle
- turns the screen on/off (wlopm, or a custom command from the portal)
- reboots, restarts the kiosk browser, and updates the app from GitHub

Listens on a unix socket shared with the dashboard container. Standard library only.
"""
import glob
import json
import os
import pwd
import select
import shlex
import socket
import subprocess
import threading
import time

SOCKET = os.environ.get("DASHBOARD_HOST_SOCKET", "/run/dashboard/host.sock")
KIOSK_USER = os.environ.get("DASHBOARD_KIOSK_USER", "panel")
INSTALL_DIR = os.environ.get("DASHBOARD_DIR", "/opt/dashboard")

last_input = time.monotonic()


# Input watching -------------------------------------------------------------
def input_watcher():
    global last_input
    fds = {}
    next_scan = 0.0
    while True:
        now = time.monotonic()
        if now >= next_scan:
            for path in glob.glob("/dev/input/event*"):
                if path not in fds.values():
                    try:
                        fds[os.open(path, os.O_RDONLY | os.O_NONBLOCK)] = path
                    except OSError:
                        pass
            next_scan = now + 10
        if not fds:
            time.sleep(1)
            continue
        ready, _, _ = select.select(list(fds), [], [], 1.0)
        for fd in ready:
            try:
                if os.read(fd, 4096):
                    last_input = time.monotonic()
            except OSError:
                os.close(fd)
                fds.pop(fd, None)


# Helpers ---------------------------------------------------------------------
def kiosk_env():
    try:
        pw = pwd.getpwnam(KIOSK_USER)
    except KeyError:
        return None, {}
    runtime = f"/run/user/{pw.pw_uid}"
    sockets = sorted(p for p in glob.glob(f"{runtime}/wayland-*") if not p.endswith(".lock"))
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": pw.pw_dir,
           "XDG_RUNTIME_DIR": runtime,
           "WAYLAND_DISPLAY": os.path.basename(sockets[0]) if sockets else "wayland-0"}
    return pw, env


def run_as_kiosk(argv, timeout=10):
    pw, env = kiosk_env()
    if not pw:
        return False, f"user {KIOSK_USER} not found"
    try:
        p = subprocess.run(["runuser", "-u", KIOSK_USER, "--", *argv], env=env,
                           capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, (p.stderr or p.stdout).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def info():
    temp = read("/sys/class/thermal/thermal_zone0/temp", "0")
    throttled = ""
    try:
        throttled = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True,
                                   text=True, timeout=3).stdout.strip().split("=")[-1]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {"hostname": socket.gethostname(),
            "model": read("/proc/device-tree/model").replace("\x00", ""),
            "uptime_seconds": int(float(read("/proc/uptime", "0 0").split()[0])),
            "cpu_temp_c": round(int(temp) / 1000, 1) if temp.isdigit() else None,
            "throttled": throttled,
            "load": read("/proc/loadavg").split()[:3]}


def spawn(cmd):
    subprocess.Popen(["/bin/sh", "-c", cmd], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# Commands --------------------------------------------------------------------
def handle(req):
    cmd = req.get("cmd")
    if cmd == "ping":
        return {"ok": True, "info": info()}
    if cmd == "idle":
        return {"ok": True, "idle_seconds": round(time.monotonic() - last_input, 1)}
    if cmd == "screen":
        on = bool(req.get("on"))
        custom = (req.get("command") or "").strip()
        if custom:
            ok, out = run_as_kiosk(["/bin/sh", "-c", custom])
        else:
            output = req.get("output") or "*"
            ok, out = run_as_kiosk(["wlopm", "--on" if on else "--off", output])
        return {"ok": ok, "detail": out}
    if cmd == "reboot":
        spawn("sleep 2; systemctl reboot")
        return {"ok": True}
    if cmd == "restart_kiosk":
        spawn("systemctl restart dashboard-kiosk.service")
        return {"ok": True}
    if cmd == "update":
        d = shlex.quote(INSTALL_DIR)
        spawn(f"cd {d} && git pull --ff-only >> /var/log/dashboard-update.log 2>&1 && "
              f"docker compose up -d --build >> /var/log/dashboard-update.log 2>&1 && "
              f"install -m 0755 {d}/host/dashboard-hostd.py /usr/local/bin/dashboard-hostd && "
              f"install -m 0755 {d}/kiosk/start-kiosk.sh /usr/local/bin/dashboard-start-kiosk && "
              f"systemctl restart dashboard-hostd.service")
        return {"ok": True, "detail": "update started; log in /var/log/dashboard-update.log"}
    return {"ok": False, "error": f"unknown command {cmd!r}"}


def serve_client(conn):
    with conn:
        try:
            data = b""
            while not data.endswith(b"\n"):
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            resp = handle(json.loads(data or b"{}"))
        except Exception as e:  # never let one bad request kill the helper
            resp = {"ok": False, "error": str(e)}
        conn.sendall((json.dumps(resp) + "\n").encode())


def main():
    os.makedirs(os.path.dirname(SOCKET), exist_ok=True)
    if os.path.exists(SOCKET):
        os.unlink(SOCKET)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCKET)
    os.chmod(SOCKET, 0o660)
    srv.listen(16)
    threading.Thread(target=input_watcher, daemon=True).start()
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=serve_client, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
