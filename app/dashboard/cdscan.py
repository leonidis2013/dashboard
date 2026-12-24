"""Reads the track list from a photo of a CD case. Runs on the panel; nothing is sent anywhere.

Case photos are hard to read: colored print on a colored background, plus glare. So the
photo is cleaned up in several different ways, each version is read by Tesseract, and the
readings vote on every track. Knowing how many tracks the disc has throws out most mistakes.
"""
from __future__ import annotations

import csv
import difflib
import io
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageChops, ImageFilter, ImageOps

WIDTH = 2200
Image.MAX_IMAGE_PIXELS = 80_000_000

NUMBERED = re.compile(r"^\W{0,3}([0-9OoIl|]{1,2})\s?([.,:;)\-–]*)\s*(.*)$")
LENGTH = re.compile(r"[\s.\-–(\[]*\b\d{1,2}[:.]\d{2}\b[)\]]?\s*$")
JUNK = re.compile(r"www|http|@|\.com|\.org|copyright|©|℗|all rights|unauthori[sz]ed|duplication|printed in|"
                  r"manufactured|distributed|phone|e-?mail|website|records?\b.*\binc|total time", re.I)
NAME = r"([A-Z][\w.'’\-]+(?:\s+(?:[A-Z&][\w.'’\-]*|and|of|the)){0,4})"
ARTIST = re.compile(r"\b(?i:lead vocals?|vocals?|performed|sung|recorded|artist)\b[^.]{0,20}?(?i:\bby|:)\s+" + NAME)


class Unreadable(Exception):
    pass


def _colors(im: Image.Image) -> list[Image.Image]:
    """Colored print with the glare taken out: glare is white, so it adds the same to every
    color and disappears when one color is subtracted from another."""
    red, green, blue = im.split()
    out = []
    for a, b in ((red, blue), (green, blue), (red, green)):
        diff = ImageChops.subtract(a, b, scale=2, offset=128).filter(ImageFilter.MedianFilter(5))
        low, high = diff.getextrema()
        if high - low < 24:
            continue  # this pair of colors is the same everywhere: nothing printed in it
        around = diff.filter(ImageFilter.BoxBlur(40))
        for x, y in ((around, diff), (diff, around)):  # print darker, or lighter, than the card
            ink = ImageChops.subtract(x, y)
            top = max(12, _percentile(ink, 0.985))
            out.append(ink.point(lambda v, t=top: 255 - min(255, round(v * 255 / t))))
    return out


def _percentile(im: Image.Image, share: float) -> int:
    hist, want, seen = im.histogram(), share * im.width * im.height, 0
    for v, n in enumerate(hist):
        seen += n
        if seen >= want:
            return v
    return 255


def _versions(im: Image.Image) -> list[Image.Image]:
    """The same photo, cleaned up in different ways."""
    out = []
    for band in im.split():
        smooth = band.filter(ImageFilter.MedianFilter(5))
        for radius, bias in ((30, 8), (18, 5)):
            around = smooth.filter(ImageFilter.BoxBlur(radius))
            dark = ImageChops.subtract(around, smooth)   # darker than its surroundings
            light = ImageChops.subtract(smooth, around)  # lighter than its surroundings
            out.append(dark.point(lambda v, b=bias: 0 if v > b else 255))
            if radius == 30:
                out.append(light.point(lambda v, b=bias + 4: 0 if v > b else 255))
    out.append(ImageOps.autocontrast(ImageOps.grayscale(im)))
    return out + _colors(im)


