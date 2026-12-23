"""Director-only notes. Corrections retain the original evidence and type."""

from creative_library.catalog import rank, text, work_key
from creative_library.consent import LEVELS

KINDS = ("preference", "feedback", "experience", "inference")
ACTIVE = "NOT EXISTS (SELECT 1 FROM memories n WHERE n.supersedes=m.id) AND m.withdrawn=0"


def _current(db, previous):
    row = db.execute(f"SELECT * FROM memories m WHERE m.id=? AND {ACTIVE}", (previous,)).fetchone()
    if row is None:
        raise ValueError("Unknown or inactive memory")
    return row


def remember(db, kind, scope, body, source, *, confirmed=False, supersedes=None, level=None):
    """Explicit attestation is required for durable preferences, including changes."""
    if kind not in KINDS or (kind == "preference") != (confirmed is True):
        raise ValueError("Only a user-confirmed preference takes --confirmed")
    if (kind == "preference") != (level in LEVELS):
        raise ValueError("A preference, and nothing else, needs a level: must, aim or may. The user decides which")
    scope = work_key(scope)
    if scope == "*" and kind != "preference":
        raise ValueError("Give this observation a specific context")
    if supersedes is not None:
        previous = _current(db, supersedes)
        if previous["kind"] != kind or previous["scope"] != scope:
            raise ValueError("Corrections cannot change type or scope")
    return db.execute(
        "INSERT INTO memories(kind,scope,body,source,supersedes,level) VALUES(?,?,?,?,?,?)",
        (kind, scope, text(body), text(source), supersedes, level),
    ).lastrowid


def classify(db, previous, level, source):
    """Changes only how far a preference binds. Its words stay, and so does the evidence for them."""
    row = _current(db, previous)
    if row["kind"] != "preference" or row["level"] == level:
        raise ValueError("Only a preference has a level, and this changes it to another one")
    evidence = f"{row['source']}\n定为{LEVELS[level][0]}：{text(source)}"
    return remember(
        db, row["kind"], row["scope"], row["body"], evidence, confirmed=True, supersedes=previous, level=level
    )


def withdraw(db, previous, source):
    row = _current(db, previous)
    return db.execute(
        "INSERT INTO memories(kind,scope,body,source,supersedes,withdrawn) VALUES(?,?,?,?,?,1)",
        (row["kind"], row["scope"], "", text(source), previous),
    ).lastrowid


def recall(db, query="*", *, kind=None, scope=None, history=False, limit=None, offset=0):
    """Ten notes unless told otherwise. Preferences are listed in full, each with how far it binds."""
    if limit is None and kind != "preference":
        limit = 10
    key = work_key(scope) if scope else None
    rows = db.execute(
        f"""
        SELECT *, ({ACTIVE}) AS active FROM memories m
        WHERE (? IS NULL OR kind=?) AND (? IS NULL OR scope=?)
        AND (? OR ({ACTIVE})) ORDER BY id DESC
    """,
        (kind, kind, key, key, history),
    )
    notes = ({"level": None, **dict(row)} for row in rows)  # a library from before there were levels has none
    return rank(query, notes, {"body": 3, "scope": 1}, limit=limit, offset=offset)
