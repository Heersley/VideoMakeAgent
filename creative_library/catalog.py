"""Small local collection. No network client, embeddings, model or Critic dependency."""

import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from creative_library.media import interval, timing
from tools.locate import PathUnresolved, SourceChanged, SourceUnavailable, locate, record
from tools.text_review import sha256

DEFAULT_ROOT = Path(".local/creative")
SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    digest TEXT PRIMARY KEY, path TEXT NOT NULL, work TEXT NOT NULL,
    title TEXT NOT NULL, source TEXT NOT NULL, summary TEXT NOT NULL, annotator TEXT NOT NULL,
    origin TEXT NOT NULL CHECK (origin IN ('local','external')),
    visibility TEXT NOT NULL CHECK (visibility IN ('private','public')),
    fps REAL NOT NULL, frames INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS shots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    digest TEXT NOT NULL REFERENCES videos ON DELETE CASCADE,
    first INTEGER NOT NULL, stop INTEGER NOT NULL, description TEXT NOT NULL,
    UNIQUE(digest,first,stop)
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    kind TEXT NOT NULL CHECK (kind IN ('preference','feedback','experience','inference')),
    scope TEXT NOT NULL, body TEXT NOT NULL, source TEXT NOT NULL,
    supersedes INTEGER UNIQUE REFERENCES memories, withdrawn INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS approvals (
    shot INTEGER PRIMARY KEY REFERENCES shots ON DELETE CASCADE,
    tags TEXT NOT NULL, evidence TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def prepare(db):
    """Brings a library that is about to change up to this version. Reading takes an older one as it is."""
    db.executescript(SCHEMA)
    if "level" not in [column[1] for column in db.execute("PRAGMA table_info(memories)")]:
        db.execute("ALTER TABLE memories ADD COLUMN level TEXT CHECK (level IN ('must','aim','may'))")


@contextmanager
def library(root=DEFAULT_ROOT, *, create=False, readonly=False):
    """Read-only use neither writes rows nor adds tables to an older catalog."""
    root = Path(root)
    if create:
        root.mkdir(parents=True, exist_ok=True)
    path = (root / "catalog.sqlite").resolve()
    if not create and not path.is_file():
        raise ValueError("No local library here. Import a video or record a memory first.")
    if readonly:
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    else:
        db = sqlite3.connect(path)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        if not readonly:
            prepare(db)
        with db:
            yield db
    finally:
        db.close()


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected nonempty text")
    return value.strip()


def normalize(value):
    return unicodedata.normalize("NFKC", text(value)).casefold()


def work_key(value):
    return " ".join(normalize(value).split())


def rank(query, rows, fields, *, limit=10, offset=0):
    """Rank small collections in memory. Only supplied fields participate, even for scoring.
    limit=None keeps every hit."""
    query = normalize(query)
    if len(query) > 256 or not (limit is None or 1 <= limit <= 100) or not 0 <= offset:
        raise ValueError("Invalid search window")
    tokens = re.findall(r"[\u3400-\u9fff]+|[^\W\u3400-\u9fff_]+", query)
    terms = set()
    for token in tokens:
        if len(token) > 2 and "\u3400" <= token[0] <= "\u9fff":
            terms.update(token[i : i + 2] for i in range(len(token) - 1))
        else:
            terms.add(token)
    hits = []
    for row in rows:
        score = 0
        for field, weight in fields.items():
            if not row[field]:
                continue
            body = normalize(row[field])
            score += weight * (sum(t in body for t in terms) + 3 * (query in body))
        if score or query == "*":
            hits.append((score, row))
    hits.sort(key=lambda hit: -hit[0])
    return [row for _, row in hits[offset : None if limit is None else offset + limit]]


def _metadata(data, fps, count):
    if not isinstance(data, dict) or not {"work", "title", "source"} <= data.keys() <= {
        "work",
        "title",
        "source",
        "origin",
        "visibility",
        "summary",
        "annotator",
        "shots",
    }:
        raise ValueError("Check manifest fields, including work, title and source")
    origin = data.get("origin", "local")
    visibility = data.get("visibility", "private")
    if origin not in ("local", "external") or visibility not in ("private", "public"):
        raise ValueError("Invalid origin or visibility")
    meta = (
        work_key(data["work"]),
        text(data["title"]),
        text(data["source"]),
        text(data["summary"]) if "summary" in data else "",
        text(data.get("annotator", "unspecified")),
        origin,
        visibility,
    )
    shots = data.get("shots", [{"start": 0, "end": count / fps, "description": meta[1]}])
    if not isinstance(shots, list) or not shots:
        raise ValueError("Expected at least one shot")
    ranges = {}
    for item in shots:
        if not isinstance(item, dict) or set(item) != {"start", "end", "description"}:
            raise ValueError("Expected shot start, end and description")
        span = interval(item["start"], item["end"], fps, count)
        if span in ranges:
            raise ValueError("Duplicate frame range")
        ranges[span] = text(item["description"])
    return meta, [(*span, note) for span, note in sorted(ranges.items())]


def ingest(db, video, data, *, replace=False):
    """Index the original in place. Changes require explicit replacement of that digest.

    The same content with the same notes keeps its shot numbers wherever it is opened.
    Only when the stored location no longer leads to it here is the location updated.
    """
    video = Path(video).resolve(strict=True)
    fps, count = timing(video)
    meta, rows = _metadata(data, fps, count)
    digest = sha256(video)
    values = (digest, record(video), *meta, fps, count)
    with db:
        old = db.execute("SELECT * FROM videos WHERE digest=?", (digest,)).fetchone()
        if old:
            existing = [
                tuple(r)
                for r in db.execute(
                    "SELECT first,stop,description FROM shots WHERE digest=? ORDER BY first,stop",
                    (digest,),
                )
            ]
            if tuple(old)[2:] == values[2:] and existing == rows:
                result = {"digest": digest, "shots": len(rows), "changed": False}
                try:
                    locate(old["path"], digest)
                except (PathUnresolved, SourceUnavailable, SourceChanged):
                    db.execute("UPDATE videos SET path=? WHERE digest=?", (values[1], digest))
                    result.update(changed=True, relocated=True)
                return result
            if not replace:
                raise ValueError(
                    "Already indexed with different metadata. Use --replace to reindex."
                )
            db.execute("DELETE FROM videos WHERE digest=?", (digest,))
        db.execute("INSERT INTO videos VALUES (?,?,?,?,?,?,?,?,?,?,?)", values)
        db.executemany(
            "INSERT INTO shots(digest,first,stop,description) VALUES (?,?,?,?)",
            [(digest, *r) for r in rows],
        )
    return {"digest": digest, "shots": len(rows), "changed": True}


def search(db, query, *, work=None, limit=10, offset=0):
    key = work_key(work) if work else None
    rows = db.execute(
        """
        SELECT id AS shot,work,title,description,first/fps AS start,stop/fps AS end,
               summary,source,annotator,visibility,origin
        FROM shots JOIN videos USING(digest) WHERE (? IS NULL OR work=?)
        ORDER BY id""",
        (key, key),
    )
    return rank(
        query,
        map(dict, rows),
        {"description": 4, "title": 2, "summary": 1, "work": 1},
        limit=limit,
        offset=offset,
    )


def shot(db, shot_id):
    row = db.execute(
        "SELECT * FROM shots JOIN videos USING(digest) WHERE id=?", (shot_id,)
    ).fetchone()
    if not row:
        raise ValueError("Unknown shot")
    return {**dict(row), "path": locate(row["path"], row["digest"])}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))
