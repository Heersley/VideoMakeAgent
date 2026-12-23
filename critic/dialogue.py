"""Optional discussion. Deliver only committed replies after verifying the sealed review."""

import argparse
import hashlib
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
)

from creative_library.access import load_snapshot
from critic.context import Context, Limits
from critic.evidence import MediaStore, manifest, verify_files, verify_manifest
from critic.harness import run_turn
from critic.inference import InferenceModel
from critic.playback import Playback
from critic.protocol import DEFAULT_ACTION_BUDGET, DIALOGUE
from critic.providers import SESSION_HOSTS
from critic.references import screening_tools
from critic.screening import Film
from tools.locate import PathUnresolved, SourceUnavailable, find, parse, record
from tools.render_text import make_screen_lookup
from tools.text_review import sha256

INVITATION = "Director 已开放讨论，是否发消息和讨论什么由你决定。"
TURN_INDEX = """CREATE TABLE IF NOT EXISTS turn_evidence(
    turn_id INTEGER PRIMARY KEY REFERENCES turns(id), digest TEXT NOT NULL, observations TEXT NOT NULL
)"""


TRIAL_FILES = ("messages.json", "raw.md", "result.json", "evidence.json")


def _verdict(trial, film):
    """Digests of the verdict and its evidence. `film` is the digest of the reviewed video."""
    files = {name: trial / name for name in TRIAL_FILES[:3]}
    result = json.loads((trial / "result.json").read_bytes())
    if result.get("format") in (2, 3):
        files["evidence.json"] = trial / "evidence.json"
        verify_manifest(trial, messages_from_dict(json.loads(files["messages.json"].read_bytes())))
    hashes = {role: sha256(p) for role, p in files.items()}
    snapshot = result.get("references_sha256")
    if snapshot is not None:
        hashes["references_sha256"] = snapshot
    load_snapshot(trial, film, snapshot)
    return hashes


def _materials(trial, video, drawn):
    """Digests of the sealed materials, keyed by what each one is used for."""
    film = {"video": sha256(video), "drawn": sha256(drawn)}
    hashes = {**_verdict(trial, film["video"]), **film}
    try:
        bound = json.loads(drawn.read_bytes())["video_sha256"] == hashes["video"]
    except (ValueError, KeyError, TypeError):
        bound = False
    if not bound:
        raise ValueError("Review or media changed: draw record and video do not match")
    return hashes


def _roles(trial, video, drawn, saved):
    """Older seals keyed the same digests by absolute path. Bind each key to its role."""
    if saved.keys() <= {*TRIAL_FILES, "video", "drawn", "references_sha256"}:
        return dict(saved)
    names = {str(parse(trial) / name): name for name in TRIAL_FILES}
    names.update({video: "video", drawn: "drawn", "references_sha256": "references_sha256"})
    roles = {}
    for key, digest in saved.items():
        role = names.get(key)
        if role is None or role in roles:
            raise ValueError("Review record names unknown materials")
        roles[role] = digest
    return roles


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
            (record(trial), record(video), record(drawn), json.dumps(hashes)),
        )
        db.execute("""CREATE TABLE turns (
            id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
            director TEXT, kind TEXT, critic TEXT, messages TEXT)""")
        db.execute(TURN_INDEX)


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


def _trial(folder, recorded):
    """The review lies beside its discussion, also after the whole batch was moved or renamed."""
    beside = Path(folder).resolve().parent / "trial"
    return beside if beside.is_dir() else find(recorded, directory=True)


def _verified_review(db, folder, *, search=True):
    """Find the materials on this machine. The sealed digests decide, never the paths.

    A film that was sorted into another folder is looked for there, unless only the verdict is wanted.
    """
    t, v, d, saved = db.execute("SELECT * FROM review").fetchone()
    hashes = _roles(t, v, d, json.loads(saved))
    trial = _trial(folder, t)
    video = find(v, digest=hashes.get("video") if search else None)
    drawn = find(d, digest=hashes.get("drawn") if search else None)
    if _materials(trial, video, drawn) != hashes:
        raise ValueError("Review or media changed")
    return trial, video, drawn, hashes, _load_review(trial)


def read_review(folder):
    """Read the sealed verdict without starting a turn or invoking a model.

    The original film of an old version may be gone once the work is finished. The verdict has
    its own digests and stays readable. A discussion still needs the film that was reviewed.
    """
    with closing(_connect(folder, readonly=True)) as db:
        try:
            *_, messages = _verified_review(db, folder, search=False)
        except (SourceUnavailable, PathUnresolved):
            t, v, d, saved = db.execute("SELECT * FROM review").fetchone()
            hashes = _roles(t, v, d, json.loads(saved))
            trial = _trial(folder, t)
            film = {role: hashes[role] for role in ("video", "drawn")}
            if {**_verdict(trial, film["video"]), **film} != hashes:
                raise ValueError("Review or media changed") from None
            messages = _load_review(trial)
        return messages[-1].content


