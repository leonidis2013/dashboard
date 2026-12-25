"""CD import: put a disc in, get a named, tagged album with its cover, copied to a shared folder.

Two background threads: one watches the drive and rips, the other copies finished albums to
the SMB folder. The music and its index live in the dashboard-music named volume:

  /music/<Artist>/<Album (Year)>/01 - Title.flac + cover.jpg
  /music/.dashboard/index.json      what has been imported, and what still needs a look
  /music/.dashboard/work/<id>/      discs being ripped or waiting for a name
  /music/.dashboard/covers/<id>     cover pictures for the panel and the portal
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import cddrive, cdmeta
from .config import config
from .hub import hub, loop_ref

log = logging.getLogger("dashboard.cds")
MUSIC = Path(os.environ.get("DASHBOARD_MUSIC", "/music"))
HOME = MUSIC / ".dashboard"
INDEX, WORK, COVERS = HOME / "index.json", HOME / "work", HOME / "covers"
NEED_FREE = 3_000_000_000  # room for one disc: up to three raw reads of a track plus the finished album


class Problem(Exception):
    """Something to tell the user."""


# Names --------------------------------------------------------------------
def safe(name: str, limit: int = 120) -> str:
    """A file or folder name that works on Linux, macOS, Windows and SMB."""
    s = unicodedata.normalize("NFC", str(name))
    s = re.sub(r"\s*[:/\\|]\s*", " - ", s).replace('"', "'")
    s = re.sub(r"[*?<>\x00-\x1f]", "", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    while len(s.encode()) > limit:
        s = s[:-1].rstrip(" .")
    if re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)", s, re.I):
        s += "_"
    return s or "Untitled"


def number_text(meta: dict) -> str:
    """The number in the series, two digits wide so 2 sorts before 10."""
    whole, dot, part = str(meta.get("number") or "").partition(".")
    return f"{int(whole):02d}{dot}{part}" if whole.isdigit() else ""


def folder_name(meta: dict) -> str:
    """Artist/Album (Year), or Artist/Series/01 - Album (Year)."""
    album = safe(meta["album"]) + (f" ({meta['year']})" if meta["year"] else "")
    if meta.get("series"):
        n = number_text(meta)
        album = f"{safe(meta['series'])}/" + (f"{n} - " if n else "") + album
    return f"{safe(meta['artist'])}/{album}"


def story(meta: dict) -> tuple[str, str, str]:
    """What the discs of one album have in common."""
    return meta["artist"].casefold(), meta["album"].casefold(), meta["year"]


def file_name(meta: dict, pos: int) -> str:
    n = f"{pos:02d}"
    if meta["discs"] > 1:
        n = f"{meta['disc']}-{n}"
    return f"{n} - {safe(meta['tracks'][pos - 1]['title'])}.flac"


def blank_meta(count: int) -> dict:
    return {"artist": "Unknown Artist", "album": "Unknown Album " + time.strftime("%Y-%m-%d %H.%M"),
            "year": "", "series": "", "number": "", "disc": 1, "discs": 1, "compilation": False, "mbid": "", "rgid": "",
            "tracks": [{"title": f"Track {i}", "artist": "Unknown Artist"} for i in range(1, count + 1)]}


# Names that say nothing: "Track 03", "CD 2, Track 5", "Untitled", "07". Same rule as in admin/cds.js.
PLACEHOLDER = re.compile(r"(?:(?:cd|dis[ck])\s*\d+\W*)?(?:audio\s*)?(?:track|title)\W*\d+|\W*(?:untitled|unknown|no title)(?:\s+track)?\W*\d*|\d{1,3}", re.I)
COUNT = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
ROMAN = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii"]
SERIES = re.compile(r"^(.*?\S.*?)(\d{1,2})(\W*)$")
SERIES_WORD = re.compile(r"^(.*\b(?:volume|vol\.?|part|pt\.?|book|number|no\.?)\s+)([a-z]+)(\W*)$", re.I)


def series(title: str) -> tuple[str, int, str, list[str] | None] | None:
    """'God Is Great! 1' -> ('God Is Great! ', 1, '', None): a title that counts, taken apart."""
    m = SERIES_WORD.match(title)
    if m:
        for words in (COUNT, ROMAN):
            if m[2].lower() in words:
                return m[1], words.index(m[2].lower()) + 1, m[3], words
    m = SERIES.match(title)
    if m and not m[1][-1].isdigit() and not re.search(r"[.,:/]$", m[1]):
        return m[1], int(m[2]), m[3], None
    return None


def counted(like: str, stem: str, n: int, tail: str, words: list[str] | None) -> str:
    """The same title with another number, written the way the first one was."""
    if words is None:
        digits = re.search(r"(\d+)\W*$", like)
        return f"{stem}{n:0{len(digits[1]) if digits and digits[1].startswith('0') else 1}d}{tail}"
    if n > len(words):
        return f"{stem}{n}{tail}"
    old = SERIES_WORD.match(like)[2]
    w = words[n - 1]
    return stem + (w.upper() if old.isupper() else w.capitalize() if old[0].isupper() else w) + tail


def clean_meta(raw: dict, count: int) -> dict:
    """Check album details that came from the browser."""
    def text(v, what: str = "") -> str:
        s = re.sub(r"\s+", " ", str(v or "")).strip()[:300]
        if what and not s:
            raise Problem(f"Enter {what}")
        return s

    def num(v) -> int:
        try:
            return min(99, max(1, int(v)))
        except (TypeError, ValueError):
            return 1

    tracks = raw.get("tracks")
    if not isinstance(tracks, list) or len(tracks) != count:
        raise Problem(f"This disc has {count} tracks")
    artist = text(raw.get("artist"), "an artist")
    year = text(raw.get("year"))
    if year and not re.fullmatch(r"\d{4}", year):
        raise Problem("The year needs four digits")
    series_name = text(raw.get("series"))
    number = text(raw.get("number")).lstrip("#").strip()
    if number and not re.fullmatch(r"\d{1,3}(\.\d)?", number):
        raise Problem("The number in the series should be just a number, such as 3")
    if number and not series_name:
        raise Problem("Enter the name of the series too")
    number = re.sub(r"^0+(?=\d)", "", number)
    disc = num(raw.get("disc"))
    ids = {k: raw[k] if re.fullmatch(r"[0-9a-f-]{36}", str(raw.get(k) or "")) else "" for k in ("mbid", "rgid")}
    return {"artist": artist, "album": text(raw.get("album"), "an album name"), "year": year,
            "series": series_name, "number": number,
            "disc": disc, "discs": max(disc, num(raw.get("discs"))),
            "compilation": bool(raw.get("compilation")), **ids,
            "tracks": [{"title": text(t.get("title"), f"a name for track {i}"),
                        "artist": text(t.get("artist")) or artist} for i, t in enumerate(tracks, 1)]}


# FLAC ---------------------------------------------------------------------
def _run(argv: list[str]) -> None:
    p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
    if p.returncode != 0:
        raise OSError((p.stderr or p.stdout).strip()[-200:] or f"{argv[0]} failed")


def encode(wav: Path, out: Path) -> None:
    _run(["flac", "--silent", "--verify", "-8", "-f", "-o", str(out), str(wav)])
    wav.unlink()


def damaged(path: Path) -> bool:
    """Decode the whole song and compare it with the checksum of the audio stored inside it."""
    p = subprocess.run(["flac", "--test", "--silent", str(path)], stdin=subprocess.DEVNULL, capture_output=True)
    return p.returncode != 0


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def write_tags(path: Path, meta: dict, pos: int, discid: str, cover: Path | None) -> None:
    t = meta["tracks"][pos - 1]
    tags = {"TITLE": t["title"], "ARTIST": t["artist"], "ALBUM": meta["album"], "ALBUMARTIST": meta["artist"],
            "TRACKNUMBER": pos, "TRACKTOTAL": len(meta["tracks"]), "DISCNUMBER": meta["disc"],
            "DISCTOTAL": meta["discs"], "DATE": meta["year"], "COMPILATION": "1" if meta["compilation"] else "",
            "MUSICBRAINZ_ALBUMID": meta["mbid"], "MUSICBRAINZ_RELEASEGROUPID": meta["rgid"],
            "MUSICBRAINZ_DISCID": discid}
    if meta.get("series"):  # SERIES is read by audiobook apps; ALBUMSORT puts the albums in order elsewhere
        tags.update({"SERIES": meta["series"], "SERIES-PART": meta["number"], "GROUPING": meta["series"],
                     "ALBUMSORT": " ".join(filter(None, (meta["series"], number_text(meta), meta["album"])))})
    _run(["metaflac", "--no-utf8-convert", "--remove-all-tags",
          *(f"--set-tag={k}={v}" for k, v in tags.items() if v not in ("", None)), str(path)])
    _run(["metaflac", "--remove", "--block-type=PICTURE", str(path)])
    if cover:
        _run(["metaflac", f"--import-picture-from={cover}", str(path)])


class Meter:
    """Speed over the last few seconds, for the numbers on screen."""

    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.total = 0.0
        self.points: list[tuple[float, float]] = [(self.t0, 0.0)]

    def add(self, amount: float) -> None:
        self.total += amount
        now = time.monotonic()
        self.points.append((now, self.total))
        while len(self.points) > 2 and now - self.points[1][0] > 6:
            self.points.pop(0)

    @property
    def rate(self) -> float:
        (t1, a), (t2, b) = self.points[0], self.points[-1]
        return (b - a) / (t2 - t1) if t2 - t1 > 0.2 else 0.0

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.t0


# The importer -------------------------------------------------------------
class Importer:
    def __init__(self) -> None:
        self.lock = threading.RLock()     # guards the index and moving files around
        self.entries: list[dict] = []
        self.scanning = threading.Lock()
        self.scan: dict = {}              # progress of the case photo being read
        self.stop = threading.Event()
        self.cancel = threading.Event()
        self.wake_copy = threading.Event()
        self.want: str | None = None      # what the user asked the drive to do
        self.busy = False
        self.disc: dict = {"state": "none"}
        self.drive: dict = {"connected": False}
        self.copying: dict | None = None
        self.checking: dict | None = None   # comparing the shared folder with the panel
        self.checks = {"done": 0, "wait": 0.0, "error": ""}
        self.note = ""
        self.rev = 0
        self.threads: list[threading.Thread] = []

    # settings
    @property
    def cfg(self) -> dict:
        return config.data["cds"]

    @property
    def smb(self) -> dict:
        return config.data["smb"]

    # index
    def load(self) -> None:
        for d in (WORK, COVERS):
            d.mkdir(parents=True, exist_ok=True)
        for f in (".ndignore", ".nomedia"):  # keep music apps out of the unfinished files
            (HOME / f).touch()
        try:
            self.entries = json.loads(INDEX.read_text())
        except FileNotFoundError:
            self.entries = []
        except (OSError, ValueError) as e:
            # Never start over on top of a damaged index: keep it for repair.
            log.error("CD index unreadable: %s", e)
            os.replace(INDEX, INDEX.with_name(f"index-damaged-{int(time.time())}.json"))
            self.entries = []
        keep = {e["id"] for e in self.entries if e["status"] == "review"}
        for d in WORK.iterdir():  # rips cut short by a restart start again by themselves
            if d.name not in keep:
                shutil.rmtree(d, ignore_errors=True)

    def save(self) -> None:
        with self.lock:
            tmp = INDEX.with_suffix(".tmp")
            with tmp.open("w") as f:
                json.dump(self.entries, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(INDEX)
            self.rev += 1
        self.push()

    def get(self, eid: str) -> dict:
        e = next((e for e in self.entries if e["id"] == eid), None)
        if not e:
            raise Problem("That album isn't here any more")
        return e

    # state shown on the panel
    def snapshot(self) -> dict:
        with self.lock:
            lib = [e for e in self.entries if e["status"] == "library"]
            waiting = [e for e in lib if e["smb"]["state"] != "done"]
            failed = [e for e in waiting if e["smb"]["state"] in ("error", "conflict")]
            try:
                free = shutil.disk_usage(MUSIC).free
            except OSError:
                free = None
            return {"drive": self.drive, "disc": self.disc, "rev": self.rev,
                    "review": len(self.entries) - len(lib), "albums": len(lib), "free_mb": free and free // 10**6,
                    "last": self.last_stats(lib), "check": self.check_state(),
                    "smb": {"enabled": bool(self.smb["enabled"]), "ready": bool(self.smb["server"] and self.smb["folder"]),
                            "waiting": len(waiting), "failed": len(failed),
                            "copying": self.copying, "error": failed[0]["smb"].get("error", "") if failed else ""}}

    def check_state(self) -> dict | None:
        left = [e for e in self.entries if e.get("todo")]
        if not left:
            return None
        return {"done": self.checks["done"], "total": self.checks["done"] + len(left), "error": self.checks["error"],
                "free": any(e["todo"] == "free" for e in left), "fetch": any(e["todo"] == "fetch" for e in left), **(self.checking or {})}

    @staticmethod
    def last_stats(lib: list[dict]) -> dict:
        imported = max((e for e in lib if e.get("stats")), key=lambda e: e["added"], default=None)
        copied = max((e for e in lib if e["smb"].get("stats")), key=lambda e: e["smb"].get("copied", 0), default=None)
        return {"import": imported and {"album": imported["meta"]["album"], **imported["stats"]},
                "copy": copied and {"album": copied["meta"]["album"], **copied["smb"]["stats"]}}

    def push(self) -> None:
        loop = loop_ref.get("main")
        if loop and not loop.is_closed():
            asyncio.run_coroutine_threadsafe(hub.set("cds", self.snapshot()), loop)

    def alert(self, title: str, message: str = "", level: str = "info", timeout: int = 0) -> None:
        loop = loop_ref.get("main")
        if loop and not loop.is_closed():
            asyncio.run_coroutine_threadsafe(hub.alert(title, message, level, timeout), loop)

    def set_disc(self, **kw) -> None:
        self.disc = kw
        self.push()

    def patch_disc(self, **kw) -> None:
        self.disc = {**self.disc, **kw}
        self.push()

    # Drive thread -----------------------------------------------------------
    def drive_loop(self) -> None:
        handled = False  # this disc has been dealt with; wait for the next one
        while not self.stop.is_set():
            try:
                handled = self.drive_step(handled)
            except Exception as e:
                log.exception("CD drive")
                self.busy = False
                self.set_disc(state="error", message=str(e) or type(e).__name__)
                handled = True
            self.stop.wait(2)

    def drive_step(self, handled: bool) -> bool:
        if not self.cfg["enabled"]:
            self.drive = {"connected": False}
            if self.disc["state"] != "none":
                self.set_disc(state="none")
            return False
        dev = cddrive.find()
        drive = {"connected": bool(dev), "model": cddrive.model(dev) if dev else ""}
        if drive != self.drive:
            self.drive = drive
            self.push()
        st = cddrive.status(dev) if dev else "gone"
        want, self.want = self.want, None
        if st != "disc":
            if st == "gone" or st in ("empty", "open"):
                if self.disc["state"] != "none":
                    self.set_disc(state="none")
                if want == "eject" and dev:
                    cddrive.eject(dev)
                return False
            return handled  # spinning up
        if want == "eject":
            cddrive.eject(dev)
            return True
        if handled and want != "start":
            return True
        self.set_disc(state="reading")
        try:
            toc = cddrive.read_toc(dev)
        except OSError as e:
            self.set_disc(state="error", message=f"Can't read this disc ({e.strerror or e})")
            return True
        if not toc.audio:
            self.set_disc(state="notaudio", message="This isn't a music CD")
            return True
        old = next((e for e in self.entries if e["discid"] == toc.discid), None)
        info = {"tracks": len(toc.audio), "minutes": sum(map(toc.seconds, toc.audio)) // 60}
        if old and want != "start":
            m = old["meta"]
            self.set_disc(state="known", artist=m["artist"], album=m["album"], cover=old["id"] if old["cover"] else "",
                          review=old["status"] == "review", **info)
            return True
        if not self.cfg["auto_import"] and want != "start":
            self.set_disc(state="ready", **info)
            return True
        self.rip(dev, toc, info)
        return True

    def rip(self, dev: str, toc: cddrive.Toc, info: dict) -> None:
        if shutil.disk_usage(MUSIC).free < NEED_FREE:
            self.set_disc(state="error", message="Not enough free space on the panel to import a disc", **info)
            self.alert("Storage is full", "Free up space before importing more CDs.", "error")
            return
        eid = uuid.uuid4().hex[:12]
        work = WORK / eid
        work.mkdir(parents=True)
        self.cancel.clear()
        self.busy = True
        found: dict = {"sure": False, "candidates": [], "error": ""}
        seconds = [toc.seconds(n) for n in toc.audio]
        self.set_disc(state="ripping", track=1, percent=0, eta=None, skips=0, **info)

        def identify() -> None:
            self.identify(found, toc.discid, toc.query, seconds)
            if found["candidates"]:
                c = found["candidates"][0]
                if self.busy:
                    self.patch_disc(artist=c["artist"], album=c["album"], mbid=c["mbid"], sure=found["sure"])

        namer = threading.Thread(target=identify, daemon=True)
        namer.start()
        total = sum(map(toc.sectors, toc.audio)) or 1
        verify = bool(self.cfg["verify"])
        meter, shown = Meter(), [0.0]
        planned = total * (2 if verify else 1)  # sectors to read
        settled = 0          # sectors of finished tracks, counting both reads
        fixes = checked = 0
        bad: dict[str, str] = {}
        files: dict[str, str] = {}
        encoders = ThreadPoolExecutor(1)
        jobs = {}
        try:
            for pos, n in enumerate(toc.audio, 1):
                sectors = toc.sectors(n)

                def read(go: int, pos=pos, n=n, sectors=sectors, settled=settled) -> tuple[dict, Path]:
                    """Read the track; go = 1 first read, 2 checking, 3 deciding vote."""
                    wav = work / f"{pos:02d}-{go}.wav"
                    seen = [0.0]

                    def progress(part: float) -> None:
                        meter.add((part - seen[0]) * sectors)
                        seen[0] = part
                        now = time.monotonic()
                        if now - shown[0] < 1:
                            return
                        shown[0] = now
                        at = min(planned, settled + (min(go, 2) - 1 + part) * sectors) if go < 3 else settled + 2 * sectors
                        rate = meter.total / meter.elapsed if meter.elapsed > 3 else 0
                        self.patch_disc(track=pos, go=go, percent=round(at / planned * 100),
                                        eta=round((planned - at) / rate) if rate else None,
                                        elapsed=round(meter.elapsed), speed=round(meter.rate / cddrive.SECTORS_PER_SEC, 1),
                                        mbps=round(meter.rate * cddrive.SECTOR / 1e6, 2),
                                        read_mb=round(meter.total * cddrive.SECTOR / 1e6),
                                        fixes=fixes, checked=checked, skips=len(bad))

                    return cddrive.rip_track(dev, n, sectors, wav, self.cancel, progress), wav

                r, wav = read(1)
                fixes += r["fixes"]
                if r["ok"] and verify:
                    # Read it again and compare: a hidden misread rarely happens the same way twice.
                    r2, wav2 = read(2)
                    fixes += r2["fixes"]
                    if r2["ok"] and cddrive.same_audio(wav, wav2):
                        checked += 1
                        if r2["skips"] < r["skips"]:
                            r, wav = r2, wav2
                    else:
                        r3, wav3 = read(3)
                        fixes += r3["fixes"]
                        if r3["ok"] and cddrive.same_audio(wav, wav3):
                            checked += 1
                        elif r3["ok"] and r2["ok"] and cddrive.same_audio(wav2, wav3):
                            checked += 1
                            r, wav = r2, wav2
                        else:
                            r = {**r, "skips": 1}  # no two reads agree
                if r["ok"]:
                    if r["skips"]:
                        bad[str(pos)] = "may have a click or gap (scratched)"
                    files[str(pos)] = f"{pos:02d}.flac"
                    jobs[pos] = encoders.submit(encode, wav, work / f"{pos:02d}.flac")
                else:
                    bad[str(pos)] = f"missing: {r['error']}"
                for spare in work.glob(f"{pos:02d}-*.wav"):
                    if not r["ok"] or spare != wav:
                        spare.unlink()
                settled += sectors * (2 if verify else 1)
            self.patch_disc(state="finishing", percent=100, eta=0)
            spent = meter.elapsed
            for job in jobs.values():
                job.result()
            namer.join(180)
        except cddrive.Cancelled:
            self.drop_work(encoders, work)
            self.set_disc(state="cancelled", **info)
            return
        except cddrive.DriveGone:
            self.drop_work(encoders, work)
            self.set_disc(state="none")
            self.alert("CD drive disconnected", "The import stopped. Plug it back in to start again.", "error")
            return
        except BaseException:
            self.drop_work(encoders, work)
            raise
        finally:
            encoders.shutdown(wait=False)
            self.busy = False
        if not files:
            shutil.rmtree(work, ignore_errors=True)
            self.set_disc(state="error", message="None of the tracks could be read: " + next(iter(bad.values())), **info)
            self.alert("Couldn't read that CD", "Clean the disc and try again.", "error")
            return
        stats = {"seconds": round(spent), "speed": round(meter.total / max(1, spent) / cddrive.SECTORS_PER_SEC, 1),
                 "read_mb": round(meter.total * cddrive.SECTOR / 1e6),
                 "size_mb": round(sum((work / f).stat().st_size for f in files.values()) / 1e6, 1),
                 "fixes": fixes, "checked": checked if verify else None, "tracks": len(files)}
        self.finish(dev, toc, eid, seconds, found, files, bad, info, stats)

    @staticmethod
    def drop_work(encoders: ThreadPoolExecutor, work: Path) -> None:
        encoders.shutdown(wait=True, cancel_futures=True)
        shutil.rmtree(work, ignore_errors=True)

    def discs_left(self, meta: dict, skip: str = "") -> list[int]:
        """Which discs of this set haven't been imported yet (waiting ones count as here)."""
        with self.lock:
            have = {e["meta"]["disc"] for e in self.entries if e["id"] != skip and
                    (e["meta"]["mbid"] == meta["mbid"] if meta["mbid"] else story(e["meta"]) == story(meta))}
        return [d for d in range(1, meta["discs"] + 1) if d not in have]

    def sets_started(self) -> dict[str, set[int]]:
        out: dict[str, set[int]] = {}
        with self.lock:
            for e in reversed(self.entries):  # latest first
                m = e["meta"]
                if (e["status"] == "library" or e.get("check")) and m["mbid"] and m["discs"] > 1:
                    out.setdefault(m["mbid"], set()).add(m["disc"])
        return out

    def suggestions(self, entry: dict) -> list[dict]:
        """What an unrecognized disc probably is, going by the albums imported before it."""
        out: list[dict] = []
        seen: set[str] = set()
        mine = entry["id"]
        with self.lock:
            others = [e for e in reversed(self.entries) if e["id"] != mine and not e["meta"]["album"].startswith("Unknown Album")]
            titles = {(e["meta"]["artist"].casefold(), e["meta"]["album"].casefold()) for e in others}

            def add(kind: str, e: dict, label: str, **change) -> None:
                m = {k: e["meta"].get(k, "") for k in ("artist", "album", "year", "series", "number", "disc", "discs",
                                                       "compilation", "mbid", "rgid")}
                m.update(change)
                key = f"{m['artist']}|{m['series']}|{m['number']}|{m['album']}|{m['disc']}".casefold()
                if key not in seen:
                    seen.add(key)
                    out.append({"key": f"{kind}:{e['id']}", "kind": kind, "label": label, "meta": m})

            recent = others[:12]
            for e in recent:  # a set with discs still to come is the best guess
                m = e["meta"]
                if m["discs"] > 1:
                    left = [d for d in self.discs_left(m, mine) if d != m["disc"]]
                    if left:
                        add("set", e, f"Disc {left[0]} of {m['album']}", disc=left[0])
            for e in recent:  # the next story of a series
                m = e["meta"]
                if m.get("series") and str(m.get("number", "")).isdigit():
                    have = {str(o["meta"].get("number", "")) for o in others
                            if o["meta"].get("series", "").casefold() == m["series"].casefold()}
                    n = int(m["number"]) + 1
                    while str(n) in have:
                        n += 1
                    add("next", e, f"Number {n} in {m['series']}", album=entry["meta"]["album"], year="", number=str(n),
                        disc=1, discs=1, mbid="", rgid="")
            for e in recent:  # "… 1" is probably followed by "… 2"
                m = e["meta"]
                s = series(m["album"])
                if s:
                    n = s[1] + 1
                    while n < 99 and (m["artist"].casefold(), counted(m["album"], s[0], n, s[2], s[3]).casefold()) in titles:
                        n += 1
                    title = counted(m["album"], s[0], n, s[2], s[3])
                    add("series", e, title, album=title, year="", series="", number="", disc=1, discs=1, mbid="", rgid="")
            for e in recent[:3]:  # or a second disc nobody mentioned yet
                m = e["meta"]
                if m["discs"] == 1:
                    add("more", e, f"Disc 2 of {m['album']}", disc=2, discs=2)
        return out[:4]

    def suggest(self, eid: str, key: str) -> dict:
        """Fill in the album details from a suggestion; track names stay as they are."""
        with self.lock:
            entry = self.get(eid)
            pick = next((s for s in self.suggestions(entry) if s["key"] == key), None)
            if entry["status"] != "review" or not pick:
                raise Problem("That suggestion no longer applies")
            self.apply_suggestion(entry, pick)
            self.save()
            return entry["meta"]

    def apply_suggestion(self, entry: dict, pick: dict) -> None:
        old, new = entry["meta"], pick["meta"]
        tracks = [{**t, "artist": new["artist"] if t["artist"] == old["artist"] else t["artist"]} for t in old["tracks"]]
        entry["meta"] = {**old, **new, "tracks": tracks}
        src = next((e for e in self.entries if e["id"] == pick["key"].split(":")[1]), None)
        self.drop_borrowed(entry)
        if pick["kind"] in ("set", "more") and not entry["cover"] and src and src["cover"] and (COVERS / src["cover"]).exists():
            name = entry["id"] + Path(src["cover"]).suffix  # discs of a set share their cover
            shutil.copyfile(COVERS / src["cover"], COVERS / name)
            entry.update(cover=name, borrowed=True)

    @staticmethod
    def drop_borrowed(entry: dict) -> None:
        """Forget a cover taken over from another disc, when this turns out to be another album."""
        if entry.pop("borrowed", False) and entry["cover"]:
            (COVERS / entry["cover"]).unlink(missing_ok=True)
            entry["cover"] = ""

    def same_set(self, entry: dict, meta: dict) -> list[dict]:
        return [e for e in self.entries if e is not entry and story(e["meta"]) == story(meta)
                and e["meta"]["disc"] != meta["disc"]]

    def match_totals(self, eid: str) -> None:
        """Discs of one album share their disc count and series: bring the others in line."""
        with self.lock:
            entry = self.get(eid)
            mine = entry["meta"]
            want = {k: mine[k] for k in ("discs", "series", "number")}
            behind = [e for e in self.same_set(entry, mine) if any(e["meta"].get(k, "") != v for k, v in want.items())]
            for e in behind:
                meta = {**e["meta"], **want}
                if e["status"] == "library" and e["local"]:
                    self.file_album(e["id"], meta)
                elif e["status"] == "review":
                    e["meta"] = meta
                    self.save()

    def unfile(self, entry: dict) -> None:
        """Move an album's files back to the waiting area, so discs can trade places safely."""
        if entry["status"] != "library":
            return
        work, folder, moved = WORK / entry["id"], entry["folder"], {}
        work.mkdir(parents=True, exist_ok=True)
        for pos, path in self.paths(entry).items():
            moved[pos] = f"{int(pos):02d}.flac"
            path.rename(work / moved[pos])
        entry.update(status="review", reason="Being grouped", files=moved, folder="")
        self.tidy(folder)
        self.save()

    def group(self, body: dict) -> None:
        """Make one album of several discs, numbered in the order given."""
        with self.lock:
            ids = body.get("ids")
            if not isinstance(ids, list) or len(set(map(str, ids))) != len(ids) or not 2 <= len(ids) <= 99:
                raise Problem("Pick at least two discs")
            discs = [self.get(str(i)) for i in ids]
            word = re.sub(r"\s+", " ", str(body.get("word") or "")).strip()[:40]
            if any(not e["local"] for e in discs):
                raise Problem("One of these is only on the shared folder now, so it can't be changed from here")
            lost = [p.name for e in discs for p in self.paths(e).values() if not p.exists()]
            if lost:
                raise Problem(f"{lost[0]} is missing on the panel")
            mbids = {e["meta"]["mbid"] for e in discs}
            plans, running = [], 0
            for n, e in enumerate(discs, 1):
                old = e["meta"]
                artist = str(body.get("artist") or "")
                # Names an earlier grouping made up are renumbered too; names people gave are not.
                made_up = re.compile(re.escape(e.get("word") or "Track") + r" \d+")
                tracks = []
                for t in old["tracks"]:
                    running += 1
                    unnamed = PLACEHOLDER.fullmatch(t["title"]) or made_up.fullmatch(t["title"])
                    tracks.append({"title": f"{word} {running}" if word and (body.get("all") or unnamed) else t["title"],
                                   "artist": artist if t["artist"] == old["artist"] else t["artist"]})
                m = clean_meta({**old, "artist": artist, "album": body.get("album"), "year": body.get("year"),
                                "series": body.get("series"), "number": body.get("number"),
                                "disc": n, "discs": len(discs), "tracks": tracks}, len(e["seconds"]))
                if len(mbids) > 1:  # IDs of different releases would make music apps split the set
                    m.update(mbid="", rgid="")
                plans.append(m)
            if any(e not in discs and story(e["meta"]) == story(plans[0]) for e in self.entries):
                raise Problem(f"Another disc is already called “{plans[0]['album']}”. Pick that one too, or use another name")
            # One story, one cover: the first disc that has one.
            art = next((COVERS / e["cover"] for e in discs if e["cover"] and (COVERS / e["cover"]).exists()), None)
            data = art.read_bytes() if art else None
            for e in discs:
                self.unfile(e)
            for e, m in zip(discs, plans):
                if data:
                    self.store_cover(e, data)
                e["word"] = word
                self.file_album(e["id"], m)

    def identify(self, found: dict, discid: str, toc_query: str, seconds: list[int]) -> None:
        try:
            started = self.sets_started()
            found.update(cdmeta.lookup(discid, toc_query, seconds, self.cfg["country"], started), error="")
            if not found["candidates"] and started:
                found.update(cdmeta.next_in_set(list(started), started, seconds))
        except Exception as e:
            log.warning("CD lookup: %s", e)
            found["error"] = "Couldn't reach MusicBrainz to look up the name"

    def finish(self, dev, toc, eid, seconds, found, files, bad, info, stats) -> None:
        missing = [p for p, why in bad.items() if why.startswith("missing")]
        cands = found["candidates"]
        if found["error"]:
            reason = found["error"]
        elif not cands:
            reason = "MusicBrainz doesn't know this disc"
        elif not found["sure"]:
            reason = "More than one album matches"
        elif missing:
            reason = f"{len(missing)} track{'s' * (len(missing) > 1)} couldn't be read"
        else:
            reason = ""
        # Nothing wrong with it, but the user wants to see it before it is filed and copied.
        check = not reason and bool(self.cfg["confirm"])
        if check:
            reason = "Check the details, then send it"
        entry = {"id": eid, "check": check, "status": "review", "reason": reason, "discid": toc.discid, "toc": toc.query,
                 "seconds": seconds, "meta": cands[0] if cands else blank_meta(len(seconds)), "candidates": cands,
                 "bad": bad, "files": files, "folder": "", "cover": "", "local": True, "added": int(time.time()),
                 "stats": stats,
                 "smb": {"state": "pending", "files": []}}
        if not cands:
            # Only when the disc just before this one was part of the set; an older unfinished
            # set is offered as a suggestion, but must not claim every unknown disc.
            before = self.entries[-1]["id"] if self.entries else ""
            likely = next((s for s in self.suggestions(entry) if s["key"] == f"set:{before}"), None)
            ahead = next((s for s in self.suggestions(entry) if s["key"] == f"next:{before}"), None)
            if not likely and ahead:  # the album before this one was in a series and is complete
                self.apply_suggestion(entry, ahead)
                entry["reason"] = reason = f"Probably number {ahead['meta']['number']} in {ahead['meta']['series']}. Enter its name"
            if likely:  # a set is under way: assume this is its next disc, and say so
                self.apply_suggestion(entry, likely)
                entry["reason"] = reason = f"Probably disc {likely['meta']['disc']} of this set. Check the names"
        with self.lock:
            self.entries.append(entry)
            self.save()
        if cands:
            self.fetch_cover(entry, cands[0])
        m = entry["meta"]
        if not reason:
            try:
                self.file_album(eid, m)
            except (OSError, Problem) as e:
                with self.lock:
                    entry["reason"] = reason = f"Couldn't file it: {e}"
                    self.save()
        self.set_disc(state="review" if reason else "done", artist=m["artist"], album=m["album"],
                      cover=eid if entry["cover"] else "", message=reason, bad=len(bad), stats=stats, **info)
        ejected = self.cfg["eject"] and cddrive.eject(dev)
        nxt = " Ready for the next disc." if ejected else ""
        left = [] if reason and not check else self.discs_left(m)
        if left:
            nxt = f" Disc {m['disc']} of {m['discs']} is in; next, disc {left[0]}."
        if reason:
            self.alert(m["album"] if check else "CD needs a name" if not missing else "CD needs a look", f"{reason}.{nxt}", "info" if check else "warn", 20)
        else:
            extra = f" {len(bad)} track{'s' * (len(bad) > 1)} may have a click." if bad else ""
            self.alert(m["album"], f"{m['artist']} — imported.{extra}{nxt}", "warn" if bad else "success", 12)

    # Covers -------------------------------------------------------------------
    def fetch_cover(self, entry: dict, meta: dict) -> None:
        try:
            data = cdmeta.cover(meta)
        except Exception as e:
            log.warning("CD cover: %s", e)
            return
        if data:
            self.store_cover(entry, data)

    def store_cover(self, entry: dict, data: bytes) -> None:
        kind = cdmeta.image_type(data)
        if not kind:
            raise Problem("Use a JPEG or PNG picture")
        if len(data) > cdmeta.MAX_COVER:
            raise Problem("That picture is too big (15 MB at most)")
        name = entry["id"] + (".png" if kind.endswith("png") else ".jpg")
        with self.lock:
            tmp = COVERS / (name + ".tmp")
            tmp.write_bytes(data)
            if entry["cover"] and entry["cover"] != name:
                (COVERS / entry["cover"]).unlink(missing_ok=True)
            tmp.replace(COVERS / name)
            entry["cover"] = name
            entry.pop("borrowed", None)
            self.save()

    # Filing -------------------------------------------------------------------
    def paths(self, entry: dict) -> dict[str, Path]:
        base = WORK / entry["id"] if entry["status"] == "review" else MUSIC / entry["folder"]
        return {pos: base / name for pos, name in entry["files"].items()}

    def file_album(self, eid: str, meta: dict) -> None:
        """Tag the tracks and move them to Artist/Album (Year). Also used for later edits."""
        with self.lock:
            entry = self.get(eid)
            if not entry["local"]:
                raise Problem("The panel no longer has these files; edit them in the shared folder")
            have = self.paths(entry)
            lost = [p.name for p in have.values() if not p.exists()]
            if lost:
                raise Problem(f"{lost[0]} is missing on the panel")
            cover = COVERS / entry["cover"] if entry["cover"] else None
            for pos, path in have.items():
                write_tags(path, meta, int(pos), entry["discid"], cover)

            names = {pos: file_name(meta, int(pos)) for pos in have}
            others = [e for e in self.entries if e is not entry and e["status"] == "library"]
            mine = {p.resolve() for p in have.values()}
            base, k = folder_name(meta), 1
            while True:  # another copy of the same disc gets its own folder: "Album (Year) (2)"
                folder = base if k == 1 else f"{base} ({k})"
                taken = any(e["folder"].casefold() == folder.casefold() and e["meta"]["disc"] == meta["disc"]
                            for e in others)
                if not taken and not any((MUSIC / folder / n).exists() and (MUSIC / folder / n).resolve() not in mine
                                         for n in names.values()):
                    break
                k += 1
            old_folder = entry["folder"]
            dest = MUSIC / folder
            dest.mkdir(parents=True, exist_ok=True)
            # Two steps, so renumbering or swapping titles can't overwrite one of our own tracks.
            staged = {}
            for pos, path in have.items():
                staged[pos] = dest / f".{eid}-{pos}.flac"
                path.rename(staged[pos])
            for pos, path in staged.items():
                path.rename(dest / names[pos])
            if cover:
                for ext in (".jpg", ".png"):
                    if ext != cover.suffix:
                        (dest / f"cover{ext}").unlink(missing_ok=True)
                shutil.copyfile(cover, dest / f"cover{cover.suffix}")
            for k in ("verified", "sums"):
                entry.pop(k, None)
            entry.update(status="library", reason="", check=False, meta=meta, candidates=[], files=names, folder=folder)
            entry["smb"].update(state="pending", error="", next=0)
            entry["edit"] = entry.get("edit", 0) + 1
            self.save()
            shutil.rmtree(WORK / eid, ignore_errors=True)
            if old_folder and old_folder != folder:
                self.tidy(old_folder)
        self.wake_copy.set()

    def tidy(self, folder: str) -> None:
        """Remove an album folder (and its artist folder) once no album uses it."""
        if any(e["folder"] == folder and e["local"] and e["status"] == "library" for e in self.entries):
            return
        d = MUSIC / folder
        for c in ("cover.jpg", "cover.png"):
            (d / c).unlink(missing_ok=True)
        while d != MUSIC and MUSIC in d.parents:  # album, then series and artist, while they are empty
            try:
                d.rmdir()
            except OSError:
                break
            d = d.parent

    # Things people press --------------------------------------------------------
    def command(self, what: str) -> None:
        if what == "cancel":
            self.cancel.set()
            return
        if self.busy:
            raise Problem("Wait for this disc to finish, or cancel it first")
        if not self.drive["connected"]:
            raise Problem("No CD drive is connected")
        self.want = what

    def accept(self, eid: str, body: dict) -> None:
        with self.lock:
            entry = self.get(eid)
            count = len(entry["seconds"])
            if "candidate" in body:
                try:
                    pick = {**entry["candidates"][int(body["candidate"])],
                            **{k: entry["meta"].get(k, "") for k in ("series", "number")}}
                except (IndexError, TypeError, ValueError) as e:
                    raise Problem("Pick one of the albums") from e
            elif "meta" in body:
                pick = body["meta"]
            else:
                pick = entry["meta"]
            meta = clean_meta(pick or {}, count)
            away = [e for e in self.same_set(entry, meta) if e["status"] == "library" and not e["local"]
                    and any(e["meta"].get(k, "") != meta[k] for k in ("series", "number"))]
            if away:
                raise Problem(f"Disc {away[0]['meta']['disc']} is only on the shared folder. Bring it back to the Pi first, "
                              "so both discs get the same series")
            meta["discs"] = max([meta["discs"], *(e["meta"]["discs"] for e in self.same_set(entry, meta))])
            if entry.get("borrowed") and not self.same_set(entry, meta):
                self.drop_borrowed(entry)
            new_art = meta["mbid"] and meta["mbid"] != entry["meta"].get("mbid")
        if new_art and not body.get("keep_cover"):
            self.fetch_cover(entry, meta)
        self.file_album(eid, meta)
        if meta["discs"] > 1 or meta["series"]:
            self.match_totals(eid)

    def retry_lookup(self, eid: str) -> None:
        entry = self.get(eid)
        found = {"sure": False, "candidates": [], "error": ""}
        self.identify(found, entry["discid"], entry["toc"], entry["seconds"])
        if found["error"]:
            raise Problem(found["error"])
        if not found["candidates"]:
            raise Problem("MusicBrainz doesn't know this disc")
        with self.lock:
            entry["candidates"] = found["candidates"]
            entry["meta"] = found["candidates"][0]
            entry["reason"] = "Check the name"
            self.save()
        self.fetch_cover(entry, found["candidates"][0])

    def search(self, eid: str, text: str) -> list[dict]:
        entry = self.get(eid)
        if not text.strip():
            raise Problem("Type an artist and album, or the barcode number")
        try:
            return cdmeta.search(text[:200], entry["seconds"], self.cfg["country"])
        except cdmeta.LookupFailed as e:
            raise Problem("Couldn't reach MusicBrainz") from e

    def set_cover(self, eid: str, data: bytes) -> None:
        entry = self.get(eid)
        if entry["status"] == "library" and not entry["local"]:
            raise Problem("The panel no longer has these files; edit them in the shared folder")
        self.store_cover(entry, data)
        if entry["status"] == "library":
            self.file_album(eid, entry["meta"])

    def scan_case(self, eid: str, photo: bytes) -> dict:
        """Suggest names from a photo of the back of the case. Changes nothing by itself."""
        from . import cdscan
        entry = self.get(eid)
        if not self.scanning.acquire(blocking=False):
            raise Problem("Another photo is being read; try again in a moment")
        count = len(entry["seconds"])

        def tell(percent: int, text: str, found: int) -> None:
            self.scan = {"id": eid, "percent": percent, "text": text, "found": found, "count": count}

        try:
            tell(1, "Photo received", 0)
            return cdscan.read_case(photo, count, tell)
        except cdscan.Unreadable as e:
            raise Problem(str(e)) from e
        finally:
            self.scan = {}
            self.scanning.release()

    def delete(self, eid: str) -> None:
        """Remove an album from the panel. Copies on the shared folder are left alone."""
        with self.lock:
            entry = self.get(eid)
            self.entries.remove(entry)
            for p in self.paths(entry).values() if entry["local"] else ():
                p.unlink(missing_ok=True)
            shutil.rmtree(WORK / eid, ignore_errors=True)
            if entry["cover"]:
                (COVERS / entry["cover"]).unlink(missing_ok=True)
            if entry["folder"]:
                self.tidy(entry["folder"])
            self.save()

    # Shared folder thread ---------------------------------------------------------
    def copy_again(self, everything: bool = False, replace: str = "") -> None:
        with self.lock:
            for e in self.entries:
                s = e["smb"]
                if e["id"] == replace:
                    s.update(state="pending", replace=True, next=0)
                elif everything and e["local"]:
                    s.update(state="pending", next=0)
                elif s["state"] == "error":
                    s.update(state="pending", next=0)
            self.save()
        self.wake_copy.set()

    def copy_folders(self) -> list[str]:
        """Folders to try when testing the shared folder: failed albums first, then recent ones."""
        with self.lock:
            lib = [e for e in reversed(self.entries) if e["status"] == "library"]
            lib.sort(key=lambda e: e["smb"]["state"] != "error")
            return list(dict.fromkeys(e["folder"] for e in lib))[:6]

    def copy_on(self) -> None:
        if not (self.smb["server"] and self.smb["folder"]):
            raise Problem("Enter the shared folder in the admin portal's CDs tab first")
        self.smb["enabled"] = True
        config.save()
        self.push()
        self.wake_copy.set()

    def check(self, ids: list, free: bool, fetch: bool = False) -> None:
        """Queue albums to be compared with the shared folder; free = then delete the panel's copy;
        fetch = bring them back to the panel instead."""
        with self.lock:
            if not self.smb["enabled"]:
                raise Problem("Turn on copying to the shared folder first")
            picked = [e for e in self.entries if e["id"] in set(map(str, ids)) and e["status"] == "library"]
            if free or fetch:
                picked = [e for e in picked if e["local"] == free]
            if not picked:
                raise Problem("All of these are on the panel already" if fetch else "None of these are on the panel any more"
                              if free else "Pick at least one album")
            if not self.check_state():
                self.checks.update(done=0)
            self.checks.update(wait=0.0, error="")
            for e in picked:
                e["todo"] = "free" if free else "fetch" if fetch else e.get("todo") or "check"
                e.pop("verified", None)
            self.save()
        self.wake_copy.set()

    def stop_checks(self) -> None:
        with self.lock:
            for e in self.entries:
                e.pop("todo", None)
            self.checks.update(done=0, wait=0.0, error="")
            self.save()

    def compare(self, entry: dict) -> str:
        """Read an album back from the shared folder. Returns what is wrong, or "" if it is all there."""
        from . import smbcopy
        with self.lock:
            folder, names, local = entry["folder"], list(entry["files"].values()), entry["local"]
            known = dict(entry.get("sums") or {})
            sizes = [(MUSIC / folder / n).stat().st_size for n in names] if local else []
        meter, shown = Meter(), [0.0]
        total = sum(sizes) or None

        def got(n: int) -> None:
            meter.add(n)
            now = time.monotonic()
            if now - shown[0] >= 1:
                shown[0] = now
                self.checking = {**(self.checking or {}), "mbps": round(meter.rate / 1e6, 1),
                                 "percent": min(100, round(meter.total / total * 100)) if total else None}
                self.push()

        if not local and not known:
            return "The panel has no copy or checksum left to compare with"
        sums = {}
        with smbcopy.Share(self.smb) as share:
            for i, name in enumerate(names, 1):
                self.checking = {**(self.checking or {}), "album": entry["meta"]["album"], "file": i, "files": len(names)}
                self.push()
                if local:
                    src = MUSIC / folder / name
                    if damaged(src):
                        return f"{name} is damaged on the panel. Import this disc again"
                    want = digest(src)
                else:
                    want = known.get(name)
                there = share.digest(f"{folder}/{name}", got)
                if there is None:
                    return f"{name} is missing from the shared folder"
                if there != want:
                    return f"{name} is different on the shared folder"
                sums[name] = there
                if self.stop.is_set() or not entry.get("todo"):
                    return "Stopped"
        with self.lock:
            entry["sums"] = sums
        return ""

    def fetch_album(self, entry: dict) -> str:
        """Bring an album back from the shared folder, so it can be edited. Returns what went wrong."""
        from . import smbcopy
        folder, names, sums = entry["folder"], list(entry["files"].values()), entry.get("sums") or {}
        need = int((entry.get("stats") or {}).get("size_mb", 0) * 1e6) + 500_000_000
        if shutil.disk_usage(MUSIC).free < need:
            return "Not enough free space on the panel"
        meter, shown = Meter(), [0.0]

        def got(n: int) -> None:
            meter.add(n)
            now = time.monotonic()
            if now - shown[0] >= 1:
                shown[0] = now
                self.checking = {**(self.checking or {}), "mbps": round(meter.rate / 1e6, 1)}
                self.push()

        tmp = WORK / f"back-{entry['id']}"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        try:
            with smbcopy.Share(self.smb) as share:
                for i, name in enumerate(names, 1):
                    self.checking = {**(self.checking or {}), "file": i, "files": len(names)}
                    self.push()
                    if share.size(f"{folder}/{name}") is None:
                        return f"{name} is missing from the shared folder"
                    have = share.get(f"{folder}/{name}", tmp / name, got)
                    if sums.get(name, have) != have or damaged(tmp / name):
                        return f"{name} doesn't match the song that was imported"
                    if self.stop.is_set() or not entry.get("todo"):
                        return "Stopped"
            with self.lock:
                dest = MUSIC / folder
                dest.mkdir(parents=True, exist_ok=True)
                for name in names:
                    (tmp / name).replace(dest / name)
                if entry["cover"] and (COVERS / entry["cover"]).exists():
                    shutil.copyfile(COVERS / entry["cover"], dest / f"cover{Path(entry['cover']).suffix}")
                entry["local"] = True
            return ""
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def check_album(self, entry: dict) -> None:
        from . import smbcopy
        with self.lock:
            edit, free, fetch = entry.get("edit", 0), entry["todo"] == "free", entry["todo"] == "fetch"
            copied = entry["smb"]["state"] == "done"
            why = "" if copied else "Not on the shared folder yet" + (
                f": {entry['smb']['error']}" if entry["smb"].get("error") else "")
        self.checking = {"album": entry["meta"]["album"]}
        if copied:
            try:
                why = self.fetch_album(entry) if fetch else self.compare(entry)
                if why and free and "shared folder" in why:  # the panel's copy is fine: send it again, once
                    self.copy_album(entry, then_free=False)
                    self.copying = None
                    why = self.compare(entry) if entry["smb"]["state"] == "done" else entry["smb"]["error"]
            except Exception as e:  # the server went away: keep everything, try again later
                log.warning("Checking the shared folder: %s", e)
                self.checks.update(error=smbcopy.friendly(e), wait=time.time() + 60)
                self.push()
                return
        with self.lock:
            self.checks["error"] = ""
            if entry not in self.entries or not entry.get("todo"):
                return
            if entry.get("edit", 0) != edit:
                return  # changed meanwhile: it is copied and checked again
            entry.pop("todo")
            self.checks["done"] += 1
            entry["verified"] = {"ok": not why, "error": why, "at": int(time.time())}
            if not why and free and entry["local"]:
                folder = entry["folder"]
                for n in entry["files"].values():
                    (MUSIC / folder / n).unlink(missing_ok=True)
                entry["local"] = False
                self.tidy(folder)
            self.save()

    def copy_loop(self) -> None:
        while not self.stop.is_set():
            self.wake_copy.wait(15)
            self.wake_copy.clear()
            while not self.stop.is_set() and self.smb["enabled"]:
                with self.lock:
                    now = time.time()
                    entry = next((e for e in self.entries if e["status"] == "library" and e["local"]
                                  and e["smb"]["state"] in ("pending", "error") and e["smb"].get("next", 0) <= now), None)
                if not entry:
                    break
                try:
                    self.copy_album(entry)
                except Exception as e:
                    log.exception("Shared folder copy")
                    self.copy_failed(entry, "error", str(e))
                self.copying = None
                self.push()
            # Then the checks, one album at a time, so new albums still get copied in between.
            while not self.stop.is_set() and self.smb["enabled"] and self.checks["wait"] <= time.time():
                with self.lock:
                    entry = next((e for e in self.entries if e.get("todo")), None)
                    busy = any(e["status"] == "library" and e["local"] and e["smb"]["state"] == "pending" for e in self.entries)
                if not entry or busy:
                    if busy:
                        self.wake_copy.set()
                    break
                try:
                    self.check_album(entry)
                except Exception as e:
                    log.exception("Checking an album")
                    with self.lock:
                        entry.pop("todo", None)
                        entry["verified"] = {"ok": False, "error": str(e), "at": int(time.time())}
                        self.save()
                self.checking = None
                self.push()

    def copy_failed(self, entry: dict, state: str, why: str) -> None:
        with self.lock:
            s = entry["smb"]
            s["tries"] = s.get("tries", 0) + 1
            s.update(state=state, error=why, next=time.time() + min(900, 30 * 2 ** min(s["tries"], 5)))
            self.save()

    def copy_album(self, entry: dict, then_free: bool = True) -> None:
        from . import smbcopy  # only needed when a shared folder is used
        smb = entry["smb"]
        with self.lock:
            edit = entry.get("edit", 0)
            folder, title = entry["folder"], entry["meta"]["album"]
            todo = [MUSIC / folder / n for n in entry["files"].values()]
            todo += [c for c in (MUSIC / folder / "cover.jpg", MUSIC / folder / "cover.png") if c.exists()]
        sent: list[str] = []
        stuck: list[str] = []  # old files the server wouldn't let us remove
        meter, shown = Meter(), [0.0]
        total = sum(p.stat().st_size for p in todo if p.exists()) or 1

        def moved(n: int) -> None:
            meter.add(n)
            now = time.monotonic()
            if now - shown[0] < 1:
                return
            shown[0] = now
            self.copying = {**(self.copying or {}), "percent": min(100, round(meter.total / total * 100)),
                            "mb": round(meter.total / 1e6), "total_mb": round(total / 1e6),
                            "mbps": round(meter.rate / 1e6, 1), "elapsed": round(meter.elapsed),
                            "eta": round((total - meter.total) / meter.rate) if meter.rate else None}
            self.push()

        try:
            with smbcopy.Share(self.smb) as share:
                if smb.get("at") != share.root:  # a new shared folder: nothing of ours is there yet
                    smb.update(at=share.root, files=[])
                with self.lock:  # files this app put there, for any disc: safe to replace
                    ours = {f.casefold() for e in self.entries if e["smb"].get("at") == share.root
                            for f in e["smb"]["files"]}
                for i, src in enumerate(todo, 1):
                    self.copying = {**(self.copying or {}), "album": title, "file": i, "files": len(todo)}
                    self.push()
                    rel = f"{folder}/{src.name}"
                    if src.stem == "cover" and rel.casefold() not in ours and share.size(rel) is not None:
                        continue  # a picture is already there (another disc of the same set, or your own)
                    share.put(src, rel, replace=bool(smb.get("replace")) or rel.casefold() in ours, sent=moved)
                    sent.append(rel)
                    with self.lock:
                        if rel.casefold() not in {f.casefold() for f in smb["files"]}:
                            smb["files"].append(rel)
                            self.save()
                    if self.stop.is_set():
                        return
                now = {f.casefold() for f in sent}
                if entry.get("edit", 0) == edit:
                    for old in [f for f in smb["files"] if f.casefold() not in now]:  # names from before an edit
                        with self.lock:
                            heir = next((e for e in self.entries if e is not entry and e["status"] == "library" and any(
                                f"{e['folder']}/{n}".casefold() == old.casefold() for n in e["files"].values())), None)
                            if heir:  # discs traded places: that name now belongs to another disc
                                if heir["smb"].get("at") != share.root:
                                    heir["smb"].update(at=share.root, files=[])
                                heir["smb"]["files"].append(old)
                                continue
                        try:
                            share.delete(old)
                        except smbcopy.Denied as e:  # the album itself is there; don't copy it all again
                            log.warning("Shared folder: %s", e)
                            stuck.append(old)
        except smbcopy.Conflict as e:
            return self.copy_failed(entry, "conflict", f"A different file is already there: {e}")
        except FileNotFoundError as e:
            if entry.get("edit", 0) != edit:
                return  # renamed while copying: it is still marked pending, so it goes again
            return self.copy_failed(entry, "error", f"Missing file: {e.filename or e}")
        except Exception as e:
            return self.copy_failed(entry, "error", smbcopy.friendly(e))
        with self.lock:
            if entry not in self.entries or entry.get("edit", 0) != edit:
                return
            smb.update(state="done", error="", tries=0, replace=False, files=sent + stuck, copied=int(time.time()),
                       stats={"seconds": round(meter.elapsed, 1), "mb": round(meter.total / 1e6, 1),
                              "mbps": round(meter.total / 1e6 / max(0.1, meter.elapsed), 1)})
            if then_free and not self.smb["keep_local"]:
                entry["todo"] = "free"  # deleted from the panel once it has been checked
            self.save()
        if stuck:
            self.alert("Old files left on the shared folder", f"“{title}” is copied, but the server wouldn't let the panel "
                       f"delete {len(stuck)} old file{'s' * (len(stuck) > 1)}.", "warn", 30)

    # Start / stop -------------------------------------------------------------
    def start(self, version: str) -> None:
        cdmeta.agent["version"] = version
        self.load()
        self.push()
        for fn in (self.drive_loop, self.copy_loop):
            t = threading.Thread(target=fn, daemon=True, name=fn.__name__)
            t.start()
            self.threads.append(t)

    def shutdown(self) -> None:
        self.stop.set()
        self.cancel.set()
        self.wake_copy.set()
        for t in self.threads:
            t.join(5)

    def listing(self) -> list[dict]:
        hide = ("toc", "discid", "seconds", "sums")
        with self.lock:
            out = [{**{k: v for k, v in e.items() if k not in hide}, "count": len(e["seconds"]),
                    "suggest": [{k: s[k] for k in ("key", "label")} for s in self.suggestions(e)]
                    if e["status"] == "review" and not e.get("check") else [],
                    "smb": {k: e["smb"].get(k) for k in ("state", "error", "stats")}} for e in reversed(self.entries)]
            return json.loads(json.dumps(out))


importer = Importer()
