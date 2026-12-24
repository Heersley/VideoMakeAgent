"""Films to learn from, our own among them, and what can be seen in them when. The collection keeps growing.

A film is indexed where it lies. Its original is hashed once, so it is found again after it was moved.
Descriptions say what is there, not how good it is: whoever wants to know that has to look.
"""

import json
import os
import re
import sqlite3
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from creative_library import meaning
from tools.locate import HOMES, PROJECT, digest, find, record

ROOT = PROJECT / ".local/creative"
NAME = "片库.sqlite"
LABEL = ".local/fonts/latin-modern/lmroman10-bold.otf"
SCHEMA = """
CREATE TABLE IF NOT EXISTS films(
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, about TEXT NOT NULL, origin TEXT NOT NULL,
    ours INTEGER NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE, seconds REAL NOT NULL);
CREATE TABLE IF NOT EXISTS shots(
    film INTEGER NOT NULL REFERENCES films, start REAL NOT NULL, stop REAL NOT NULL, what TEXT NOT NULL,
    drawn INTEGER NOT NULL DEFAULT 0,  -- 1: words on the screen, taken over from the render
    PRIMARY KEY(film, start, stop, drawn, what));
"""


@contextmanager
def library(root=ROOT):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / NAME)
    db.row_factory = sqlite3.Row
    try:
        db.executescript(SCHEMA)
        with db:
            yield db
    finally:
        db.close()


def clock(seconds):
    minutes, rest = divmod(round(seconds, 2), 60)
    return f"{int(minutes)}:{rest:05.2f}".rstrip("0").rstrip(".")


def moment(text):
    parts = text.strip().split(":")
    if not 1 <= len(parts) <= 3 or not all(re.fullmatch(r"\d+(?:\.\d+)?", p) for p in parts):
        raise ValueError(f"Not a time: {text!r}. Write 1:41 or 101.5")
    return sum(float(p) * 60**i for i, p in enumerate(reversed(parts)))


def span(text):
    ends = re.split(r"\s*[-–—~]\s*", text.strip())
    if len(ends) != 2 or not moment(ends[0]) < moment(ends[1]):
        raise ValueError(f"Not a span: {text!r}. Write 1:41-1:52")
    return moment(ends[0]), moment(ends[1])


def _run(tool, *args):
    exe = str(Path(os.getenv("FFMPEG_BIN", "")) / tool)
    done = subprocess.run([exe, *map(str, args)], cwd=PROJECT, stdin=subprocess.DEVNULL, capture_output=True)
    if done.returncode:
        raise RuntimeError(f"{tool}: {done.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return done.stdout.decode("utf-8", "replace")


def _drawn(path):
    """The sentences that a render put on the screen. Of a running number only the first value counts, of a sentence being typed only the whole."""
    try:
        cues = sorted(json.loads(path.with_name("drawn.json").read_bytes())["cues"], key=lambda c: c["start"])
    except (OSError, ValueError, KeyError):
        return
    seen = set()
    for cue, after in zip(cues, [*cues[1:], {"text": ""}]):
        words = re.sub(r"[\d.,+\-−%\s]+", "", cue["text"])
        typing = after["text"] != cue["text"] and after["text"].startswith(cue["text"])
        if len(words) >= 3 and words not in seen and not typing:
            seen.add(words)
            yield cue["start"], cue["end"], " ".join(cue["text"].split())


def add(db, path, title, about, origin):
    """Takes a film in, or corrects what is said about it. Returns its number."""
    path = Path(path).resolve(strict=True)
    place = record(path)
    if not place.startswith(tuple(f"{home}/" for home in HOMES)):
        raise ValueError(f"Move the film first: ours belong in {HOMES[0]}/, films by others in {HOMES[1]}/")
    mark = digest(path)
    old = db.execute("SELECT id FROM films WHERE sha256=?", (mark,)).fetchone()
    if old:
        number = old["id"]
        db.execute("UPDATE films SET title=?, about=?, origin=?, path=? WHERE id=?", (title, about, origin, place, number))
    else:
        length = float(_run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path))
        number = db.execute(
            "INSERT INTO films(title, about, origin, ours, path, sha256, seconds) VALUES (?,?,?,?,?,?,?)",
            (title, about, origin, place.startswith(f"{HOMES[0]}/"), place, mark, length),
        ).lastrowid
    db.execute("DELETE FROM shots WHERE film=? AND drawn=1", (number,))
    db.executemany("INSERT OR IGNORE INTO shots VALUES (?,?,?,?,1)", [(number, *cue) for cue in _drawn(path)])
    return number


