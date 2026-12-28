"""Claude Code as an isolated Critic host over the official bidirectional stream-json protocol.

One `claude -p` process holds one conversation, see live.py for when it goes on and when it is
replaced.

Each process runs in safe mode (no CLAUDE.md, memory, skills, plugins, hooks, MCP servers,
custom commands, agents or output styles) and restricted mode (no user, project or local
settings), with no built-in tool, no saved session, compaction disabled, an empty temporary
directory outside the repository, the Critic role as the whole system prompt and the local
subscription login. Claude Code still adds its own environment notes, the date and the
account email.
"""

import os
import re
import shutil
from pathlib import Path

from critic.codex_isolated import IsolationViolation, NoAnswer
from critic.live import Dropped, Process, Session, unwrap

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
IMAGE = re.compile(r"data:(image/(?:jpeg|png));base64,([A-Za-z0-9+/=]+)")
# Claude Code says this to the model by itself when the connection broke in mid-answer.
CUT_OFF = "Your response above was cut off mid-stream"


def require(condition, message="Unexpected Claude Code event or native tool"):
    if not condition:
        raise IsolationViolation(message)


def settings():
    exe = shutil.which("claude")
    if not exe or (os.name == "nt" and Path(exe).suffix.lower() != ".exe"):
        raise RuntimeError("没有找到 Claude Code 的命令行程序 claude" + ("（要原生的 claude.exe）" if os.name == "nt" else ""))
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
        self.texts, self.retries = [], 0

    def feed(self, event):
        require(isinstance(event, dict), "Invalid Claude Code event")
        require(self.result is None, "Claude Code event after the final result")
        kind, subtype = event.get("type"), event.get("subtype")
        if kind == "system" and subtype == "ui_invalidate":
            return  # It tells a window to draw itself again. With new settings that comes even before init.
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
        elif kind == "user" and event.get("isSynthetic") is True and CUT_OFF in str(event):
            raise Dropped("The connection broke in the middle of an answer")
        elif kind == "system" and subtype == "thinking_tokens":
            pass
        elif kind == "system" and subtype == "api_retry":
            # The network failed for a moment. The same request goes out again to the same model.
            self.retries += 1
        elif kind == "system" and subtype == "model_refusal_fallback":
            # Never go on with a model nobody chose. The Director may choose it for the next try.
            raise NoAnswer(
                f"{event.get('original_model')} declined this request ({event.get('api_refusal_category')}). "
                f"To go on with {event.get('fallback_model')}, add --critic claude:{event.get('fallback_model')}"
            )
        elif kind == "rate_limit_event":
            info = event.get("rate_limit_info")
            self.rate_limit = info.get("status") if isinstance(info, dict) else None
        elif kind == "result":
            if subtype != "success" or event.get("is_error") is not False:
                reason = " ".join(str(event.get("result") or subtype).split())[:300]
                raise NoAnswer(f"Claude Code did not answer: {reason}")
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
            raise NoAnswer("claude -p emitted no events. Check the CLI version and login")
        require(self.result is not None, "Incomplete Claude Code event stream")
        raw = self.result["result"]
        require("".join(self.texts) == raw, "Claude Code result differs from its message")
        require(
            self.model is None or self.model == self.init["model"],
            "Claude Code answered with another model",
        )
        answer, fenced = unwrap(raw)
        details = {
            "model": self.init["model"],
            "session_id": self.session,
            "cli_version": self.init.get("claude_code_version"),
            "usage": self.result.get("usage"),
            "cost_usd": self.result.get("total_cost_usd"),
            "rate_limit": self.rate_limit,
            "retries": self.retries,
            "fenced": fenced,
        }
        return answer, details


class ClaudeCode(Session):
    transport = TRANSPORT

    def _open(self, system):
        def prepare(root):
            prompt = root / "system.txt"
            prompt.write_text(system, encoding="utf-8")
            chosen = ["--model", self.requested] if self.requested else []
            command = [*self.command, *FLAGS, "--system-prompt-file", str(prompt), *chosen]
            return command, _environment(root)

        process = Process("Claude Code", prepare)
        process.init = None
        return process

    def _turn(self, process, request, start, image_start, deadline, log):
        stream = Stream(cwd=process.cwd, requested=self.requested, init=process.init)
        # Nothing may arrive between a result and the next message we send.
        require(process.init is None or process.events.empty(), "Claude Code spoke between turns")
        process.send(turn_input(request, start, image_start))
        while stream.result is None:
            stream.feed(process.read(deadline, log))
        process.init = stream.init
        return stream.finish()
