"""Optional discussion. Deliver only committed replies after verifying the sealed review."""

import argparse
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from langchain_core.messages import (
    HumanMessage,
    messages_from_dict,
    messages_to_dict,
)

from creative_library.access import load_snapshot
from critic.harness import run_turn
from critic.inference import InferenceModel
from critic.protocol import DEFAULT_ACTION_BUDGET, DIALOGUE
from critic.references import screening_tools
from critic.screening import Film
from tools.render_text import make_screen_lookup
from tools.text_review import sha256

INVITATION = "Director 已开放讨论，是否发消息和讨论什么由你决定。"


def _materials(trial, video, drawn):
    files = [trial / name for name in ("messages.json", "raw.md", "result.json")]
    hashes = {str(p.resolve()): sha256(p) for p in [*files, video, drawn]}
    snapshot = json.loads((trial / "result.json").read_bytes()).get("references_sha256")
    if snapshot is not None:
        hashes["references_sha256"] = snapshot
    load_snapshot(trial, hashes[str(video.resolve())], snapshot)
    return hashes


def _load_review(trial):
    messages = messages_from_dict(json.loads((trial / "messages.json").read_bytes()))
    result = json.loads((trial / "result.json").read_bytes())
    raw = (trial / "raw.md").read_bytes().decode("utf8")
    calls = [call for m in messages for call in getattr(m, "tool_calls", [])]
    if not (
        messages
        and messages[0].type == "human"
        and all(m.type in ("ai", "tool") for m in messages[1:])
        and messages[-1].type == "ai"
        and not messages[-1].tool_calls
        and raw.strip()
        and raw == messages[-1].content == result["final"]
        and calls == result["actions"]
        and [c["id"] for c in calls] == [m.tool_call_id for m in messages if m.type == "tool"]
    ):
        raise ValueError("Incomplete or inconsistent independent review")
    return messages


def seal(folder, trial, video, drawn):
    """Bind a completed screening once. Nothing is written inside the trial."""
    trial, video, drawn = (Path(p).resolve() for p in (trial, video, drawn))
    hashes = _materials(trial, video, drawn)
    _load_review(trial)
    make_screen_lookup(drawn, video=video)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    with closing(sqlite3.connect(folder / "dialogue.sqlite")) as db, db:
        db.execute("CREATE TABLE review(trial TEXT, video TEXT, drawn TEXT, hashes TEXT)")
        db.execute(
            "INSERT INTO review VALUES (?,?,?,?)",
            (str(trial), str(video), str(drawn), json.dumps(hashes)),
        )
        db.execute("""CREATE TABLE turns (
            id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
            director TEXT, kind TEXT, critic TEXT, messages TEXT)""")


def _connect(folder, *, readonly=False):
    path = (Path(folder) / "dialogue.sqlite").resolve()
    if not path.is_file():
        raise ValueError("No sealed independent review")
    mode = "ro" if readonly else "rw"
    return sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=1)


def history(folder):
    """Only the exchange, without image payloads, file paths or model internals."""
    with closing(_connect(folder, readonly=True)) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(r)
            for r in db.execute("SELECT id,created,director,kind,critic FROM turns ORDER BY id")
        ]


def _verified_review(db):
    t, v, d, saved = db.execute("SELECT * FROM review").fetchone()
    trial, video, drawn = map(Path, (t, v, d))
    hashes = json.loads(saved)
    if _materials(trial, video, drawn) != hashes:
        raise ValueError("Review or media changed")
    return trial, video, drawn, hashes, _load_review(trial)


def read_review(folder):
    """Read the sealed verdict without starting a turn or invoking a model."""
    with closing(_connect(folder, readonly=True)) as db:
        *_, messages = _verified_review(db)
        return messages[-1].content


def _receipt(db, key, message):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='receipts'"
    ).fetchone():
        return None
    row = db.execute(
        "SELECT t.id,t.kind,t.critic,t.director FROM receipts r JOIN turns t ON t.id=r.turn_id WHERE r.id=?",
        (key,),
    ).fetchone()
    if row is None:
        return None
    if row[3] != message:
        raise ValueError("Discussion request id reused for a different message")
    return {"id": row[0], "kind": row[1], "critic": row[2]}


