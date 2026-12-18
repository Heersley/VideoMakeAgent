"""Director-only notes. Corrections retain the original evidence and type."""

from creative_library.catalog import rank, text, work_key

KINDS = ("preference", "feedback", "experience", "inference")
ACTIVE = "NOT EXISTS (SELECT 1 FROM memories n WHERE n.supersedes=m.id) AND m.withdrawn=0"


def _current(db, previous):
    row = db.execute(f"SELECT * FROM memories m WHERE m.id=? AND {ACTIVE}", (previous,)).fetchone()
    if row is None:
        raise ValueError("Unknown or inactive memory")
    return row


def remember(db, kind, scope, body, source, *, confirmed=False, supersedes=None):
    """Explicit attestation is required for durable preferences, including changes."""
    if kind not in KINDS or (kind == "preference") != (confirmed is True):
        raise ValueError("Only a user-confirmed preference takes --confirmed")
    scope = work_key(scope)
    if scope == "*" and kind != "preference":
        raise ValueError("Give this observation a specific context")
    if supersedes is not None:
        previous = _current(db, supersedes)
        if previous["kind"] != kind or previous["scope"] != scope:
            raise ValueError("Corrections cannot change type or scope")
    return db.execute(
        "INSERT INTO memories(kind,scope,body,source,supersedes) VALUES(?,?,?,?,?)",
        (kind, scope, text(body), text(source), supersedes),
    ).lastrowid


def withdraw(db, previous, source):
    row = _current(db, previous)
    return db.execute(
        "INSERT INTO memories(kind,scope,body,source,supersedes,withdrawn) VALUES(?,?,?,?,?,1)",
        (row["kind"], row["scope"], "", text(source), previous),
    ).lastrowid


def recall(db, query="*", *, kind=None, scope=None, history=False, limit=None, offset=0):
    """Ten notes unless told otherwise. Preferences are requirements, so all of them are listed."""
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
    return rank(query, map(dict, rows), {"body": 3, "scope": 1}, limit=limit, offset=offset)
