"""What the Critic's command-line hosts have in common: one process holds one conversation.

That is an independent first review, or one discussion that the worker keeps across commands. A
normal turn sends only the new rows, the attachments first seen in them and the current state.
When the live conversation can no longer represent the Harness's visible context exactly (system
prompt, history prefix, attachment prefix, or a turn the Harness did not accept), the process is
discarded and a new one is seeded with the current visible view. Folded originals are therefore
never sent to the new session.

A host says how its process starts (`_open`) and how one turn goes (`_turn`). LangChain keeps the
messages, evidence, tools, permissions and context management.
"""

import json
import queue
import re
import subprocess
import tempfile
import threading
import time
from contextlib import ExitStack

from critic.codex_isolated import IsolationViolation, _temporary_root, _unique_fields

TURN_SECONDS = 600
# Models often wrap the whole answer in one code fence. Only that exact form is unwrapped,
# and the original stays in events.jsonl.
FENCE = re.compile(r"```(?:json)?\n(.*)\n```", re.DOTALL)


class Dropped(RuntimeError):
    """The connection broke in the middle of an answer. Nothing of it was accepted."""


def unwrap(raw):
    """The answer without its code fence, and whether it had one."""
    fenced = FENCE.fullmatch(raw.strip())
    return (fenced.group(1) if fenced else raw), bool(fenced)


class Process:
    """One running CLI, its reader thread and its temporary folder outside the repository."""

    def __init__(self, name, prepare):
        """prepare(root) puts what the CLI needs there and returns its command and environment."""
        self.name, self.expired = name, False
        self.stack = ExitStack()
        try:
            root = self.stack.enter_context(_temporary_root())
            self.cwd = root / "work"
            self.cwd.mkdir()
            command, env = prepare(root)
            self.errors = self.stack.enter_context(tempfile.TemporaryFile(dir=root))
            self.proc = subprocess.Popen(
                command,
                cwd=self.cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self.errors,
                shell=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.events = queue.Queue()
            self.reader = threading.Thread(target=self._pump, daemon=True)
            self.reader.start()
            self.stack.callback(self._stop)
        except BaseException:
            self.stack.close()
            raise

    def expire(self):
        self.expired = True
        self.proc.kill()

    def _pump(self):
        for line in self.proc.stdout:
            self.events.put(line)
        self.events.put(None)

    def send(self, message):
        try:
            self.proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode())
            self.proc.stdin.flush()
        except OSError:
            raise RuntimeError(self._stopped()) from None

    def read(self, deadline, log):
        """The next event. Its line goes into the log as it came."""
        try:
            line = self.events.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            raise RuntimeError(f"{self.name} did not finish the turn in time") from None
        if line is None:
            raise RuntimeError(self._stopped())
        log.write(line if line.endswith(b"\n") else line + b"\n")
        try:
            return json.loads(line.decode("utf-8"), object_pairs_hook=_unique_fields)
        except ValueError:
            raise IsolationViolation(f"Malformed {self.name} event") from None

    def _stopped(self):
        if self.expired:
            return f"{self.name} did not finish the turn in time"
        self.errors.seek(0)
        detail = self.errors.read().decode("utf-8", "replace").strip()[-300:]
        return f"{self.name} exited: {detail or 'no message'}"

    def _stop(self):
        proc = self.proc
        try:
            proc.stdin.close()
            proc.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait()
        self.reader.join(5)
        proc.stdout.close()

    def close(self):
        self.stack.close()


class Session:
    """A replaceable inference session. The Harness decides what the model may see."""

    transport = None

    def __init__(self, command, model=None, login=None):
        # The login location only identifies the configuration. The CLI reads it itself.
        self.command, self.requested, self.login = tuple(command), model, login
        self.process = None
        self.generation = 0
        self.system = self.prefix = None
        self.image_prefix, self.media_prefix = [], []
        self.pending = False

    def _open(self, system):
        """A new Process whose whole system prompt is `system`."""
        raise NotImplementedError

    def _turn(self, process, request, start, image_start, deadline, log):
        """Send what is new from there on. Return the answer and what to note in run.json."""
        raise NotImplementedError

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.discard()

    def discard(self):
        process, self.process = self.process, None
        self.prefix, self.pending = None, False
        if process is not None:
            process.close()

    def complete(self, request, info, folder):
        try:
            return self._attempt(request, info, folder / "events.jsonl")
        except Dropped:
            # The same visible context to the same model, in a new conversation. Once.
            info["restarts"] = 1
            return self._attempt(request, info, folder / "events-2.jsonl")

    def _attempt(self, request, info, events):
        start = len(self.prefix or ())
        if (
            self.process is None
            or self.pending
            or not request.store
            or self.system != request.system
            or request.history[:start] != self.prefix
            or request.images[: len(self.image_prefix)] != self.image_prefix
            or request.media[: request.media_start(start)] != self.media_prefix
        ):
            # The live conversation no longer matches the visible context. Start over.
            self.discard()
            self.process = self._open(request.system)
            self.generation += 1
            self.system, self.image_prefix, self.media_prefix = request.system, [], []
            start = 0
        image_start = len(self.image_prefix)
        info.update(
            inspect=[],
            model=self.requested,
            generation=self.generation,
            start=start,
            image_start=image_start,
            images_sent=len(request.images) - image_start,
        )
        if "active_media" in info:
            info["media_sent"] = len(request.media) - request.media_start(start)
        process = self.process
        self.pending = True
        deadline = time.monotonic() + TURN_SECONDS
        timer = threading.Timer(TURN_SECONDS, process.expire)
        timer.start()
        try:
            with events.open("xb") as log:
                answer, details = self._turn(process, request, start, image_start, deadline, log)
        except BaseException:
            # Never continue a conversation the Harness may not commit.
            self.discard()
            raise
        finally:
            timer.cancel()
            timer.join()
        info.update(details)
        return answer

    def accepted(self, request, answer):
        """The Harness validated this answer. Later turns may continue from here."""
        self.prefix = [*request.history, answer]
        self.image_prefix = request.images[:]
        self.media_prefix = request.media[:]
        self.pending = False
