"""Talks to the USB CD drive: finds it, reads the disc's table of contents, rips tracks, ejects.

The drive can be plugged in or removed at any time. The container is only allowed to use
optical drives (see device_cgroup_rules in docker-compose.yml), and the /dev entry is
made here when a drive shows up.
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import logging
import mmap
import os
import re
import stat
import struct
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

log = logging.getLogger("dashboard.cds")
SYS_BLOCK = Path(os.environ.get("DASHBOARD_SYS_BLOCK", "/sys/block"))

# <linux/cdrom.h>
CDROMREADTOCHDR = 0x5305
CDROMREADTOCENTRY = 0x5306
CDROMEJECT = 0x5309
CDROM_DRIVE_STATUS = 0x5326
CDROM_LOCKDOOR = 0x5329
CDSL_CURRENT = 0x7FFFFFFF
CDROM_LBA = 1
LEADOUT = 0xAA
STATUS = {1: "empty", 2: "open", 3: "busy", 4: "disc"}

SECTOR = 2352          # bytes of audio per sector
SECTORS_PER_SEC = 75
PREGAP = 150
SESSION_GAP = 11400    # sectors between the audio and data parts of an "enhanced" CD
CHUNK = 1 << 20
MAX_SHIFT = 4 * 3000     # bytes: far more than any drive drifts
FIXED = re.compile(r"\[(correction|scratch|scratch repair|repair|dropped|duped|transport error)\]")
STALL_SECONDS = 300    # give up on a track after this long without any new audio


class Cancelled(Exception):
    pass


class DriveGone(Exception):
    pass


@dataclass
class Toc:
    first: int
    last: int
    offsets: dict[int, int]            # track number -> start sector (without the 150 pregap)
    leadout: int
    data: set[int] = field(default_factory=set)

    def __post_init__(self) -> None:
        # Enhanced CD: a data track after the music. The audio really ends before the gap.
        while self.last > self.first and self.last in self.data:
            self.leadout = self.offsets[self.last] - SESSION_GAP
            self.last -= 1

    @property
    def audio(self) -> list[int]:
        return [n for n in range(self.first, self.last + 1) if n not in self.data]

    def sectors(self, n: int) -> int:
        end = self.offsets[n + 1] if n < self.last else self.leadout
        return max(0, end - self.offsets[n])

    def seconds(self, n: int) -> int:
        return round(self.sectors(n) / SECTORS_PER_SEC)

    @property
    def discid(self) -> str:
        """MusicBrainz disc ID."""
        s = f"{self.first:02X}{self.last:02X}{self.leadout + PREGAP:08X}"
        for n in range(1, 100):
            s += f"{self.offsets[n] + PREGAP if self.first <= n <= self.last else 0:08X}"
        d = base64.b64encode(hashlib.sha1(s.encode()).digest()).decode()
        return d.translate(str.maketrans("+/=", "._-"))

    @property
    def query(self) -> str:
        nums = [self.first, self.last, self.leadout + PREGAP]
        nums += [self.offsets[n] + PREGAP for n in range(self.first, self.last + 1)]
        return "+".join(map(str, nums))


def find() -> str | None:
    """Path of the first optical drive, or None. Creates the /dev entry if it is missing."""
    try:
        names = sorted(p.name for p in SYS_BLOCK.iterdir() if re.fullmatch(r"sr\d+", p.name))
    except OSError:
        return None
    for name in names:
        dev = f"/dev/{name}"
        try:
            major, minor = map(int, (SYS_BLOCK / name / "dev").read_text().split(":"))
            want = os.makedev(major, minor)
            if os.path.exists(dev):
                st = os.stat(dev)
                if stat.S_ISBLK(st.st_mode) and st.st_rdev == want:
                    return dev
                os.unlink(dev)
            os.mknod(dev, 0o660 | stat.S_IFBLK, want)
            return dev
        except (OSError, ValueError) as e:
            log.warning("Can't use CD drive %s: %s", name, e)
    return None


def model(dev: str) -> str:
    base = SYS_BLOCK / os.path.basename(dev) / "device"
    parts = []
    for f in ("vendor", "model"):
        try:
            parts.append((base / f).read_text().strip())
        except OSError:
            pass
    return " ".join(p for p in parts if p) or "CD drive"


def _open(dev: str) -> int:
    return os.open(dev, os.O_RDONLY | os.O_NONBLOCK)


def status(dev: str) -> str:
    try:
        fd = _open(dev)
    except OSError:
        return "gone"
    try:
        return STATUS.get(fcntl.ioctl(fd, CDROM_DRIVE_STATUS, CDSL_CURRENT), "busy")
    except OSError:
        return "gone"
    finally:
        os.close(fd)


def read_toc(dev: str) -> Toc:
    fd = _open(dev)
    try:
        first, last = struct.unpack("BB", fcntl.ioctl(fd, CDROMREADTOCHDR, bytes(2)))

        def entry(n: int) -> tuple[int, bool]:
            raw = fcntl.ioctl(fd, CDROMREADTOCENTRY, struct.pack("=BBBxiB3x", n, 0, CDROM_LBA, 0, 0))
            _, adr_ctrl, _, lba, _ = struct.unpack("=BBBxiB3x", raw)
            return lba, bool((adr_ctrl >> 4) & 4)

        offsets, data = {}, set()
        for n in range(first, last + 1):
            offsets[n], is_data = entry(n)
            if is_data:
                data.add(n)
        return Toc(first, last, offsets, entry(LEADOUT)[0], data)
    finally:
        os.close(fd)


def eject(dev: str) -> bool:
    try:
        fd = _open(dev)
    except OSError:
        return False
    try:
        try:
            fcntl.ioctl(fd, CDROM_LOCKDOOR, 0)
        except OSError:
            pass
        fcntl.ioctl(fd, CDROMEJECT)
        return True
    except OSError as e:
        log.warning("Eject failed: %s", e)
        return False
    finally:
        os.close(fd)


def rip_track(dev: str, n: int, sectors: int, out: Path, cancel: threading.Event,
              progress: Callable[[float], None]) -> dict:
    """Rip one track to WAV.

    Returns {"ok", "skips", "fixes", "error"}: skips = spots it had to guess, fixes = spots
    that read badly at first and came out right after reading them again.
    """
    expected = sectors * SECTOR + 44
    err = ""
    for flag in ("-d", "-k"):  # -k: plain kernel access, for drives the normal way can't open
        out.unlink(missing_ok=True)
        proc = subprocess.Popen(["cdparanoia", "-e", "-w", flag, dev, str(n), str(out)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True, errors="replace")
        seen = {"skips": 0, "fixes": 0, "tail": []}

        def read_messages(pipe=proc.stderr, seen=seen) -> None:
            for line in pipe:
                if line.startswith("##:"):
                    if "[skip]" in line:
                        seen["skips"] += 1
                    elif FIXED.search(line):
                        seen["fixes"] += 1
                elif line.strip():
                    seen["tail"] = (seen["tail"] + [line.strip()])[-5:]

        reader = threading.Thread(target=read_messages, daemon=True)
        reader.start()
        size, grew, stalled = 0, time.monotonic(), False
        try:
            while proc.poll() is None:
                if cancel.wait(0.5):
                    raise Cancelled
                if not os.path.exists(dev) or not (SYS_BLOCK / os.path.basename(dev)).exists():
                    raise DriveGone
                now = out.stat().st_size if out.exists() else 0
                if now > size:
                    size, grew = now, time.monotonic()
                    progress(min(1.0, size / expected))
                elif time.monotonic() - grew > STALL_SECONDS:
                    stalled = True
                    break
        finally:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    pass  # stuck inside the drive; it ends when the drive answers or is unplugged
        reader.join(2)
        if stalled:
            return {"ok": False, "skips": seen["skips"], "fixes": seen["fixes"], "error": "the drive got stuck on it"}
        size = out.stat().st_size if out.exists() else 0
        if proc.returncode == 0 and size >= expected * 0.98:
            return {"ok": True, "skips": seen["skips"], "fixes": seen["fixes"], "error": ""}
        err = seen["tail"][-1] if seen["tail"] else f"cdparanoia stopped (code {proc.returncode})"
        if size > 44:  # it could read the drive, so trying another access method won't help
            break
    return {"ok": False, "skips": 0, "fixes": 0, "error": err}


def same_audio(a: Path, b: Path) -> bool:
    """True when two reads of a track hold the same sound.

    Some drives start a read a few samples early or late. That isn't an error, so a small
    shift is lined up first; everything the two reads share must then match exactly.
    """
    with a.open("rb") as fa, b.open("rb") as fb:
        with mmap.mmap(fa.fileno(), 0, access=mmap.ACCESS_READ) as x, \
                mmap.mmap(fb.fileno(), 0, access=mmap.ACCESS_READ) as y:
            def match(shift: int) -> bool:  # x[i] == y[i + shift] for all audio they share
                start, end = max(44, 44 - shift), min(len(x), len(y) - shift)
                return end > start and all(x[i:min(end, i + CHUNK)] == y[i + shift:min(end, i + CHUNK) + shift]
                                           for i in range(start, end, CHUNK))

            if len(x) == len(y) and match(0):
                return True
            for part in (0.5, 0.3, 0.7):
                at = 44 + int(len(x) * part) // 4 * 4
                piece = x[at:at + 4096]
                if len(set(piece)) < 8:
                    continue  # silence lines up anywhere
                found = y.find(piece, max(44, at - MAX_SHIFT), at + MAX_SHIFT + len(piece))
                if found >= 0:
                    return (found - at) % 4 == 0 and match(found - at)
            return False