def _has_table(db, name):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()


def _receipt(db, key, message):
    if not _has_table(db, "receipts"):
        return None
    row = db.execute(
        "SELECT t.id,t.director,t.kind,t.critic,t.messages FROM receipts r JOIN turns t ON t.id=r.turn_id WHERE r.id=?",
        (key,),
    ).fetchone()
    if row is None:
        return None
    if row[1] != message:
        raise ValueError("Discussion request id reused for a different message")
    if _has_table(db, "turn_evidence"):
        saved = db.execute("SELECT digest FROM turn_evidence WHERE turn_id=?", (row[0],)).fetchone()
        if saved and saved[0] != _turn_digest(row[1:]):
            raise ValueError("Discussion record changed")
    return {"id": row[0], "kind": row[2], "critic": row[3]}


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
            _verified_review(db, folder)
            return cached
    if model is None and os.getenv("VMA_CRITIC_BACKEND", "").strip() in SESSION_HOSTS:
        from critic.worker import exchange

        return exchange(folder, message, limit, request_id)
    bridge = InferenceModel(
        work=folder / "calls", action_budget=limit, discussion=True, provider=model
    )
    return _exchange(folder, message, limit, request_id, bridge)


def _turn_digest(row):
    return hashlib.sha256(json.dumps(row, ensure_ascii=False).encode()).hexdigest()


def _restore(db, prior, store, *, legacy):
    """Keep old databases readable. Check all new turns, including folded observations."""
    inventory = {}
    if _has_table(db, "turn_evidence"):
        inventory = {
            i: (digest, json.loads(index))
            for i, digest, index in db.execute(
                "SELECT turn_id,digest,observations FROM turn_evidence"
            )
        }
    last_id = 0
    records = []
    for last_id, *row in db.execute(
        "SELECT id,director,kind,critic,messages FROM turns ORDER BY id"
    ):
        messages = messages_from_dict(json.loads(row[-1]))
        if last_id in inventory:
            digest, saved = inventory.pop(last_id)
            if digest != _turn_digest(row) or manifest(messages) != saved:
                raise ValueError("Discussion record changed")
            records.extend(saved)
        elif not legacy:
            raise ValueError("Missing discussion evidence")
        prior.extend(messages)
    if inventory:
        raise ValueError("Missing discussion turn")
    verify_files(store, records)
    return last_id


def _exchange(folder, message, limit, request_id, bridge):
    """Use committed history only. No write lock while decoding media or waiting for a provider."""
    with closing(_connect(folder)) as db, db:
        trial, video, drawn, hashes, prior = _verified_review(db, folder)
        cached = _receipt(db, request_id, message)
        if cached:
            return cached
        store = MediaStore(folder, sealed=trial)
        result = json.loads((trial / "result.json").read_bytes())
        last_id = _restore(db, prior, store, legacy=result.get("format") not in (2, 3))
        limits = Limits(**result.get("limits", {}))
        film = Film(video, make_screen_lookup(drawn, video=video))
        with bridge.session():
            playback = None
            if result.get("format") == 3:
                original = Playback(**result["playback"])
                current = bridge.playback()
                playback = Playback(original.audio and current.audio, current.video)
            bridge.context = Context(store, limits, playback)
            tools = screening_tools(
                film,
                trial,
                hashes["video"],
                hashes.get("references_sha256"),
                playback=playback,
                image_limit=limits.images,
            )
            state = run_turn(
                bridge,
                [*prior, HumanMessage(content=message)],
                tools,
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
        saved = store.serialize(turn)
        observations = manifest(messages_from_dict(saved))
        verify_files(store, observations)
        values = (message, kind, last.content, json.dumps(saved, ensure_ascii=False))
        index = json.dumps(observations, ensure_ascii=False)
        digest = _turn_digest(values)
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT coalesce(max(id),0) FROM turns").fetchone()[0] != last_id:
            raise RuntimeError("Discussion changed during inference")
        db.execute(
            "CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, turn_id INTEGER UNIQUE)"
        )
        db.execute(TURN_INDEX)
        row = db.execute(
            "INSERT INTO turns(director,kind,critic,messages) VALUES (?,?,?,?)",
            values,
        )
        db.execute("INSERT INTO turn_evidence VALUES (?,?,?)", (row.lastrowid, digest, index))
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
