"""A per-discussion owner of a subscription host's live session. Local SQLite IPC only, no
listener or credential in commands. Whose session it is was decided before, see selection.py."""

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from critic.codex_isolated import NoAnswer
from critic.providers import settings
from critic.selection import resolve
from tools.locate import PROGRAM, PROJECT

IDLE = 180
POLL = 0.10


@contextmanager
def lease(path):
    # OS-released locks on empty sidecars, never on the conversation database.
    with closing(sqlite3.connect(path, timeout=0)) as db:
        try:
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            yield False
        else:
            yield True


def active(folder):
    with lease(folder / "worker.lock") as vacant:
        return not vacant


def _describe(value):
    if isinstance(value, Path):
        # A login kept in a system keychain has no file. Its location still counts.
        return [str(value), value.stat().st_mtime_ns if value.exists() else None]
    if isinstance(value, (list, tuple)):
        return [_describe(item) for item in value]
    return value


def signature(choice=None):
    choice = choice or resolve()
    backend, config = settings(choice)
    root = PROGRAM / "critic"
    sources = sorted([*root.rglob("*.py"), *root.glob("skills/*/SKILL.md")])
    # A changed host, executable, login file, checkout or model must not reuse the context.
    data = [
        sys.executable,
        str(PROGRAM),
        str(PROJECT),
        backend,
        _describe(config),
        choice.model,
        os.getenv("VMA_CRITIC_AUDIO"),
        os.getenv("VMA_CRITIC_VIDEO"),
        os.getenv("VMA_CRITIC_IDLE_SECONDS"),
        [(str(p.relative_to(root)), p.stat().st_mtime_ns) for p in sources],
    ]
    return json.dumps(data)


def idle_seconds():
    value = int(os.getenv("VMA_CRITIC_IDLE_SECONDS", IDLE))
    if not 1 <= value <= 86400:
        raise ValueError("VMA_CRITIC_IDLE_SECONDS must be between 1 and 86400")
    return value


def _command(folder, generation):
    return [sys.executable, "-m", "critic.worker", str(folder), generation]


def _spawn(folder, generation, choice):
    # The provider subprocess has its own, much smaller, allowlisted environment.
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "SYSTEMROOT",
            "SYSTEMDRIVE",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "PATH",
            "HOME",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "TMP",
            "TEMP",
            "TMPDIR",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NO_PROXY",
            "CODEX_HOME",
            "CLAUDE_CONFIG_DIR",
            "DBUS_SESSION_BUS_ADDRESS",  # the keyring with Antigravity's sign-in, on Linux
            "XDG_RUNTIME_DIR",
            "PYTHONPATH",
            "PYTHONUTF8",
            "VMA_CRITIC_AUDIO",
            "VMA_CRITIC_VIDEO",
            "VMA_CRITIC_IDLE_SECONDS",
        }
    }
    env["VMA_CRITIC_BACKEND"] = choice.backend  # decided once, here
    env[f"VMA_CRITIC_{choice.service.upper()}_MODEL"] = choice.model
    proc = subprocess.Popen(
        _command(folder, generation),
        cwd=PROJECT,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        start_new_session=os.name != "nt",
    )
    threading.Thread(target=proc.wait, daemon=True).start()
    return proc


def _mailbox(folder):
    db = sqlite3.connect(folder / "worker.sqlite", timeout=3)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS slot(
        id INTEGER PRIMARY KEY CHECK(id=1), generation TEXT, config TEXT,
        state TEXT, payload TEXT, result TEXT)""")
    return db


def _row(db):
    return db.execute("SELECT * FROM slot WHERE id=1").fetchone()


def exchange(folder, message, limit, library, choice):
    from critic.dialogue import history

    idle_seconds()
    config = signature(choice)
    before = len(history(folder))
    with lease(folder / "client.lock") as free, closing(_mailbox(folder)) as db:
        if not free:
            raise RuntimeError("Another exchange is in progress")
        payload = json.dumps([message, limit, library and str(library)], ensure_ascii=False)
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = _row(db)
            alive = active(folder)
            if alive and row and row["state"] in ("queued", "running"):
                raise RuntimeError("Another exchange is in progress")
            warm = alive and row and row["config"] == config and row["state"] == "idle"
            if warm:
                db.execute(
                    "UPDATE slot SET state='queued', payload=?, result=NULL WHERE id=1", (payload,)
                )
            elif alive:
                db.execute("UPDATE slot SET state='stop' WHERE id=1")
        if not warm:
            deadline = time.monotonic() + 15
            while active(folder):
                if time.monotonic() > deadline:
                    raise RuntimeError("Previous Critic worker did not stop")
                time.sleep(POLL)
        generation = row["generation"] if warm else uuid4().hex
        if not warm:
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO slot VALUES(1,?,?,'queued',?,NULL)",
                    (generation, config, payload),
                )
        proc = None
        if not warm:
            proc = _spawn(folder, generation, choice)
        until = time.monotonic() + 60 + 600 * (2 * limit + 1)
        while time.monotonic() < until:
            row = _row(db)
            if row["generation"] != generation:
                break
            if row["result"]:
                answer = json.loads(row["result"])
                if "error" in answer:
                    raise (NoAnswer if answer.get("unanswered") else RuntimeError)(answer["error"])
                return answer
            if (proc is not None and proc.poll() is not None) or (
                proc is None and not active(folder)
            ):
                break
            time.sleep(POLL)
        # A worker may have written its turn down and died before it could answer.
        for turn in history(folder)[before:]:
            if turn["director"] == message:
                return {k: turn[k] for k in ("id", "kind", "critic")}
        raise RuntimeError("Critic worker interrupted. This turn was not written down, send it again")


def serve(folder, generation):
    from critic.dialogue import _exchange
    from critic.inference import InferenceModel

    timeout = idle_seconds()
    choice = resolve()
    config = signature(choice)
    with lease(folder / "worker.lock") as own, closing(_mailbox(folder)) as db:
        if not own:
            return
        bridge = InferenceModel(work=folder / "calls", discussion=True, choice=choice)
        with bridge.session():
            deadline = time.monotonic() + timeout
            while True:
                row = _row(db)
                if (
                    not row
                    or row["generation"] != generation
                    or row["config"] != config
                    or row["state"] == "stop"
                ):
                    return
                if row["state"] != "queued":
                    if time.monotonic() >= deadline:
                        with db:
                            if db.execute(
                                "UPDATE slot SET state='stop' WHERE id=1 AND state='idle'"
                            ).rowcount:
                                return
                    time.sleep(POLL)
                    continue
                with db:
                    db.execute("UPDATE slot SET state='running', payload=NULL WHERE id=1")
                try:
                    message, limit, library = json.loads(row["payload"])
                    bridge.action_budget = limit
                    reply = _exchange(folder, message, limit, bridge, library)
                except NoAnswer as exc:
                    reply = {"error": str(exc), "unanswered": True}
                except Exception as exc:  # noqa: BLE001 - report a sanitized failure across IPC, then exit
                    # Never continue from a remote transcript which SQLite didn't commit.
                    reply = {"error": f"Critic turn aborted ({type(exc).__name__}). Check calls/"}
                with db:
                    db.execute(
                        "UPDATE slot SET state=?, result=? WHERE id=1",
                        ("stop" if "error" in reply else "idle", json.dumps(reply)),
                    )
                if "error" in reply:
                    return
                deadline = time.monotonic() + timeout


if __name__ == "__main__":
    serve(Path(sys.argv[1]).resolve(), sys.argv[2])
