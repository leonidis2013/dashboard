"""Album names and cover pictures: MusicBrainz and the Cover Art Archive (free, no account)."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

MB = "https://musicbrainz.org/ws/2"
CAA = "https://coverartarchive.org"
VARIOUS = "89ad4ac3-39f7-470e-963a-56509c546377"
MAX_COVER = 15 * 1024 * 1024
agent = {"version": "dev"}
_lock = threading.Lock()
_last = [0.0]


class LookupFailed(Exception):
    """The service couldn't be reached (as opposed to: it has never heard of this disc)."""


def _get(url: str, limit: int = 20 * 1024 * 1024, timeout: float = 20) -> bytes | None:
    """GET; None when there is no such thing (404)."""
    req = urllib.request.Request(url, headers={
        "User-Agent": f"dashboard/{agent['version']} ( https://github.com/leonidis2013/dashboard )"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read(limit + 1)
                return data if len(data) <= limit else None
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                return None
            err: Exception = e
        except (OSError, ValueError) as e:  # URLError and timeouts are OSErrors
            err = e
        if attempt < 3:
            time.sleep(1.5 * (attempt + 1))
    raise LookupFailed(str(getattr(err, "reason", "") or err))


def _mb(path: str, **params) -> dict | None:
    params["fmt"] = "json"
    url = f"{MB}/{path}?" + urllib.parse.urlencode(params, safe="+")
    with _lock:  # MusicBrainz allows one request per second
        time.sleep(max(0.0, _last[0] + 1.1 - time.monotonic()))
        try:
            raw = _get(url)
        finally:
            _last[0] = time.monotonic()
    try:
        return json.loads(raw) if raw else None
    except ValueError as e:
        raise LookupFailed("unexpected answer from MusicBrainz") from e


def _credit(ac: list | None) -> str:
    return "".join((c.get("name") or c.get("artist", {}).get("name", "")) + (c.get("joinphrase") or "")
                   for c in ac or []).strip()


def _meta(rel: dict, medium: dict) -> dict:
    """One release + one of its discs, in the shape the rest of the app uses."""
    rg = rel.get("release-group") or {}
    artist = _credit(rel.get("artist-credit")) or "Unknown Artist"
    various = any((c.get("artist") or {}).get("id") == VARIOUS for c in rel.get("artist-credit") or [])
    tracks = []
    for t in medium.get("tracks") or []:
        ac = t.get("artist-credit") or (t.get("recording") or {}).get("artist-credit")
        ms = t.get("length") or (t.get("recording") or {}).get("length")
        tracks.append({"title": t.get("title") or (t.get("recording") or {}).get("title") or "",
                       "artist": _credit(ac) or artist, "seconds": round(ms / 1000) if ms else None})
    year = (rg.get("first-release-date") or rel.get("date") or "")[:4]
    return {"artist": artist, "album": rel.get("title") or "Unknown Album", "year": year,
            "disc": medium.get("position") or 1, "discs": len(rel.get("media") or []) or 1,
            "disc_title": medium.get("title") or "", "compilation": various,
            "mbid": rel.get("id") or "", "rgid": rg.get("id") or "",
            "country": rel.get("country") or "", "date": rel.get("date") or "",
            "format": medium.get("format") or "", "disambiguation": rel.get("disambiguation") or "",
            "front": bool((rel.get("cover-art-archive") or {}).get("front")),
            "status": rel.get("status") or "", "tracks": tracks}


def _norm(s: str) -> str:
    return re.sub(r"\W+", "", s.casefold())


def _rank(m: dict, country: str) -> tuple:
    return (m["status"] != "Official", m["country"] != country, not m["front"], m["date"] or "9999")


def _fits(m: dict, seconds: list[int], slack: int) -> bool:
    return len(m["tracks"]) == len(seconds) and all(
        t["seconds"] is not None and abs(t["seconds"] - s) <= slack for t, s in zip(m["tracks"], seconds))


def lookup(discid: str, toc_query: str, seconds: list[int], country: str = "US",
           started: dict[str, set[int]] | None = None) -> dict:
    """Identify a disc.

    Returns {"sure": bool, "candidates": [meta, ...]}, best guess first. "sure" means it can
    be filed without asking: everything that matches is the same album.

    started = multi-disc sets already begun, {release id: discs imported}. A disc that fits
    one of them goes there, so a set never ends up split over two editions.
    """
    data = _mb(f"discid/{discid}", toc=toc_query, inc="artist-credits+recordings+release-groups",
               cdstubs="no") or {}
    exact, close = [], []
    known = data.get("id") == discid  # MusicBrainz has this very disc, not just similar ones
    listed = any(m.get("discs") for r in data.get("releases") or [] for m in r.get("media") or [])
    for rel in data.get("releases") or []:
        for medium in rel.get("media") or []:
            m = _meta(rel, medium)
            if len(m["tracks"]) != len(seconds):
                continue
            if any(d.get("id") == discid for d in medium.get("discs") or []):
                exact.append(m)
            elif known and not listed and _fits(m, seconds, 6):
                exact.append(m)
            elif _fits(m, seconds, 6) or any(t["seconds"] is None for t in m["tracks"]):
                close.append(m)
    found = sorted(exact, key=lambda m: _rank(m, country)) or sorted(
        close, key=lambda m: (not _fits(m, seconds, 2), *_rank(m, country)))
    # A set that is already started and still lacks this disc wins.
    mates = [m for m in found if m["discs"] > 1 and m["disc"] not in (started or {}).get(m["mbid"], {m["disc"]})]
    if mates and (exact or _fits(mates[0], seconds, 2)):
        return {"sure": True, "candidates": (mates + [m for m in found if m not in mates])[:12]}
    # Same track lengths but no exact ID: only trust it when there are enough tracks to be sure.
    sure = bool(exact) or (len(seconds) >= 6 and bool(found) and all(_fits(m, seconds, 2) for m in found))
    albums = {(_norm(m["artist"]), _norm(m["album"]), m["disc"]) for m in found}
    return {"sure": sure and len(albums) == 1, "candidates": found[:12]}


def next_in_set(mbids: list[str], started: dict[str, set[int]], seconds: list[int]) -> dict:
    """A disc nobody has registered may still belong to a set that is already begun: look for
    a disc of those sets, not imported yet, with the same track lengths."""
    found = []
    for mbid in mbids[:3]:
        rel = _mb(f"release/{mbid}", inc="artist-credits+recordings+release-groups") or {}
        for medium in rel.get("media") or []:
            m = _meta(rel, medium)
            if m["disc"] not in started.get(mbid, set()) and _fits(m, seconds, 6):
                found.append(m)
    return {"sure": len(found) == 1 and len(seconds) >= 4 and _fits(found[0], seconds, 3), "candidates": found}


def search(text: str, seconds: list[int], country: str = "US") -> list[dict]:
    """Search by words (artist, album) or by the barcode number on the case."""
    digits = re.sub(r"[\s-]", "", text)
    if re.fullmatch(r"\d{8,14}", digits):
        query = f"barcode:{digits}"
    else:
        words = re.sub(r'([+\-&|!(){}\[\]^"~*?:\\/])', r"\\\1", text.strip())
        query = f"({words}) AND tracksmedium:{len(seconds)}"
    hits = (_mb("release", query=query, limit="8") or {}).get("releases") or []
    out = []
    for h in hits[:6]:
        rel = _mb(f"release/{h['id']}", inc="artist-credits+recordings+release-groups")
        for medium in (rel or {}).get("media") or []:
            if len(medium.get("tracks") or []) == len(seconds):
                out.append(_meta(rel, medium))
    return sorted(out, key=lambda m: (not _fits(m, seconds, 4), *_rank(m, country)))


def image_type(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return None


def cover(meta: dict) -> bytes | None:
    for kind, key in (("release", "mbid"), ("release-group", "rgid")):
        if not meta.get(key):
            continue
        for size in ("front-1200", "front-500"):
            data = _get(f"{CAA}/{kind}/{meta[key]}/{size}", MAX_COVER, 40)
            if data and image_type(data):
                return data
    return None
