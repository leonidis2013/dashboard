"""Copies finished albums to a shared folder (SMB) on a NAS or computer.

Uses the smbprotocol library, so nothing has to be mounted and the container needs no
extra permissions.
"""
from __future__ import annotations

import hashlib
import re
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import smbclient
import smbclient.path as smbpath

CHUNK = 1024 * 1024


class Conflict(Exception):
    """A different file with the same name is already on the share."""


class Denied(Exception):
    """The server refused one step; says which, and where."""


def denied(e: BaseException) -> bool:
    low = str(e).lower()
    return isinstance(e, PermissionError) or "c0000022" in low or "access_denied" in low or "access is denied" in low \
        or "permission denied" in low


def in_use(e: BaseException) -> bool:
    low = str(e).lower()
    return "c0000043" in low or "sharing_violation" in low or "being used by another" in low


@contextmanager
def step(what: str):
    """Name the step, so "permission denied" says what exactly was refused."""
    try:
        yield
    except Denied:
        raise
    except Exception as e:
        if in_use(e):
            raise Denied(f"Couldn't {what}: another program has the file open") from e
        if denied(e):
            raise Denied(f"The server refused to {what}") from e
        raise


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
        # Connections of its own: pressing Test must not cut off a copy that is running.
        self.link = {"connection_cache": {}}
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
                smbclient.register_session(self.server, connection_timeout=15, **login, **self.link)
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
            smbclient.reset_connection_cache(fail_on_error=False, **self.link)
        except Exception:
            pass

    def _path(self, rel: str) -> str:
        return self.root + "\\" + rel.replace("/", "\\")

    def size(self, rel: str) -> int | None:
        p = self._path(rel)
        with step(f"look in {parent(rel)}"):
            return smbclient.stat(p, **self.link).st_size if smbpath.exists(p, **self.link) else None

    def _read(self, rel: str):
        # Others (a music app, say) may have the file open too.
        return smbclient.open_file(self._path(rel), mode="rb", share_access="rwd", **self.link)

    def digest(self, rel: str, got=lambda n: None) -> str | None:
        """Read a file back from the share and return its SHA-256; None if it isn't there."""
        if self.size(rel) is None:
            return None
        h = hashlib.sha256()
        with step(f"read {rel}"), self._read(rel) as f:
            while chunk := f.read(CHUNK):
                h.update(chunk)
                got(len(chunk))
        return h.hexdigest()

    def get(self, rel: str, dst: Path, got=lambda n: None) -> str:
        """Fetch a file from the share; returns its SHA-256."""
        h = hashlib.sha256()
        with step(f"read {rel}"), self._read(rel) as i, dst.open("wb") as o:
            while chunk := i.read(CHUNK):
                h.update(chunk)
                o.write(chunk)
                got(len(chunk))
        return h.hexdigest()

    def put(self, src: Path, rel: str, replace: bool, sent=lambda n: None) -> None:
        """Copy one file under a temporary name, check its size, then give it its real name."""
        size = src.stat().st_size
        there = self.size(rel)
        if there not in (None, size) and not replace:
            raise Conflict(rel)
        folder, tmp = parent(rel), rel + ".part"
        self.make(folder)
        with step(f"create a file in {folder}"), src.open("rb") as i, \
                smbclient.open_file(self._path(tmp), mode="wb", **self.link) as o:
            while chunk := i.read(CHUNK):
                o.write(chunk)
                sent(len(chunk))
        if self.size(tmp) != size:
            raise OSError(f"{rel} didn't arrive complete")
        self.rename(tmp, rel)

    def make(self, folder: str) -> None:
        """Create a folder, and the ones above it, one at a time."""
        parts = folder.split("/")
        for n in range(1, len(parts) + 1):
            rel = "/".join(parts[:n])
            with step(f"look in {parent(rel)}"):
                there = smbpath.exists(self._path(rel), **self.link)
            if not there:
                with step(f"create the folder {rel}"):
                    smbclient.makedirs(self._path(rel), exist_ok=True, **self.link)

    def rename(self, tmp: str, rel: str) -> None:
        """Put a finished file in place of the old one.

        Servers refuse this with "access denied" while something is playing or scanning the old
        file, so it is tried a few times, and then by removing the old file first.
        """
        a, b = self._path(tmp), self._path(rel)
        for wait in (1, 3, None):
            try:
                smbclient.replace(a, b, **self.link)
                return
            except Exception as e:
                if not (denied(e) or in_use(e)):
                    raise
                if wait is None:
                    break
                time.sleep(wait)
        if self.size(rel) is not None:
            with step(f"replace {rel}"):
                smbclient.remove(b, **self.link)
        with step(f"rename a file in {parent(rel)}"):
            smbclient.replace(a, b, **self.link)

    def delete(self, rel: str) -> None:
        p = self._path(rel)
        with step(f"delete {rel}"):
            if smbpath.exists(p, **self.link):
                smbclient.remove(p, **self.link)
        up = p.rsplit("\\", 1)[0]
        while len(up) > len(self.root):  # tidy up folders that are now empty
            try:
                if smbclient.listdir(up, **self.link):
                    break
                smbclient.rmdir(up, **self.link)
            except OSError:
                break
            up = up.rsplit("\\", 1)[0]

    def rehearse(self, folder: str = "") -> None:
        """Do everything a copy does, with a tiny file, inside the given folder; then clean up."""
        name = f"dashboard-test-{uuid.uuid4().hex[:8]}"
        base = f"{folder}/{name}" if folder else name
        where = f"in {folder}" if folder else "at the top of the shared folder"
        a, b = f"{base}/a.part", f"{base}/a.txt"
        try:
            with step(f"create a folder {where}"):
                smbclient.makedirs(self._path(base), exist_ok=True, **self.link)
            for text in (b"one", b"two"):  # twice: the second time replaces the first
                with step(f"create a file in a new folder {where}"):
                    with smbclient.open_file(self._path(a), mode="wb", **self.link) as f:
                        f.write(text)
                with step(f"rename or replace a file in a new folder {where}"):
                    smbclient.replace(self._path(a), self._path(b), **self.link)
            with step(f"read a file back {where}"), self._read(b) as f:
                if f.read() != b"two":
                    raise OSError("A test file came back different")
            with step(f"delete a file {where}"):
                smbclient.remove(self._path(b), **self.link)
            with step(f"delete a folder {where}"):
                smbclient.rmdir(self._path(base), **self.link)
        except Exception:
            for f in (a, b):
                try:
                    smbclient.remove(self._path(f), **self.link)
                except Exception:
                    pass
            try:
                smbclient.rmdir(self._path(base), **self.link)
            except Exception:
                pass
            raise