def message_critic(folder, message, *, model=None, limit=DEFAULT_ACTION_BUDGET, request_id=None):
    """Open one optional exchange with the Critic of this sealed review."""
    if not isinstance(message, str) or not message.strip():
        raise ValueError("Empty Director message")
    if type(limit) is not int or not 0 <= limit <= DEFAULT_ACTION_BUDGET:
        raise ValueError("Invalid discussion budget")
    if request_id is None:
        request_id = uuid4().hex
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", request_id):
        raise ValueError("Invalid request id")
    folder = Path(folder).resolve()
    with closing(_connect(folder, readonly=True)) as db:
        cached = _receipt(db, request_id, message)
        if cached:
            _verified_review(db)
            return cached
    if model is None and os.getenv("VMA_CRITIC_BACKEND", "").strip() == "codex_isolated":
        from critic.worker import exchange

        return exchange(folder, message, limit, request_id)
    bridge = InferenceModel(
        work=folder / "calls", action_budget=limit, discussion=True, provider=model
    )
    return _exchange(folder, message, limit, request_id, bridge)


def _exchange(folder, message, limit, request_id, bridge):
    """Use committed history only. No write lock while decoding media or waiting for a provider."""
    with closing(_connect(folder)) as db, db:
        trial, video, drawn, hashes, prior = _verified_review(db)
        cached = _receipt(db, request_id, message)
        if cached:
            return cached
        last_id = 0
        for last_id, saved in db.execute("SELECT id,messages FROM turns ORDER BY id"):
            prior.extend(messages_from_dict(json.loads(saved)))
        film = Film(video, make_screen_lookup(drawn, video=video))
        state = run_turn(
            bridge,
            [*prior, HumanMessage(content=message)],
            screening_tools(film, trial, hashes[str(video)], hashes.get("references_sha256")),
            limit=limit,
            role=DIALOGUE,
        )
        if _materials(trial, video, drawn) != hashes:
            raise ValueError("Review or media changed during discussion")
        turn = state[len(prior) :]
        if not turn:
            raise ValueError("Missing discussion turn")
        last = turn[-1]
        communication = last.additional_kwargs.get("communication")
        if (
            turn[0].type != "human"
            or last.type != "ai"
            or last.tool_calls
            or not isinstance(last.content, str)
            or (communication == "pass" and last.content != "")
            or (communication != "pass" and not last.content.strip())
        ):
            raise ValueError("Incomplete discussion turn")
        kind = "question" if last.additional_kwargs.get("question") else "reply"
        if communication == "message_director":
            kind = "message"
        elif communication == "pass":
            kind = "pass"
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT coalesce(max(id),0) FROM turns").fetchone()[0] != last_id:
            raise RuntimeError("Discussion changed during inference")
        db.execute(
            "CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, turn_id INTEGER UNIQUE)"
        )
        row = db.execute(
            "INSERT INTO turns(director,kind,critic,messages) VALUES (?,?,?,?)",
            (message, kind, last.content, json.dumps(messages_to_dict(turn), ensure_ascii=False)),
        )
        db.execute("INSERT INTO receipts VALUES (?,?)", (request_id, row.lastrowid))
        return {"id": row.lastrowid, "kind": kind, "critic": last.content}


discuss = message_critic  # Existing Python callers.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--review", action="store_true", help="read only the sealed first review")
    choice.add_argument(
        "--message-critic", "--say", metavar="TEXT", help="send one Director message"
    )
    choice.add_argument(
        "--invite", action="store_true", help="let the Critic choose a topic or pass"
    )
    choice.add_argument("--history", action="store_true")
    parser.add_argument(
        "--request-id", help="repeat an already committed exchange without inference"
    )
    args = parser.parse_args()
    if args.review:
        result = {"review": read_review(args.folder)}
    elif args.history:
        result = history(args.folder)
    else:
        result = message_critic(
            args.folder,
            INVITATION if args.invite else args.message_critic,
            request_id=args.request_id,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
