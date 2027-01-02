"""The optional talk after a first review. The Director reads the review and decides; the Critic may answer, ask or stay silent.

A turn counts once it has been written down. What was only said while a session broke off never happened.
"""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from langchain_core.messages import HumanMessage, messages_from_dict

from creative_library.films import ROOT
from critic.context import Context, Limits
from critic.evidence import MediaStore
from critic.harness import run_turn
from critic.codex_isolated import NoAnswer
from critic.inference import InferenceModel
from critic.playback import Playback
from critic.protocol import DEFAULT_ACTION_BUDGET, DIALOGUE, READ_SKILL, REFERENCE_BUDGET
from critic.providers import SESSION_HOSTS
from critic.references import looked_at, screening_tools, shelf
from critic.screening import Film
from critic.selection import SelectionError, env, explain, kept, load_env, resolve
from critic.skills import CORE
from tools.history import LOCAL, keep
from tools.locate import PROJECT, digest, find, record
from tools.render_text import make_screen_lookup

INVITATION = "Director 已开放讨论，是否发消息和讨论什么由你决定。"
BASE, TEXT = "dialogue.sqlite", "讨论.md"


def open_discussion(folder, video, drawn):
    """Called when the first review is complete. Until then there is nobody to talk to."""
    folder = Path(folder)
    folder.mkdir(parents=True)
    with closing(sqlite3.connect(folder / BASE)) as db, db:
        db.execute("CREATE TABLE review(video TEXT, drawn TEXT, hashes TEXT)")
        db.execute("INSERT INTO review VALUES (?,?,?)", (record(video), record(drawn), json.dumps({"video": digest(video)})))
        db.execute("""CREATE TABLE turns(
            id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
            director TEXT, kind TEXT, critic TEXT, messages TEXT, reviewer TEXT)""")


def _connect(folder, *, readonly=False):
    path = (Path(folder) / BASE).resolve()
    if not path.is_file():
        raise ValueError("No completed first review here")
    return sqlite3.connect(f"{path.as_uri()}?mode={'ro' if readonly else 'rw'}", uri=True, timeout=1)


def _trial(folder):
    return Path(folder).resolve().parent / "trial"


def _materials(db):
    """The film that was reviewed and its text record, also after the film was moved."""
    video, drawn, hashes = db.execute("SELECT video, drawn, hashes FROM review").fetchone()
    known = json.loads(hashes)
    found = find(video, known.get("video") or known.get(video))
    beside = PROJECT / drawn
    return found, beside if beside.is_file() else found.with_name("drawn.json")


def _has_reviewer(db):
    return any(col[1] == "reviewer" for col in db.execute("PRAGMA table_info(turns)"))


def history(folder):
    """Only the exchange, without pictures, file paths or model internals."""
    with closing(_connect(folder, readonly=True)) as db:
        db.row_factory = sqlite3.Row
        column = "reviewer" if _has_reviewer(db) else "NULL AS reviewer"
        turns = db.execute(f"SELECT id, created, director, kind, critic, {column} FROM turns ORDER BY id")
        return [{**r, "reviewer": json.loads(r["reviewer"] or "null")} for r in turns]


def _speaker(folder):
    """Who spoke last, in the discussion or in the first review before it. None where that was not yet written down."""
    if turns := history(folder):
        return turns[-1]["reviewer"]
    return json.loads((_trial(folder) / "result.json").read_bytes()).get("reviewer")


def _critic(folder, critic, model):
    """The discussion goes on with whoever spoke last. Somebody else joins in only when asked for by name."""
    last = _speaker(folder)
    if critic or model is not None or not last or last["service"] == "injected":
        return resolve(critic, model=model)
    if env("VMA_CRITIC_BACKEND") or kept().get("critic") == "off":
        choice = resolve()
    else:
        try:
            choice = resolve(last["asked"])
        except SelectionError as exc:
            raise SelectionError(f"{exc}\n这场评审上一次说话的是 {last['service']}。也可以换一位接着聊，例如加 --critic auto，它看得到首评和之前的讨论。") from None
    # The same 'api:model' can resolve to a different endpoint after a configuration change.
    if choice.service != last["service"]:
        target = choice.name if choice.backend == "api" else choice.spec
        raise SelectionError(
            f"上次审片用的是 {last['service']}，当前配置指向 {choice.service}。已停止，未发送资料。\n"
            f"恢复原配置即可继续。若要将首评、历史讨论和相关画面或声音交给新服务，请明确加 --critic {target}。"
        )
    return choice


def read_review(folder):
    """The verdict as it was given. Neither a model nor the film is needed for that."""
    if not (Path(folder) / BASE).is_file():
        raise ValueError("No completed first review here")
    return (_trial(folder) / "raw.md").read_text(encoding="utf-8")


def message_critic(folder, message, *, model=None, limit=DEFAULT_ACTION_BUDGET, library=None, critic=None):
    """Open one exchange with the Critic of this review."""
    if not isinstance(message, str) or not message.strip():
        raise ValueError("Empty Director message")
    if type(limit) is not int or not 0 <= limit <= DEFAULT_ACTION_BUDGET:
        raise ValueError("Invalid discussion budget")
    folder = Path(folder).resolve()
    choice = _critic(folder, critic, model)
    if model is None and choice.backend in SESSION_HOSTS:
        from critic.worker import exchange

        return exchange(folder, message, limit, library, choice)
    bridge = InferenceModel(work=folder / "calls", action_budget=limit, discussion=True, provider=model, choice=choice)
    return _exchange(folder, message, limit, bridge, library)


