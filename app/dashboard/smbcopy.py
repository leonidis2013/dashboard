"""Copies finished albums to a shared folder (SMB) on a NAS or computer.

Uses the smbprotocol library, so nothing has to be mounted and the container needs no
extra permissions.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path

import smbclient
import smbclient.path as smbpath

CHUNK = 1024 * 1024


class Conflict(Exception):
    """A different file with the same name is already on the share."""


def parse(server: str, folder: str) -> tuple[str, str]:
    r"""('192.168.1.20', 'music/CDs') -> ('192.168.1.20', '\\\\192.168.1.20\\music\\CDs')."""
    host = re.sub(r"^smb:", "", server.strip(), flags=re.I).strip("\\/ ")
    parts = [p.strip() for p in re.split(r"[\\/]+", folder) if p.strip()]
    if not host or re.search(r"[\\/@\s:]", host):
        raise ValueError("Enter just the server's IP address or name, such as 192.168.1.20")
    if not parts or ".." in parts:
        raise ValueError("Enter the shared folder, such as music/CDs (the share's name comes first)")
    return host, "\\\\" + "\\".join([host, *parts])


class Share:
    def __init__(self, cfg: dict) -> None:
        self.server, self.root = parse(cfg.get("server") or "", cfg.get("folder") or "")
        self.guest = not cfg.get("login", True)
        if self.guest:
            # Open share. Guests have no key to sign with, so signing is off for these only.
            # Some servers want an empty password, others only accept a made-up one.
            self.logins = [{"username": "guest", "password": p, "auth_protocol": "ntlm", "require_signing": False}
                           for p in ("", "guest")]
            return
        user = (cfg.get("username") or "").strip()
        if not user:
            raise ValueError("Enter the shared folder's username and password on the Passwords tab, "
                             "or turn off \u201cNeeds a username and password\u201d")
        self.logins = [{"username": user, "password": cfg.get("password") or ""}]

    def __enter__(self) -> "Share":
        for i, login in enumerate(self.logins, 1):
            try:
                smbclient.register_session(self.server, connection_timeout=15, **login)
                return self
            except Exception as e:
                self.__exit__()
                if i == len(self.logins) or not refused(e):
                    if self.guest and refused(e):
                        raise PermissionError("This server wants a username and password") from e
                    raise
        return self

    def __exit__(self, *_exc) -> None:
        # Start fresh next time, so a changed password or a restarted NAS can't leave a dead link.
        try:
            smbclient.reset_connection_cache(fail_on_error=False)
        except Exception:
            pass

    def _path(self, rel: str) -> str:
        return self.root + "\\" + rel.replace("/", "\\")

    def size(self, rel: str) -> int | None:
        p = self._path(rel)
        return smbclient.stat(p).st_size if smbpath.exists(p) else None

    def digest(self, rel: str, got=lambda n: None) -> str | None:
        """Read a file back from the share and return its SHA-256; None if it isn't there."""
        if self.size(rel) is None:
            return None
        h = hashlib.sha256()
        with smbclient.open_file(self._path(rel), mode="rb") as f:
            while chunk := f.read(CHUNK):
                h.update(chunk)
                got(len(chunk))
        return h.hexdigest()

    def get(self, rel: str, dst: Path, got=lambda n: None) -> str:
        """Fetch a file from the share; returns its SHA-256."""
        h = hashlib.sha256()
        with smbclient.open_file(self._path(rel), mode="rb") as i, dst.open("wb") as o:
            while chunk := i.read(CHUNK):
                h.update(chunk)
                o.write(chunk)
                got(len(chunk))
        return h.hexdigest()

    def put(self, src: Path, rel: str, replace: bool, sent=lambda n: None) -> None:
        """Copy one file under a temporary name, check its size, then give it its real name."""
        size = src.stat().st_size
        dst = self._path(rel)
        there = self.size(rel)
        if there not in (None, size) and not replace:
            raise Conflict(rel)
        smbclient.makedirs(dst.rsplit("\\", 1)[0], exist_ok=True)
        tmp = dst + ".part"
        with src.open("rb") as i, smbclient.open_file(tmp, mode="wb") as o:
            while chunk := i.read(CHUNK):
                o.write(chunk)
                sent(len(chunk))
        if smbclient.stat(tmp).st_size != size:
            raise OSError(f"{rel} didn't arrive complete")
        smbclient.replace(tmp, dst)

    def delete(self, rel: str) -> None:
        p = self._path(rel)
        if smbpath.exists(p):
            smbclient.remove(p)
        parent = p.rsplit("\\", 1)[0]
        while len(parent) > len(self.root):  # tidy up folders that are now empty
            try:
                if smbclient.listdir(parent):
                    break
                smbclient.rmdir(parent)
            except OSError:
                break
            parent = parent.rsplit("\\", 1)[0]


def test(cfg: dict) -> dict:
    """Connect, write a small file and remove it again."""
    try:
        with Share(cfg) as s:
            smbclient.makedirs(s.root, exist_ok=True) if len(s.root.split("\\")) > 4 else None
            p = f"{s.root}\\.dashboard-test-{uuid.uuid4().hex[:8]}"
            with smbclient.open_file(p, mode="wb") as f:
                f.write(b"test")
            smbclient.remove(p)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": friendly(e)}


def refused(e: Exception) -> bool:
    low = f"{type(e).__name__} {e}".lower()
    return any(k in low for k in ("logon_failure", "logon failure", "logonfailure", "authenticat", "spnego",
                                  "account_disabled", "account_restriction", "logon_type"))


def friendly(e: Exception) -> str:
    s = str(e)
    low = s.lower()
    if isinstance(e, ValueError) or s.startswith("This server wants"):
        return s
    if refused(e):
        return "The username or password was refused"
    if "bad_network_name" in low:
        return "There's no share with that name on the server"
    if "access_denied" in low or "access is denied" in low:
        return "That user isn't allowed to write there"
    if "disk_full" in low:
        return "The shared folder is full"
    if any(k in low for k in ("failed to connect", "timed out", "refused", "not known", "unreachable")):
        return "Can't reach the server"
    return s[:200] or type(e).__name__