def describe(db, number, lines):
    """Lines such as `1:41-1:52 高尔顿板，落珠`. The same span again replaces its text; without a text it is taken out."""
    length = film(db, number)["seconds"]
    for line in filter(str.strip, lines):
        when, _, what = line.strip().partition(" ")
        start, stop = span(when)
        if start >= length:
            raise ValueError(f"{when} lies behind the end of the film, {clock(length)}")
        db.execute("DELETE FROM shots WHERE film=? AND start=? AND stop=? AND drawn=0", (number, start, stop))
        if what.strip():
            db.execute("INSERT INTO shots VALUES (?,?,?,?,0)", (number, start, stop, what.strip()))


def films(db, *, external=False):
    return db.execute(f"SELECT * FROM films {'WHERE ours=0' if external else ''} ORDER BY id").fetchall()


def film(db, number, *, external=False):
    row = db.execute("SELECT * FROM films WHERE id=?", (number,)).fetchone()
    if row is None or external and row["ours"]:
        raise ValueError(f"There is no film {number}")
    return row


def shots(db, number, *, drawn=False):
    return db.execute("SELECT * FROM shots WHERE film=? AND drawn=? ORDER BY start, stop", (number, drawn)).fetchall()


def file(db, row):
    """The original. When it has been moved, the new place is written down."""
    path = find(row["path"], row["sha256"])
    if record(path) != row["path"]:
        db.execute("UPDATE films SET path=? WHERE id=?", (record(path), row["id"]))
    return path


def search(root, db, words, *, external=False):
    """Films and shots in which the words occur, those with most of them first. Then shots that say something similar in other words."""
    words = [w.lower() for w in words if w.strip()]
    if not words:
        return [], [], []
    hits = lambda *columns: " + ".join(f"(instr(lower({' || '.join(columns)}), ?) > 0)" for _ in words)
    only = "WHERE ours=0" if external else ""
    found = db.execute(f"SELECT *, {hits('title', 'about', 'origin')} AS hits FROM films {only} ORDER BY hits DESC, id", words)
    scenes = db.execute(
        f"SELECT shots.*, title, ours, {hits('what')} AS hits FROM shots JOIN films ON id = film {only} "
        "ORDER BY hits DESC, drawn, ours, film, start", words).fetchall()
    others = lambda drawn: [s for s in scenes if not s["hits"] and s["drawn"] == drawn]
    near = [s for drawn, count in ((0, 10), (1, 5)) for s in meaning.nearest(root, " ".join(words), others(drawn), lambda s: s["what"], count)]
    return [f for f in found if f["hits"]], [s for s in scenes if s["hits"]], near


def sheet(path, start, stop, out, count=12, across=4, width=448):
    """One picture with `count` moments between two times, read from left to right. Returns the times."""
    times = [start + (i + 0.5) * (stop - start) / count for i in range(count)]
    label = f",drawtext=fontfile={LABEL}:fontsize={width // 17}:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=6:x=8:y=8:text=" if (PROJECT / LABEL).is_file() else None
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        def grab(job):
            i, t = job
            shown = clock(round(t) if stop - start > 2 * count else t)  # far apart, whole seconds are enough
            text = label + "'" + shown.replace(":", r"\:") + "'" if label else ""
            _run("ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", 1, "-vf", f"scale={width}:-2{text}", Path(tmp) / f"{i:03d}.png")

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(grab, enumerate(times)))
        _run("ffmpeg", "-v", "error", "-y", "-i", Path(tmp) / "%03d.png", "-vf", f"tile={across}x{-(-count // across)}:padding=4", "-frames:v", 1, "-q:v", 3, out)
    return times


def clip(path, start, stop, out):
    """The span itself, moving and with its sound."""
    _run("ffmpeg", "-v", "error", "-y", "-ss", start, "-i", path, "-t", stop - start, "-vf", "scale='min(1280,iw)':-2", "-c:v", "libx264", "-crf", 20,
         "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-map_metadata", -1, out)