discuss = message_critic  # Existing Python callers.


def _exchange(folder, message, limit, bridge, library=None):
    """Continues from what is written down. Nothing is locked while pictures are decoded or a provider thinks."""
    with closing(_connect(folder)) as db, db:
        trial, (video, drawn) = _trial(folder), _materials(db)
        prior = messages_from_dict(json.loads((trial / "messages.json").read_bytes()))
        last_id = 0
        for last_id, turn in db.execute("SELECT id, messages FROM turns ORDER BY id"):
            prior.extend(messages_from_dict(json.loads(turn)))
        store = MediaStore(folder, first=trial)
        result = json.loads((trial / "result.json").read_bytes())
        # Complete older sessions in memory, keeping the version of each skill already read.
        loaded = set(result.get("skills", ()))
        if not CORE.keys() <= loaded:
            loaded.update(c["args"]["name"] for m in prior for c in getattr(m, "tool_calls", ()) if c["name"] == READ_SKILL)
            opening = prior[0].content
            for name, body in CORE.items():
                if name not in loaded and not any(p["text"].startswith(body.splitlines()[0] + "\n") for p in opening):
                    opening.append({"type": "text", "text": body})
        limits = Limits(**result.get("limits", {}))
        bridge.references = REFERENCE_BUDGET if shelf(library) else 0
        with bridge.session():
            first, now = Playback(**result.get("playback", {})), bridge.playback()
            playback = Playback(first.audio and now.audio, now.video)
            bridge.context = Context(store, limits, playback)
            tools = screening_tools(Film(video, make_screen_lookup(drawn)), library, playback=playback, image_limit=limits.images)
            state = run_turn(bridge, [*prior, HumanMessage(content=message)], tools, limit=limit, role=DIALOGUE)
        turn = state[len(prior) :]
        last = turn[-1]
        communication = last.additional_kwargs.get("communication")
        silent = communication == "pass"
        if last.type != "ai" or last.tool_calls or not isinstance(last.content, str) or silent != (not last.content.strip()):
            raise ValueError("Incomplete discussion turn")
        kind = "question" if last.additional_kwargs.get("question") else {"message_director": "message", "pass": "pass"}.get(communication, "reply")
        saved = json.dumps(store.serialize(turn), ensure_ascii=False)
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT coalesce(max(id),0) FROM turns").fetchone()[0] != last_id:
            raise RuntimeError("Discussion changed during inference")
        if not _has_reviewer(db):
            db.execute("ALTER TABLE turns ADD COLUMN reviewer TEXT")
        number = db.execute(
            "INSERT INTO turns(director, kind, critic, messages, reviewer) VALUES (?,?,?,?,?)",
            (message, kind, last.content, saved, json.dumps(bridge.reviewer(), ensure_ascii=False)),
        ).lastrowid
    _write_down(folder)
    return {"id": number, "kind": kind, "critic": last.content}


def _write_down(folder):
    """The same exchange as a text anyone can read."""
    said = []
    for t in history(folder):
        who = "".join(f" · {name}" for name in ((t["reviewer"] or {}).get(key) for key in ("service", "model")) if name)
        said.append(f"## 第 {t['id']} 轮{who}\n\n**Director**：{t['director']}\n\n**Critic**：{t['critic'] or '（没有发消息）'}\n")
    (Path(folder) / TEXT).write_text("# 首评后的讨论\n\n" + "\n".join(said), encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--critic", metavar="WHO", help="go on with somebody else, such as claude:opus, codex, api or auto. Without it, whoever spoke last answers")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--review", action="store_true", help="read the first review")
    choice.add_argument("--message-critic", "--say", metavar="TEXT", help="send one Director message")
    choice.add_argument("--invite", action="store_true", help="let the Critic choose a topic or pass")
    choice.add_argument("--history", action="store_true")
    args = parser.parse_args()
    if args.review:
        first = json.loads((_trial(args.folder) / "result.json").read_bytes())
        result = {"review": read_review(args.folder), "reviewer": first.get("reviewer"), "references": looked_at(first.get("actions", []))}
        if "skills" in first:
            result["skills"] = first["skills"]
    elif args.history:
        result = history(args.folder)
    else:
        try:
            load_env()
            before = _speaker(args.folder)
            result = message_critic(args.folder, INVITATION if args.invite else args.message_critic, library=ROOT, critic=args.critic)
        except (SelectionError, NoAnswer) as exc:
            raise SystemExit(explain(exc)) from None
        now = result["reviewer"] = _speaker(args.folder)
        if before and before["service"] != now["service"]:
            result["note"] = f"上一次说话的是 {before['service']}，这一次换成了 {now['service']}。它看得到首评和之前的讨论，不算独立意见。要独立意见，换一个批次做首评。"
        text = args.folder.resolve() / TEXT
        if text.is_relative_to(LOCAL / "reviews"):
            keep(f"讨论 {text.parent.parent.name} 第 {result['id']} 轮", text)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
