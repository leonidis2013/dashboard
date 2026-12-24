#!/usr/bin/env python3
"""dashboard-hostd: small root helper on the Pi for things a container shouldn't do itself.

- watches touch/input devices so the panel knows how long it's been idle
- turns the screen on/off (wlopm, or a custom command from the portal)
- reboots, restarts the kiosk browser, and updates the app from GitHub

Listens on a unix socket shared with the dashboard container. Standard library only.
"""
import glob
import hashlib
import json
import os
import pwd
import select
import socket
import subprocess
import sys
import threading
import time

SOCKET = os.environ.get("DASHBOARD_HOST_SOCKET", "/run/dashboard/host.sock")
KIOSK_USER = os.environ.get("DASHBOARD_KIOSK_USER", "panel")
INSTALL_DIR = os.environ.get("DASHBOARD_DIR", "/opt/dashboard")
BRANCH = os.environ.get("DASHBOARD_BRANCH", "main")
REMOTE = f"origin/{BRANCH}"

last_input = time.monotonic()


# Input watching -------------------------------------------------------------
EV_KEY, EV_REL, EV_ABS = 1, 2, 3


def _is_user_input(path):
    """True for devices a person touches (touchscreen, mouse, keyboard).

    The Pi's HDMI ports also show up as input devices: "vc4-hdmi-N" (CEC remote keys)
    and "vc4-hdmi-N HDMI Jack" (plug/unplug switch). A monitor that drops and restores
    its link when the screen is turned off sends events there; counting those as touches
    woke the screen right after it went off, so they are ignored.
    """
    sysdir = f"/sys/class/input/{os.path.basename(path)}/device"
    name = read(f"{sysdir}/name")
    if name.startswith("vc4-hdmi") or "HDMI" in name:
        return False
    try:
        ev = int(read(f"{sysdir}/capabilities/ev", "0") or "0", 16)
    except ValueError:
        return True  # can't tell: keep the old behaviour
    return bool(ev & ((1 << EV_KEY) | (1 << EV_REL) | (1 << EV_ABS)))


def input_watcher():
    global last_input
    fds = {}
    next_scan = 0.0
    while True:
        now = time.monotonic()
        if now >= next_scan:
            for path in glob.glob("/dev/input/event*"):
                if path not in fds.values() and _is_user_input(path):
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
            "load": read("/proc/loadavg").split()[:3],
            "ips": _ips()}


def _ips():
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=3).stdout
        return [i for i in out.split() if ":" not in i]  # IPv4 first/only
    except (OSError, subprocess.TimeoutExpired):
        return []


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
    if cmd in ("update", "job_start"):
        name = "app_update" if cmd == "update" else req.get("name")
        return start_job(name, req.get("args") or {})
    if cmd == "job_status":
        return {"ok": True, "job": job_status()}
    if cmd == "app_check":
        _latest_cache["res"] = None
        return app_check()
    if cmd == "app_latest":
        return app_latest()
    if cmd == "os_last":
        return {"ok": True, "result": os_last(),
                "reboot_required": os.path.exists("/run/reboot-required") or os.path.exists(REBOOT_MARK)}
    return {"ok": False, "error": f"unknown command {cmd!r}"}


# Jobs (updates) ---------------------------------------------------------------
# Each job runs in its own transient systemd unit, so it survives restarts of this
# helper and of the container it is updating. Progress goes to a small JSON file.
JOB_FILE = os.path.join(os.path.dirname(SOCKET), "job.json")
JOBS = {
    "app_update": ["Check GitHub", "Download", "Rebuild app", "Restart app", "Update system files", "Finish"],
    "os_check": ["Refresh package lists", "List updates"],
    "os_update": ["Refresh package lists", "Install updates", "Clean up", "Refresh app base image", "Finish"],
}
REBOOT_PKGS = ("raspberrypi-kernel", "linux-image", "raspi-firmware", "raspberrypi-bootloader",
               "rpi-eeprom", "libc6", "systemd", "firmware-", "linux-firmware")
