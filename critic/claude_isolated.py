"""Claude Code as an isolated Critic host over the official bidirectional stream-json protocol.

One `claude -p` process holds one inference session: an independent first review, or one
discussion that the worker keeps across commands. A normal turn sends only the new rows, the
attachments first seen in them and the current state. When the live conversation can no longer
represent the Harness's visible context exactly (system prompt, history prefix, attachment
prefix, or a turn the Harness did not accept), the process is discarded and a new one is seeded
with the current visible view. Folded originals are therefore never sent to the new session.
LangChain keeps the messages, evidence, tools, permissions and context management.

Each process runs in safe mode (no CLAUDE.md, memory, skills, plugins, hooks, MCP servers,
custom commands, agents or output styles) and restricted mode (no user, project or local
settings), with no built-in tool, no saved session, compaction disabled, an empty temporary
directory outside the repository, the Critic role as the whole system prompt and the local
subscription login. Claude Code still adds its own environment notes, the date and the
account email.
"""

import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path

from critic.codex_isolated import IsolationViolation, _temporary_root, _unique_fields

TRANSPORT = "claude_code"
FLAGS = (
    "-p",
    "--safe-mode",
    "--restricted",
    "--tools",
    "",
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--no-session-persistence",
    "--permission-mode",
    "default",
    "--input-format",
    "stream-json",
    "--output-format",
    "stream-json",
    "--verbose",
)
# Compaction would replace evidence with Claude's own summary, outside the Harness.
NO_COMPACTION = {"DISABLE_COMPACT": "1", "DISABLE_AUTO_COMPACT": "1"}
TURN_SECONDS = 600
# Claude often wraps the whole answer in one code fence. Only that exact form is unwrapped,
# and the original stays in events.jsonl.
FENCE = re.compile(r"```(?:json)?\n(.*)\n```", re.DOTALL)
IMAGE = re.compile(r"data:(image/(?:jpeg|png));base64,([A-Za-z0-9+/=]+)")


def require(condition, message="Unexpected Claude Code event or native tool"):
    if not condition:
        raise IsolationViolation(message)


def digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def settings():
    exe = shutil.which("claude")
    if not exe or (os.name == "nt" and Path(exe).suffix.lower() != ".exe"):
        raise RuntimeError("claude_isolated requires the native Claude Code CLI on PATH")
    model = os.getenv("VMA_CRITIC_CLAUDE_MODEL", "").strip() or None
    # The login the CLI will use. Changing it must not reuse a running session.
    home = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return (str(Path(exe).absolute()),), model, home / ".credentials.json"