def _read(im: Image.Image, mode: int) -> list[dict]:
    """Lines of text with how sure Tesseract is of each (0-100)."""
    buf = io.BytesIO()
    im.save(buf, "PNG", compress_level=1)
    try:
        p = subprocess.run(["tesseract", "-", "-", "--psm", str(mode), "-l", "eng", "tsv"], input=buf.getvalue(),
                           capture_output=True, timeout=90, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    except (OSError, subprocess.TimeoutExpired):
        return []
    lines: dict[tuple, dict] = {}
    for r in csv.DictReader(io.StringIO(p.stdout.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE):
        word = (r.get("text") or "").strip()
        if not word or float(r["conf"]) < 0:
            continue
        ln = lines.setdefault((r["block_num"], r["par_num"], r["line_num"]), {"words": []})
        ln["words"].append((word, float(r["conf"]), int(r["left"]), int(r["height"]), int(r["top"]), int(r["width"])))
    return list(lines.values())


def _tidy(words: list[tuple], floor: float = 45) -> tuple[str, float]:
    """Join a line's words, dropping the specks glare leaves at its ends."""
    words = list(words)
    for i in range(1, len(words)):  # a wide gap means the rest is something else on the card
        prev, w = words[i - 1], words[i]
        if len(w) > 5 and w[2] - prev[2] - prev[5] > 2.5 * max(prev[3], w[3]):
            words = words[:i]
            break
    while words and (not re.search(r"\w", words[-1][0]) and words[-1][0] not in ("!", "?", ")") or words[-1][1] < floor):
        words.pop()
    text = " ".join(w[0] for w in words)
    text = re.sub(r"\s+([!?,.)])", r"\1", text.replace("|", "I"))
    text = LENGTH.sub("", text).strip(" .-–—_~=*»«<>:;,")
    return text, sum(w[1] * len(w[0]) for w in words) / max(1, sum(len(w[0]) for w in words))


def _number(s: str) -> int:
    s = re.sub("[Oo]", "0", re.sub(r"[Il|]", "1", s))
    return int(s) if s.isdigit() else 0


def _tracks(lines: list[dict], count: int) -> dict[int, tuple]:
    """Numbered lines -> {track: (title, score, middle of the row, left edge, letter height)}."""
    found: dict[int, tuple] = {}
    for ln in lines:
        words = ln["words"]
        # The number can follow a few specks of noise at the start of the line.
        for i in range(min(len(words), 12)):
            m = NUMBERED.match(words[i][0])
            if not m or not 1 <= _number(m[1]) <= count or (not m[2] and i and words[i][1] < 60):
                continue
            rest = ([(m[3], *words[i][1:])] if m[3] else []) + words[i + 1:]
            title, conf = _tidy(rest)
            if len(re.sub(r"\W", "", title)) < 2 or conf < 40 or JUNK.search(title):
                continue
            n = _number(m[1])
            if n not in found or conf > found[n][1]:
                w = rest[0] if not m[3] or len(rest) < 2 else rest[1]
                found[n] = (title, conf, w[4] + w[3] / 2, rest[0][2], w[3])
            break
    return found


def _rows(hits: list[tuple[int, tuple]], count: int):
    """Where each track's row is, if the list is evenly spaced: (row -> y, spacing, left edge)."""
    best: tuple = (0, None)
    for n1, a in hits:
        for n2, b in hits:
            if n2 <= n1:
                continue
            gap = (b[2] - a[2]) / (n2 - n1)
            if gap < 12:
                continue
            fits = [(n, h) for n, h in hits if abs(a[2] + (n - n1) * gap - h[2]) < 0.28 * gap]
            score = len({n for n, _ in fits}) * 1000 + sum(h[1] for _, h in fits) / 100
            if score > best[0]:
                best = (score, fits)
    fits = best[1]
    if not fits or len({n for n, _ in fits}) < max(3, count * 0.4):
        return None
    # Straight line through the rows that agree.
    k = len(fits)
    mx, my = sum(n for n, _ in fits) / k, sum(h[2] for _, h in fits) / k
    gap = sum((n - mx) * (h[2] - my) for n, h in fits) / sum((n - mx) ** 2 for n, _ in fits)
    lefts = sorted(h[3] for _, h in fits)
    return (lambda n: my + (n - mx) * gap), gap, lefts[0], lefts[len(lefts) // 2]


def _strip(im: Image.Image, box: tuple) -> tuple[str, float, bool] | None:
    """Read one row on its own: (title, score, whether something unreadable follows it)."""
    lines = _read(ImageOps.expand(im.crop(box), 20, 255 if im.mode == "L" else (255, 255, 255)), 7)
    words = [w for ln in lines for w in ln["words"]]
    while words and (words[0][1] < 35 or re.fullmatch(r"\W*[0-9OoIl|]{0,2}\W*", words[0][0]) and words[0][0] not in ("I", "O")):
        words.pop(0)
    title, conf = _tidy(words, 25)
    kept = len(title.split())
    end = words[min(kept, len(words)) - 1] if words and kept else None
    cut = bool(end) and any(w[2] - end[2] - end[5] < 2.2 * end[3] and re.search(r"\w", w[0]) for w in words[kept:kept + 1])
    return (title, conf, cut) if len(re.sub(r"\W", "", title)) > 1 and conf >= 30 and not JUNK.search(title) else None


def _key(s: str) -> str:
    return re.sub(r"\W+", "", s.casefold())


def _vote(options: list[tuple[str, float]]) -> tuple[str, bool]:
    """Best reading of one title, and whether the readings agree on it."""
    def like(a: str, b: str) -> float:
        """How well b backs up a. A reading cut short by glare still backs the full title."""
        a, b = _key(a), _key(b)
        same = difflib.SequenceMatcher(None, a, b).ratio()
        return max(same, 0.985 if len(b) >= 4 and a.startswith(b) else 0) ** 3

    def score(o: tuple[str, float]) -> float:
        return sum(c * like(o[0], t) for t, c in options) * (0.4 + o[1] / 160)

    title = max(options, key=score)[0]
    # Same letters, but some readings lose the spaces: keep the one with sensible spacing.
    twins = [o for o in options if _key(o[0]) == _key(title)]
    title = max(twins, key=lambda o: sum(c for t, c in twins if t == o[0]) + 15 * o[0].count(" "))[0]
    longer = any(len(_key(t)) > len(_key(title)) + 2 and _key(t).startswith(_key(title)) and c > 20 for t, c in options)
    return title, len(twins) >= 3 and not longer and len(twins) >= len(options) * 0.3


def _artist(readings: list[list[dict]]) -> str:
    votes: dict[str, float] = {}
    for lines in readings:
        for ln in lines:
            text, conf = _tidy(ln["words"])
            m = ARTIST.search(text)
            if m and conf > 55:
                name = re.sub(r"\s+(and|of|the|&)$", "", m[1]).strip(" .,")
                votes[name] = votes.get(name, 0) + conf
    return max(votes, key=votes.get) if votes else ""


def _headings(readings: list[list[dict]], titles: list[str]) -> list[str]:
    """Short, clearly read lines that aren't tracks: possible album names, biggest print first."""
    best: dict[str, tuple[str, float]] = {}
    skip = {_key(t) for t in titles}
    for lines in readings:
        for ln in lines:
            words = list(ln["words"])
            while words and (words[0][1] < 70 or len(re.sub(r"\W", "", words[0][0])) < 2 and words[0][0] not in ("A", "I")):
                words.pop(0)
            text, conf = _tidy(words, 70)
            k = _key(text)
            if conf < 80 or len(k) < 5 or sum(c.isdigit() for c in k) > 4 or len(text) > 60 or JUNK.search(text) or ARTIST.search(text) \
                    or NUMBERED.match(text) or any(k in s or s in k for s in skip if s):
                continue
            size = sorted(w[3] for w in ln["words"])[len(ln["words"]) // 2]
            if k not in best or size * conf > best[k][1]:
                best[k] = (text, size * conf)
    whole = {k: v for k, v in best.items() if not any(k != o and k in o for o in best)}  # drop fragments
    return [t for t, _ in sorted(whole.values(), key=lambda v: -v[1])][:4]


def read_case(photo: bytes, count: int, tell=lambda percent, text, found: None) -> dict:
    """tell(percent, what is happening, tracks found so far) is called along the way.

    {"tracks": [{"title", "sure"}, ...], "found", "artist", "headings"}; unread titles are empty."""
    try:
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(photo))).convert("RGB")
    except Exception as e:
        raise Unreadable("That picture can't be opened") from e
    tell(3, "Cleaning up the photo", 0)
    im = im.resize((WIDTH, max(1, round(im.height * WIDTH / im.width))), Image.LANCZOS)
    jobs = [(v, 6) for v in _versions(im)]
    jobs += [(v, 4) for v, _ in jobs[:7:3]]
    with ThreadPoolExecutor(min(3, os.cpu_count() or 1)) as pool:
        readings, seen = [], set()
        for lines in pool.map(lambda j: _read(*j), jobs):
            readings.append(lines)
            seen |= set(_tracks(lines, count))
            tell(5 + round(50 * len(readings) / len(jobs)), "Looking for the track list", len(seen))
    hits = [(n, h) for lines in readings for n, h in _tracks(lines, count).items()]
    options: dict[int, list] = {}
    cuts: dict[int, list[bool]] = {}
    rows = _rows(hits, count)
    if rows:
        # The list is evenly spaced, so every row's place is known, even one hidden by glare.
        # Numbers misread elsewhere on the card fall out; each row is then read on its own.
        at, gap, _, left = rows
        hits = [(n, h) for n, h in hits if abs(at(n) - h[2]) < 0.3 * gap]
        height = sorted(h[4] for _, h in hits)[len(hits) // 2]
        half = min(0.62 * gap, max(1.1 * height, 0.45 * gap))
        strips = [(n, v, (max(0, int(left - 0.25 * height)), max(0, int(at(n) - half)), im.width, min(im.height, int(at(n) + half))))
                  for n in range(1, count + 1) if -half < at(n) < im.height for v, _ in jobs[:-3]]
        strips = [t for t in strips if t[2][3] - t[2][1] > 8]
        with ThreadPoolExecutor(os.cpu_count() or 1) as pool:
            got = []
            for k, ((n, v, _), hit) in enumerate(zip(strips, pool.map(lambda t: _strip(t[1], t[2]), strips)), 1):
                if hit:
                    got.append((n, id(v), hit))
                    seen.add(n)
                tell(55 + round(43 * k / len(strips)), f"Reading track {n} of {count}", len(seen))
        # Not every clean-up suits every card. Only the ones that read this card best get a vote.
        merit: dict[int, float] = {}
        for _, v, (title, conf, _) in got:
            merit[v] = merit.get(v, 0) + max(0, conf - 40) * min(12, len(_key(title)))
        top = sorted(merit, key=merit.get, reverse=True)[:7]
        for n, v, (title, conf, cut) in got:
            if v in top:
                cuts.setdefault(n, []).append(cut)
                options.setdefault(n, []).append((title, conf * (0.6 + 0.4 * merit[v] / (merit[top[0]] or 1))))
    for n, h in hits:  # whole-page readings: a lighter vote, more so when the row was read on its own
        options.setdefault(n, []).append((h[0], h[1] * (0.4 if rows else 1)))
    tell(99, "Comparing the readings", len(options))
    tracks = []
    for n in range(1, count + 1):
        title, sure = _vote(options[n]) if n in options else ("", False)
        if sum(cuts.get(n, [])) >= max(2, 0.4 * len(cuts.get(n, []))):
            sure = False  # glare or a smudge right after it: the title may go on
        tracks.append({"title": title, "sure": sure})
    titles = [t["title"] for t in tracks if t["title"]]
    return {"tracks": tracks, "found": len(titles), "artist": _artist(readings), "headings": _headings(readings, titles)}
