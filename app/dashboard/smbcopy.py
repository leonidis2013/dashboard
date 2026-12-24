"""Copies finished albums to a shared folder (SMB) on a NAS or computer.

Uses the smbprotocol library, so nothing has to be mounted and the container needs no
extra permissions.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path

import smbclient
import smbclient.path as smbpath

CHUNK = 1024 * 1024


class Conflict(Exception):
    """A different file with the same name is already on the share."""


def parse(address: str) -> tuple[str, str]:
    r"""'\\nas\music\CDs' or 'smb://nas/music/CDs' -> ('nas', '\\\\nas\\music\\CDs')."""
    s = re.sub(r"^smb:", "", address.strip(), flags=re.I).replace("/", "\\").strip("\\")
    parts = [p for p in s.split("\\") if p]
    if len(parts) < 2 or ".." in parts or "@" in parts[0]:
        raise ValueError(r"Enter the folder as \\server\share\folder")
    return parts[0], "\\\\" + "\\".join(parts)


class Share:
    def __init__(self, cfg: dict) -> None:
        self.server, self.root = parse(cfg.get("address") or "")
        user = (cfg.get("username") or "").strip()
        if not user:
            raise ValueError("Enter the shared folder's username and password on the Passwords tab")
        self.auth = {"username": user, "password": cfg.get("password") or ""}

    def __enter__(self) -> "Share":
        smbclient.register_session(self.server, connection_timeout=15, **self.auth)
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

    def put(self, src: Path, rel: str, replace: bool) -> None:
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


def friendly(e: Exception) -> str:
    s = str(e)
    low = s.lower()
    if isinstance(e, ValueError):
        return s
    if "logon_failure" in low or "logon failure" in low or "authenticat" in low or "spnego" in low:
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