def _environment(root):
    """Keep the login. Drop API keys, provider switches and the parent session's identity."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("ANTHROPIC_", "VMA_", "OPENAI_", "CODEX_"))
        and not (key.startswith("CLAUDE") and key != "CLAUDE_CONFIG_DIR")
    }
    for name in ("TMPDIR", "TEMP", "TMP"):
        env[name] = str(root)
    return {**env, **NO_COMPACTION}


def _block(block):
    if block["type"] == "text":
        return {"type": "text", "text": block["text"]}
    match = block["type"] == "image_url" and IMAGE.fullmatch(block["image_url"]["url"])
    if not match:
        raise ValueError("Claude Code receives text and embedded images only")
    media, data = match.groups()
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}


def turn_input(request, start, image_start):
    """One user message: rows from `start`, attachments first seen in them, current state."""
    content = [_block(b) for b in request.content(TRANSPORT, start, image_start)]
    return {
        "type": "user",
        "message": {"role": "user", "content": content},
        "parent_tool_use_id": None,
    }


class Stream:
    """One turn: an optional init, one assistant message, quiet status events, one result."""

    def __init__(self, cwd=None, requested=None, init=None):
        self.cwd, self.requested = cwd, requested
        self.init, self.session = init, init and init.get("session_id")
        self.result = self.rate_limit = self.message = self.model = None
        self.texts = []

    def feed(self, event):
        require(isinstance(event, dict), "Invalid Claude Code event")
        require(self.result is None, "Claude Code event after the final result")
        kind, subtype = event.get("type"), event.get("subtype")
        if kind == "system" and subtype == "init":
            # The first turn must announce the session. A repeat must describe the same one.
            require(self.message is None, "Late Claude Code init event")
            self._check_init(event)
            if self.init is not None:
                require(
                    event.get("session_id") == self.session, "Claude Code changed its session"
                )
            self.init, self.session = event, event.get("session_id")
            return
        require(self.init is not None, "Missing Claude Code init event")
        require(event.get("session_id") == self.session, "Claude Code event from another session")
        if kind == "assistant":
            message = event.get("message")
            require(
                event.get("parent_tool_use_id") is None
                and isinstance(message, dict)
                and message.get("role") == "assistant"
                and isinstance(message.get("content"), list),
                "Unexpected Claude Code message",
            )
            # Several events may stream one message. A second message means a hidden loop.
            ident = message.get("id")
            require(self.message in (None, ident), "Claude Code sent more than one message")
            self.message = ident
            model = message.get("model")
            require(self.model in (None, model), "Claude Code changed its model")
            self.model = model
            for block in message["content"]:
                kind = block.get("type") if isinstance(block, dict) else None
                require(
                    kind in ("text", "thinking", "redacted_thinking"),
                    "Claude Code native tool or non-text output blocked",
                )
                if kind == "text":
                    require(isinstance(block.get("text"), str), "Invalid Claude Code text")
                    self.texts.append(block["text"])
        elif kind == "system" and subtype == "thinking_tokens":
            pass
        elif kind == "rate_limit_event":
            info = event.get("rate_limit_info")
            self.rate_limit = info.get("status") if isinstance(info, dict) else None
        elif kind == "result":
            if subtype != "success" or event.get("is_error") is not False:
                raise RuntimeError(
                    "Claude Code inference failed. Check its login, quota and connectivity"
                )
            require(
                event.get("permission_denials") == [] and isinstance(event.get("result"), str),
                "Unexpected Claude Code result",
            )
            self.result = event
        else:
            # Includes compaction boundaries and any notice this version does not know.
            raise IsolationViolation("Unexpected Claude Code event")

    def _check_init(self, event):
        require(
            event.get("tools") == []
            and event.get("mcp_servers") == []
            and event.get("slash_commands") == []
            and event.get("skills") == []
            and event.get("additional_directories", []) == []
            and event.get("permissionMode") == "default",
            "Claude Code exposed tools, servers, commands, skills or directories",
        )
        plugins = event.get("plugins", [])
        require(
            isinstance(plugins, list) and all(p.get("path") == "builtin" for p in plugins),
            "Claude Code loaded a user plugin",
        )
        # Only the subscription login. An API key would bill another account.
        require(event.get("apiKeySource") == "none", "Claude Code is not using its login")
        require(isinstance(event.get("model"), str), "Claude Code did not report its model")
        session = event.get("session_id")
        require(isinstance(session, str) and session.strip(), "Claude Code init without a session")
        if self.cwd is not None:
            cwd = event.get("cwd")
            require(
                isinstance(cwd, str) and Path(cwd).resolve() == Path(self.cwd).resolve(),
                "Claude Code ran outside its empty directory",
            )
        if self.requested:
            require(
                self.requested.casefold() in event["model"].casefold(),
                "Claude Code used another model",
            )

    def finish(self):
        if self.init is None:
            raise RuntimeError("claude -p emitted no events. Check the CLI version and login")
        require(self.result is not None, "Incomplete Claude Code event stream")
        raw = self.result["result"]
        require("".join(self.texts) == raw, "Claude Code result differs from its message")
        require(
            self.model is None or self.model == self.init["model"],
            "Claude Code answered with another model",
        )
        fenced = FENCE.fullmatch(raw.strip())
        details = {
            "model": self.init["model"],
            "session_id": self.session,
            "cli_version": self.init.get("claude_code_version"),
            "usage": self.result.get("usage"),
            "cost_usd": self.result.get("total_cost_usd"),
            "rate_limit": self.rate_limit,
            "fenced": bool(fenced),
        }
        return (fenced.group(1) if fenced else raw), details


def check_log(events, info, raw, init=None):
    """Offline audit of one recorded turn. Returns the session's init event."""
    stream = Stream(init=init)
    for event in events:
        stream.feed(event)
    answer, details = stream.finish()
    require(answer == raw, "Recorded answer differs from Claude Code output")
    shared = details.keys() & info.keys()
    require(
        {"model", "session_id", "fenced"} <= shared
        and all(info[key] == details[key] for key in shared),
        "Recorded call differs from its events",
    )
    return stream.init