def parent(rel: str) -> str:
    return rel.rpartition("/")[0] or "the shared folder"


def test(cfg: dict, folders: list[str] | None = None) -> dict:
    """Rehearse a copy: at the top, and inside existing folders where albums have to go."""
    try:
        with Share(cfg) as s:
            if len(s.root.split("\\")) > 4:
                with step("open or create the folder you entered"):
                    smbclient.makedirs(s.root, exist_ok=True, **s.link)
            s.rehearse()
            seen: set[str] = set()
            for folder in folders or []:
                parts = folder.split("/")
                for n in range(1, len(parts) + 1):  # artist, series, album: whichever exist
                    f = "/".join(parts[:n])
                    if f in seen:
                        continue
                    seen.add(f)
                    if s.size(f) is None:
                        break
                    s.rehearse(f)
        return {"ok": True, "folders": len(seen)}
    except Exception as e:
        return {"ok": False, "error": friendly(e), "denied": isinstance(e, Denied)}


def refused(e: Exception) -> bool:
    low = f"{type(e).__name__} {e}".lower()
    return any(k in low for k in ("c000006d", "logon_failure", "logon failure", "logonfailure", "authenticat", "spnego",
                                  "account_disabled", "account_restriction", "logon_type"))


def friendly(e: Exception) -> str:
    s = str(e)
    low = s.lower()
    if isinstance(e, (ValueError, Denied)) or s.startswith("This server wants"):
        return s
    if refused(e):
        return "The username or password was refused"
    if "bad_network_name" in low or "c00000cc" in low:
        return "There's no share with that name on the server"
    if denied(e):
        return "That user isn't allowed to write there"
    if "disk_full" in low or "c000007f" in low:
        return "The shared folder is full"
    if any(k in low for k in ("failed to connect", "timed out", "refused", "not known", "unreachable")):
        return "Can't reach the server"
    return s[:200] or type(e).__name__
