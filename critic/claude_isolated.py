"""Claude Code as an isolated Critic host. One official `claude -p` process per inference.

Safe mode turns off CLAUDE.md, memory, skills, plugins, hooks, MCP servers, custom commands,
agents and output styles. Restricted mode ignores user, project and local settings files.
No built-in tool is offered and no session is saved. Each call runs in an empty temporary
directory outside the repository, with the Critic role as the whole system prompt. The
local Claude Code login is used as it is, so inference counts against that subscription.
Claude Code still adds its own environment notes, the date and the account email.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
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
# Claude often wraps the whole answer in one code fence. Only that exact form is unwrapped,
# and the original stays in events.jsonl.
FENCE = re.compile(r"```(?:json)?\n(.*)\n```", re.DOTALL)
IMAGE = re.compile(r"data:(image/(?:jpeg|png));base64,([A-Za-z0-9+/=]+)")


def require(condition, message="Unexpected Claude Code event or native tool"):
    if not condition:
        raise IsolationViolation(message)


def settings():
    exe = shutil.which("claude")
    if not exe or (os.name == "nt" and Path(exe).suffix.lower() != ".exe"):
        raise RuntimeError("claude_isolated requires the native Claude Code CLI on PATH")
    model = os.getenv("VMA_CRITIC_CLAUDE_MODEL", "").strip() or None
    return (str(Path(exe).absolute()),), model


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
    return env


def _block(block):
    if block["type"] == "text":
        return {"type": "text", "text": block["text"]}
    match = block["type"] == "image_url" and IMAGE.fullmatch(block["image_url"]["url"])
    if not match:
        raise ValueError("Claude Code receives text and embedded images only")
    media, data = match.groups()
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}


class Stream:
    """Accept init, assistant text, quiet status events and one successful result, in order."""

    def __init__(self, cwd=None, requested=None):
        self.cwd, self.requested = cwd, requested
        self.init = self.result = self.rate_limit = None
        self.texts = []

    def feed(self, event):
        require(isinstance(event, dict), "Invalid Claude Code event")
        require(self.result is None, "Claude Code event after the final result")
        kind, subtype = event.get("type"), event.get("subtype")
        if self.init is None:
            require(kind == "system" and subtype == "init", "Missing Claude Code init event")
            self._check_init(event)
            self.init = event
        elif kind == "assistant":
            message = event.get("message")
            require(
                event.get("parent_tool_use_id") is None
                and isinstance(message, dict)
                and message.get("role") == "assistant"
                and isinstance(message.get("content"), list),
                "Unexpected Claude Code message",
            )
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
                event.get("num_turns") == 1
                and event.get("permission_denials") == []
                and isinstance(event.get("result"), str),
                "Unexpected Claude Code result",
            )
            self.result = event
        else:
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
        fenced = FENCE.fullmatch(raw.strip())
        details = {
            "model": self.init["model"],
            "session_id": self.init.get("session_id"),
            "cli_version": self.init.get("claude_code_version"),
            "usage": self.result.get("usage"),
            "cost_usd": self.result.get("total_cost_usd"),
            "rate_limit": self.rate_limit,
            "fenced": bool(fenced),
        }
        return (fenced.group(1) if fenced else raw), details


def check_log(events, info, raw):
    """Offline audit of a recorded call."""
    stream = Stream()
    for event in events:
        stream.feed(event)
    answer, details = stream.finish()
    require(answer == raw, "Recorded answer differs from Claude Code output")
    require(
        {key: info.get(key) for key in details} == details,
        "Recorded call differs from its events",
    )


def _run(cmd, cwd, env, line, log, stream):
    with (
        tempfile.TemporaryFile(dir=env["TMPDIR"]) as source,
        tempfile.TemporaryFile(dir=env["TMPDIR"]) as errors,
    ):
        source.write(line.encode("utf-8") + b"\n")
        source.seek(0)
        with subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=source,
            stdout=subprocess.PIPE,
            stderr=errors,
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as proc:
            timer = threading.Timer(600, proc.kill)
            timer.start()
            try:
                for raw in proc.stdout:
                    try:
                        event = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
                    except ValueError:
                        raise IsolationViolation("Malformed Claude Code event") from None
                    log.write(raw if raw.endswith(b"\n") else raw + b"\n")
                    stream.feed(event)
                if proc.wait() != 0:
                    errors.seek(0)
                    detail = errors.read().decode("utf-8", "replace").strip()[-300:]
                    raise RuntimeError(f"claude -p failed: {detail or 'no message'}")
                return stream.finish()
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                timer.join()


class ClaudeCode:
    """No state between calls. Each inference sends the full visible history again."""

    transport = TRANSPORT

    def __init__(self, command, model=None):
        self.command, self.requested = tuple(command), model

    def complete(self, request, info, folder):
        system, user = request.chat_input(info)
        content = [_block(block) for block in user["content"]]
        line = json.dumps(
            {"type": "user", "message": {"role": "user", "content": content}},
            ensure_ascii=False,
        )
        info.update(inspect=[], model=self.requested)
        with _temporary_root() as root:
            work = root / "work"
            work.mkdir()
            prompt = root / "system.txt"
            prompt.write_text(system["content"], encoding="utf-8")
            cmd = [*self.command, *FLAGS, "--system-prompt-file", str(prompt)]
            if self.requested:
                cmd.extend(["--model", self.requested])
            stream = Stream(cwd=work, requested=self.requested)
            with (folder / "events.jsonl").open("xb") as log:
                answer, details = _run(cmd, work, _environment(root), line, log, stream)
        info.update(details)
        return answer