# What the kiosk is running from: the browser, its compositor and the graphics libraries.
KIOSK_PKGS = ("chromium", "rpi-chromium", "cage", "libwlroots", "mesa-", "libgl1-mesa", "libglx-mesa",
              "libegl-mesa", "libgbm", "libdrm", "libwayland")
KIOSK_UNIT = "dashboard-kiosk.service"
APT_ENV = {"DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_MODE": "a"}


def _write_job(d):
    tmp = JOB_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f)
    os.replace(tmp, JOB_FILE)


def _read_job():
    try:
        with open(JOB_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def job_status():
    j = _read_job()
    if not j:
        return None
    if j.get("state") == "running" and not _alive(j.get("pid")) and time.time() - j.get("started", 0) > 10:
        j["state"] = "failed"
        j["message"] = "The job stopped unexpectedly"
    try:
        with open(j["log"], errors="replace") as f:
            j["log_tail"] = f.readlines()[-40:]
    except (OSError, KeyError):
        j["log_tail"] = []
    return j


def start_job(name, args):
    if name not in JOBS:
        return {"ok": False, "error": f"unknown job {name!r}"}
    cur = job_status()
    if cur and cur.get("state") in ("starting", "running"):
        return {"ok": False, "error": f"{cur['name']} is already running"}
    log = f"/var/log/dashboard-{name.replace('_', '-')}.log"
    _write_job({"name": name, "state": "starting", "steps": JOBS[name], "step": 0,
                "started": time.time(), "log": log, "args": args})
    unit = f"dashboard-job-{int(time.time())}"
    p = subprocess.run(["systemd-run", f"--unit={unit}", "--collect", "--quiet",
                        sys.executable, os.path.abspath(__file__), "job", name, json.dumps(args)],
                       capture_output=True, text=True)
    if p.returncode != 0:
        _write_job({"name": name, "state": "failed", "steps": JOBS[name], "step": 0,
                    "started": time.time(), "log": log, "message": p.stderr.strip()})
        return {"ok": False, "error": p.stderr.strip() or "could not start job"}
    return {"ok": True}


def _git(*a):
    return subprocess.run(["git", "-C", INSTALL_DIR, *a], capture_output=True, text=True, timeout=60)


_latest_cache = {"t": 0.0, "res": None}


def app_latest():
    """Version on GitHub, read through git itself (no CDN cache; works for private repos)."""
    if _latest_cache["res"] and time.time() - _latest_cache["t"] < 120:
        return _latest_cache["res"]
    f = _git("fetch", "--quiet", "origin", BRANCH)
    if f.returncode != 0:
        return {"ok": False, "error": (f.stderr or "git fetch failed").strip()[-300:]}
    v = _git("show", f"{REMOTE}:VERSION")
    behind = _git("rev-list", "--count", f"HEAD..{REMOTE}").stdout.strip()
    res = {"ok": v.returncode == 0, "version": v.stdout.strip(),
           "behind": int(behind) if behind.isdigit() else 0}
    _latest_cache.update(t=time.time(), res=res)
    return res


def app_check():
    f = _git("fetch", "--quiet", "origin", BRANCH)
    if f.returncode != 0:
        return {"ok": False, "error": (f.stderr or "git fetch failed").strip()[-300:]}
    behind = _git("log", "--format=%h %s", f"HEAD..{REMOTE}").stdout.strip().splitlines()
    return {"ok": True, "behind": len(behind), "changes": behind[:30]}


class Job:
    def __init__(self, name, args):
        self.state = {"name": name, "state": "running", "steps": JOBS[name], "step": 0,
                      "started": time.time(), "pid": os.getpid(), "args": args,
                      "log": f"/var/log/dashboard-{name.replace('_', '-')}.log"}
        self.logf = open(self.state["log"], "w")
        self.save()

    def save(self):
        _write_job(self.state)

    def step(self, i):
        self.state["step"] = i
        self.log(f"\n=== {JOBS[self.state['name']][i]} ===")
        self.save()

    def log(self, text):
        self.logf.write(text.rstrip("\n") + "\n")
        self.logf.flush()

    def run(self, argv, cwd=None, env=None, check=True):
        self.log("$ " + " ".join(argv))
        p = subprocess.run(argv, cwd=cwd, env={**os.environ, **(env or {})},
                           stdout=self.logf, stderr=subprocess.STDOUT, text=True)
        if check and p.returncode != 0:
            raise RuntimeError(f"'{' '.join(argv[:3])}' failed (exit {p.returncode})")
        return p.returncode

    def finish(self, message, **extra):
        self.state.update(state="done", step=len(JOBS[self.state["name"]]), message=message,
                          finished=time.time(), **extra)
        self.log("\n" + message)
        self.save()

    def fail(self, message):
        self.state.update(state="failed", message=message, finished=time.time())
        self.log("\nFAILED: " + message)
        self.save()


def _sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


HOST_FILES = [  # (repo path, installed path, mode)
    ("host/dashboard-hostd.py", "/usr/local/bin/dashboard-hostd", 0o755),
    ("kiosk/start-kiosk.sh", "/usr/local/bin/dashboard-start-kiosk", 0o755),
    ("systemd/dashboard-hostd.service", "/etc/systemd/system/dashboard-hostd.service", 0o644),
    ("systemd/dashboard-kiosk.service", "/etc/systemd/system/dashboard-kiosk.service", 0o644),
]


def job_app_update(job, args):
    d = INSTALL_DIR
    job.step(0)
    job.run(["git", "-C", d, "fetch", "origin", BRANCH])
    local = _git("rev-parse", "HEAD").stdout.strip()
    remote = _git("rev-parse", REMOTE).stdout.strip()
    if local == remote and not args.get("force"):
        return job.finish("Already up to date")
    job.step(1)
    # Make the install folder an exact copy of GitHub's main branch. This never gets
    # stuck on git's branch/merge rules (settings live in the Docker volume, not here).
    job.run(["git", "-C", d, "checkout", "-f", "-B", BRANCH, REMOTE])
    job.run(["git", "-C", d, "branch", f"--set-upstream-to={REMOTE}", BRANCH], check=False)
    job.step(2)
    job.run(["docker", "compose", "build"], cwd=d)
    job.step(3)
    job.run(["docker", "compose", "up", "-d"], cwd=d)
    job.step(4)
    changed = []
    for src, dst, mode in HOST_FILES:
        src = os.path.join(d, src)
        if _sha(src) != _sha(dst):
            job.run(["install", "-m", oct(mode)[2:], src, dst])
            changed.append(os.path.basename(dst))
    if any(c.endswith(".service") for c in changed):
        job.run(["systemctl", "daemon-reload"])
    job.step(5)
    version = open(os.path.join(d, "VERSION")).read().strip()
    if {"dashboard-start-kiosk", "dashboard-kiosk.service"} & set(changed):
        job.run(["systemctl", "restart", "dashboard-kiosk.service"], check=False)
    _latest_cache["res"] = None
    job.finish(f"Updated to v{version}", version=version, changed=changed)
    if {"dashboard-hostd", "dashboard-hostd.service"} & set(changed):
        subprocess.run(["systemctl", "restart", "dashboard-hostd.service"])


def _upgradable():
    out = subprocess.run(["apt", "list", "--upgradable"], capture_output=True, text=True).stdout
    return [line.split("/")[0] for line in out.splitlines() if "/" in line]


OS_CHECK_FILE = "/var/lib/dashboard/os_check.json"


REBOOT_MARK = os.path.join(os.path.dirname(SOCKET), "reboot-needed")


def refresh_os_count():
    """At start-up (e.g. after a reboot) recount waiting updates from apt's local lists,
    so the number shown is never left over from before an update."""
    last = os_last()
    if not last:
        return
    left = _upgradable()
    last.update(packages=left[:300], count=len(left),
                reboot_likely=any(p.startswith(REBOOT_PKGS) for p in left))
    _save_os_check(last)


def _save_os_check(result):
    os.makedirs(os.path.dirname(OS_CHECK_FILE), exist_ok=True)
    with open(OS_CHECK_FILE, "w") as f:
        json.dump(result, f)


def os_last():
    try:
        with open(OS_CHECK_FILE) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    d.pop("reboot_required", None)  # older versions stored it here; it now lives in /run
    return d


def job_os_check(job, args):
    job.step(0)
    job.run(["apt-get", "update"], env=APT_ENV)
    job.step(1)
    pkgs = _upgradable()
    reboot = any(p.startswith(REBOOT_PKGS) for p in pkgs)
    job.log("\n".join(pkgs) or "No updates")
    result = {"packages": pkgs[:300], "count": len(pkgs), "reboot_likely": reboot, "checked": time.time()}
    _save_os_check(result)
    job.finish(f"{len(pkgs)} update(s) available" if pkgs else "System is up to date", **result)


def job_os_update(job, args):
    job.step(0)
    job.run(["apt-get", "update"], env=APT_ENV)
    pkgs = _upgradable()
    job.step(1)
    upgrade = ["apt-get", "-y", "-o", "Dpkg::Options::=--force-confdef",
               "-o", "Dpkg::Options::=--force-confold", "full-upgrade"]
    # Replacing Chromium's files while it runs can leave the panel on a white screen, so the
    # kiosk is closed for that part. Downloading first keeps the time without a picture short.
    closed = False
    if any(p.startswith(KIOSK_PKGS) for p in pkgs):
        job.run(upgrade + ["--download-only"], env=APT_ENV)
        if subprocess.run(["systemctl", "is-active", "--quiet", KIOSK_UNIT]).returncode == 0:
            job.log("Closing the dashboard on the panel while its browser is updated")
            closed = True
    try:
        if closed:
            job.run(["systemctl", "stop", KIOSK_UNIT])
        job.run(upgrade, env=APT_ENV)
    finally:  # also when the update fails: never leave the panel without a picture
        if closed:
            job.run(["systemctl", "start", KIOSK_UNIT], check=False)
    job.step(2)
    job.run(["apt-get", "-y", "autoremove", "--purge"], env=APT_ENV, check=False)
    job.run(["apt-get", "clean"], check=False)
    job.step(3)
    job.run(["docker", "compose", "build", "--pull"], cwd=INSTALL_DIR, check=False)
    job.run(["docker", "compose", "up", "-d"], cwd=INSTALL_DIR, check=False)
    job.run(["docker", "image", "prune", "-f"], check=False)
    job.step(4)
    reboot = os.path.exists("/run/reboot-required") or any(p.startswith(REBOOT_PKGS) for p in pkgs)
    # Save what is still waiting (usually nothing; held-back packages stay listed) BEFORE any
    # reboot, so the count on screen is right when the panel comes back.
    left = _upgradable()
    _save_os_check({"packages": left[:300], "count": len(left),
                    "reboot_likely": any(p.startswith(REBOOT_PKGS) for p in left), "checked": time.time()})
    done = f"Installed {len(pkgs) - len(left)} update(s)" + (f", {len(left)} held back" if left else "")
    if reboot and args.get("reboot"):
        job.finish(done + ". Rebooting…", count=len(pkgs), reboot_required=True)
        subprocess.run(["systemctl", "reboot"])
        return
    if reboot:
        # /run is cleared by the next reboot, so this flag can never outlive it.
        open(REBOOT_MARK, "w").close()
    elif not closed:  # updated libraries take effect without a full reboot
        job.run(["systemctl", "restart", KIOSK_UNIT], check=False)
    job.finish(done + (" — reboot needed" if reboot else ""), count=len(pkgs), reboot_required=reboot)


def run_job(name, args):
    job = Job(name, args)
    try:
        {"app_update": job_app_update, "os_check": job_os_check, "os_update": job_os_update}[name](job, args)
    except Exception as e:
        job.fail(str(e))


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
    threading.Thread(target=refresh_os_count, daemon=True).start()
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=serve_client, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "job":
        run_job(sys.argv[2], json.loads(sys.argv[3]) if len(sys.argv) > 3 else {})
    else:
        main()
