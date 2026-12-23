"""A per-discussion owner of a subscription host's live session. Local SQLite IPC only, no
listener or credential in commands. The host itself (Codex App Server or Claude Code) is chosen
by VMA_CRITIC_BACKEND and opened through the providers module."""

import hashlib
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

from critic.codex_isolated import REPO
from critic.providers import settings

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


def signature():
    backend, config = settings()
    sources = sorted((REPO / "critic").glob("*.py"))
    # A changed host, executable, login file, checkout or model must not reuse the context.
    data = [
        sys.executable,
        str(REPO),
        backend,
        _describe(config),
        os.getenv("VMA_CRITIC_CODEX_MODEL"),
        os.getenv("VMA_CRITIC_CLAUDE_MODEL"),
        os.getenv("VMA_CRITIC_AUDIO"),
        os.getenv("VMA_CRITIC_VIDEO"),
        os.getenv("VMA_CRITIC_IDLE_SECONDS"),
        [(p.name, p.stat().st_mtime_ns) for p in sources],
    ]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def idle_seconds():
    value = int(os.getenv("VMA_CRITIC_IDLE_SECONDS", IDLE))
    if not 1 <= value <= 86400:
        raise ValueError("VMA_CRITIC_IDLE_SECONDS must be between 1 and 86400")
    return value


def _command(folder, generation):
    return [sys.executable, "-m", "critic.worker", str(folder), generation]


def _spawn(folder, generation):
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
            "PYTHONPATH",
            "PYTHONUTF8",
            "VMA_CRITIC_CODEX_MODEL",
            "VMA_CRITIC_CLAUDE_MODEL",
            "VMA_CRITIC_AUDIO",
            "VMA_CRITIC_VIDEO",
            "VMA_CRITIC_IDLE_SECONDS",
            "VMA_CRITIC_BACKEND",
        }
    }
    proc = subprocess.Popen(
        _command(folder, generation),
        cwd=REPO,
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


def exchange(folder, message, limit, request_id):
    idle_seconds()
    config = signature()
    with lease(folder / "client.lock") as free, closing(_mailbox(folder)) as db:
        if not free:
            raise RuntimeError("Another exchange is in progress")
        payload = json.dumps([message, limit, request_id], ensure_ascii=False)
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
        proc = None if warm else _spawn(folder, generation)
        until = time.monotonic() + 60 + 600 * (2 * limit + 1)
        while time.monotonic() < until:
            row = _row(db)
            if row["generation"] != generation:
                break
            if row["result"]:
                answer = json.loads(row["result"])
                if "error" in answer:
                    raise RuntimeError(answer["error"])
                return answer
            if (proc is not None and proc.poll() is not None) or (
                proc is None and not active(folder)
            ):
                break
            time.sleep(POLL)
        # A worker may have committed and then died before returning the receipt.
        from critic.dialogue import _connect, _receipt, _verified_review

        with closing(_connect(folder, readonly=True)) as history:
            _verified_review(history, folder)
            saved = _receipt(history, request_id, message)
            if saved:
                return saved
        raise RuntimeError(f"Critic worker interrupted. Check history before retrying {request_id}")


def serve(folder, generation):
    from critic.dialogue import _exchange
    from critic.inference import InferenceModel

    timeout = idle_seconds()
    config = signature()
    with lease(folder / "worker.lock") as own, closing(_mailbox(folder)) as db:
        if not own:
            return
        bridge = InferenceModel(work=folder / "calls", discussion=True)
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
                    message, limit, key = json.loads(row["payload"])
                    bridge.action_budget = limit
                    reply = _exchange(folder, message, limit, key, bridge)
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