class Process:
    """One live `claude -p`, its reader thread and its temporary directory."""

    def __init__(self, command, system, model):
        self.stack = ExitStack()
        try:
            root = self.stack.enter_context(_temporary_root())
            self.cwd = root / "work"
            self.cwd.mkdir()
            prompt = root / "system.txt"
            prompt.write_text(system, encoding="utf-8")
            cmd = [*command, *FLAGS, "--system-prompt-file", str(prompt)]
            if model:
                cmd.extend(["--model", model])
            self.errors = self.stack.enter_context(tempfile.TemporaryFile(dir=root))
            self.proc = subprocess.Popen(
                cmd,
                cwd=self.cwd,
                env=_environment(root),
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
        self.init = None
        self.expired = False

    def expire(self):
        self.expired = True
        self.proc.kill()

    def _pump(self):
        for line in self.proc.stdout:
            self.events.put(line)
        self.events.put(None)

    def send(self, message):
        # Nothing may arrive between a result and the next message we send.
        require(self.init is None or self.events.empty(), "Claude Code spoke between turns")
        try:
            self.proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode())
            self.proc.stdin.flush()
        except OSError:
            raise RuntimeError(self._stopped()) from None

    def receive(self, deadline):
        try:
            line = self.events.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            raise RuntimeError("Claude Code did not finish the turn in time") from None
        if line is None:
            raise RuntimeError(self._stopped())
        return line

    def _stopped(self):
        if self.expired:
            return "Claude Code did not finish the turn in time"
        self.errors.seek(0)
        detail = self.errors.read().decode("utf-8", "replace").strip()[-300:]
        return f"Claude Code exited: {detail or 'no message'}"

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


class ClaudeCode:
    """A replaceable inference session. The Harness decides what the model may see."""

    transport = TRANSPORT

    def __init__(self, command, model=None, login=None):
        # The login location only identifies the configuration. The CLI reads it itself.
        self.command, self.requested, self.login = tuple(command), model, login
        self.process = None
        self.generation = 0
        self.system = self.prefix = None
        self.image_prefix, self.media_prefix = [], []
        self.pending = False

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
        start = len(request.history) - 1
        if (
            self.process is None
            or self.pending
            or not request.store
            or self.system != request.system
            or digest(request.history[:start]) != self.prefix
            or request.images[: len(self.image_prefix)] != self.image_prefix
            or request.media[: request.media_start(start)] != self.media_prefix
        ):
            # The live conversation no longer matches the visible context. Start over.
            self.discard()
            self.process = Process(self.command, request.system, self.requested)
            self.generation += 1
            self.system, self.image_prefix, self.media_prefix = request.system, [], []
            start = 0
        image_start = len(self.image_prefix)
        message = turn_input(request, start, image_start)
        info.update(
            inspect=[],
            model=self.requested,
            generation=self.generation,
            start=start,
            image_start=image_start,
            images_sent=len(request.images) - image_start,
            input_digest=digest(message),
        )
        if "active_media" in info:
            info["media_sent"] = len(request.media) - request.media_start(start)
        process = self.process
        self.pending = True
        deadline = time.monotonic() + TURN_SECONDS
        timer = threading.Timer(TURN_SECONDS, process.expire)
        timer.start()
        try:
            stream = Stream(cwd=process.cwd, requested=self.requested, init=process.init)
            process.send(message)
            with (folder / "events.jsonl").open("xb") as log:
                while stream.result is None:
                    line = process.receive(deadline)
                    log.write(line if line.endswith(b"\n") else line + b"\n")
                    try:
                        event = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_fields)
                    except ValueError:
                        raise IsolationViolation("Malformed Claude Code event") from None
                    stream.feed(event)
            answer, details = stream.finish()
            process.init = stream.init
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
        self.prefix = digest([*request.history, answer])
        self.image_prefix = request.images[:]
        self.media_prefix = request.media[:]
        self.pending = False
