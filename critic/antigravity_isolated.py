"""Antigravity as an isolated Critic host over the Agent Client Protocol, `agy acp`.

`agy -p` takes text only. `agy acp` is the official way for another program to hold a
conversation with pictures and sound in it, and it uses the sign-in of the Antigravity app and
CLI. One process holds one conversation, see live.py for when it goes on and when it is replaced.

What keeps it to itself was read from the requests that the real CLI 1.6.4 made to a stand-in
model (tests/test_antigravity_isolated.py):

- A configuration folder of its own and no default customizations: no AGENTS.md, GEMINI.md,
  rules, skills, plugins, hooks, MCP servers or earlier conversations. What the CLI saves goes
  into the same temporary folder and is deleted with it.
- An agent of its own, whose whole system prompt is the Critic's role and which names no tools.
  One built-in tool stays, `manage_task`, and the CLI has no switch for it. It looks after
  background tasks of this conversation, of which there are none.
- With an agent name it does not know, `agy acp` quietly takes its default agent, with every
  tool and rule. So nothing is sent until the commands it offers have shown who is at work.
- Any tool call, any request to this side, a second message or another model ends the review.

An error of the provider arrives as an ordinary message and is told apart here. The CLI still
adds the date, the path of each attachment in the temporary folder and the model's name, and has
a small model write a title from the first message.
"""

import io
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from critic import live
from critic.codex_isolated import IsolationViolation, NoAnswer

TRANSPORT = "antigravity_acp"
AGENT = "vma-critic"
PROFILE = f"""\
---
name: {AGENT}
description: Independent film critic
tools: []
excludeDefaultComponents: true
mainAgent: true
subagent: false
---
"""
FLAGS = (
    "acp",
    "--agent",
    AGENT,
    "--include-default-customizations=false",
    "--disable-telemetry",
)
# A second lock, should a later version bring its tools back. Deny rules win in every mode.
KINDS = ("command", "read_file", "write_file", "read_url", "execute_url", "download_url", "mcp")
SETTINGS = {"agentMode": "", "permissions": {"deny": [f"{kind}(*)" for kind in KINDS]}}
# Commands that need tools. The default agent offers all of these, the Critic's agent none.
TOOLED = {"browser", "goal", "run-workflow", "schedule", "swarm"}
QUIET = {"usage_update", "session_info_update", "current_mode_update", "agent_thought_chunk"}
TROUBLE = "⚠ agent executor error:"
FIRST_START = 180  # seconds. On Windows a virus scanner reads the whole program first.
IMAGE = re.compile(r"data:(image/(?:jpeg|png));base64,([A-Za-z0-9+/=]+)")


def require(condition, message="Unexpected Antigravity event or native tool"):
    if not condition:
        raise IsolationViolation(message)


def settings():
    exe = shutil.which("agy")
    if not exe or (os.name == "nt" and Path(exe).suffix.lower() != ".exe"):
        raise RuntimeError("没有找到 Antigravity 的命令行程序 agy，只有桌面版不够：https://antigravity.google/docs/cli/")
    model = os.getenv("VMA_CRITIC_ANTIGRAVITY_MODEL", "").strip() or None
    # The sign-in is normally in the system keyring. Where there is none, it is this file.
    login = Path.home() / ".gemini/antigravity-cli/antigravity-oauth-token"
    return (str(Path(exe).absolute()),), model, login


def _environment(root):
    """Keep the sign-in. Drop API keys, other endpoints and what the Director's own session set."""
    dropped = ("GEMINI_", "GOOGLE_", "ANTIGRAVITY_", "AGY_", "VMA_", "ANTHROPIC_", "OPENAI_")
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith((*dropped, "CODEX_", "CLAUDE"))
    }
    for name in ("TMPDIR", "TEMP", "TMP"):
        env[name] = str(root)
    return {**env, "AGY_CLI_DISABLE_AUTO_UPDATE": "1"}


def turn_input(request, start, image_start):
    """The CLI puts all text of a prompt first and the attachments behind it, so they are listed."""
    text, files = [], []
    for block in request.content("langchain", start, image_start):
        kind = block["type"]
        if kind == "text":
            text.append(block["text"])
        elif kind == "image_url":
            match = IMAGE.fullmatch(block["image_url"]["url"])
            if not match:
                raise ValueError("Antigravity receives embedded images only")
            files.append({"type": "image", "mimeType": match[1], "data": match[2]})
        elif kind == "audio":
            files.append({"type": kind, "mimeType": block["mime_type"], "data": block["base64"]})
        elif kind == "video":
            clip = {"mimeType": block["mime_type"], "blob": block["base64"]}
            files.append({"type": "resource", "resource": {"uri": "file:///clip.mp4", **clip}})
        else:
            raise ValueError("Unexpected attachment")
    labels = [f"附图 {n}" for n in range(image_start + 1, len(request.images) + 1)]
    names = {"audio": "音频", "video": "视频"}
    first = request.media_start(start)
    labels += [f"{names[m['type']]} {n}" for n, m in enumerate(request.media[first:], first + 1)]
    if labels:
        text.append("附件按此顺序附在文字之后：" + "、".join(labels))
    return [{"type": "text", "text": "\n".join(text)}, *files]


class Connection(live.Process):
    """JSON-RPC with `agy acp`, one line each way."""

    def __init__(self, prepare):
        super().__init__("Antigravity", prepare)
        self.count = 0
        self.session = self.version = self.model = self.shown = None
        self.hears = self.known = False

    def call(self, method, params, deadline, log, said=None):
        """One request and its answer. What the model writes in between is added to `said`."""
        self.count += 1
        self.send({"jsonrpc": "2.0", "id": self.count, "method": method, "params": params})
        while True:
            event = self.read(deadline, log)
            require(isinstance(event, dict))
            if "method" in event:
                self.notice(event, said)
                continue
            require(event.get("id") == self.count, "Antigravity answered another request")
            if "error" in event:
                error = event["error"]
                if error.get("code") == -32000:
                    raise NoAnswer(
                        "Antigravity is not signed in here. Run agy once and sign in. "
                        "`agy login --status` tells whether it is"
                    )
                raise RuntimeError(f"Antigravity refused {method}: {error.get('message')}")
            require(isinstance(event.get("result"), dict))
            return event["result"]

    def notice(self, event, said=None):
        """What the CLI tells by itself. Only what cannot change the review may pass."""
        method, params = event["method"], event.get("params")
        require("id" not in event, f"Antigravity asked this side for {method}")
        if isinstance(method, str) and method.startswith("_"):
            return  # An extension of the protocol. It is in the log.
        require(method == "session/update" and isinstance(params, dict))
        require(self.session in (None, params.get("sessionId")), "Event from another session")
        update = params.get("update")
        require(isinstance(update, dict))
        kind = update.get("sessionUpdate")
        if kind == "available_commands_update":
            offered = {command.get("name") for command in update["availableCommands"]}
            require(
                not offered & TOOLED,
                "Antigravity did not take on the Critic's role. "
                f"It offers {', '.join(sorted(offered & TOOLED))}",
            )
            self.known = True
        elif kind == "config_option_update":
            now = {o.get("id"): o.get("currentValue") for o in update["configOptions"]}
            self.shown = {now.get("model"), f"{now.get('model')}-{now.get('thought_level')}"}
        elif kind == "agent_message_chunk":
            content = update.get("content") or {}
            require(said is not None, "Antigravity spoke between turns")
            require(content.get("type") == "text" and isinstance(content.get("text"), str))
            ident = update.get("messageId")
            said[ident] = said.get(ident, "") + content["text"]
        else:
            require(kind in QUIET, f"Antigravity native tool or unknown event blocked: {kind}")

    def begin(self, requested, deadline, log):
        """Open the one session of this process and make sure who answers in it."""
        nothing = {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}
        me = {"name": "vma_critic", "version": "1.0"}
        hello = {"protocolVersion": 1, "clientInfo": me, "clientCapabilities": nothing}
        reply = self.call("initialize", hello, deadline, log)
        accepts = reply["agentCapabilities"].get("promptCapabilities") or {}
        if accepts.get("image") is not True:
            raise RuntimeError("This version of agy accepts no pictures. Run agy update")
        self.version = (reply.get("agentInfo") or {}).get("version")
        place = {"cwd": str(self.cwd), "mcpServers": []}
        reply = self.call("session/new", place, deadline, log)
        self.session = reply["sessionId"]
        require(isinstance(self.session, str) and self.session)
        models = reply.get("models") or {}
        self.model = models.get("currentModelId")
        while not self.known:
            event = self.read(deadline, log)
            require(isinstance(event, dict) and "method" in event)
            self.notice(event)
        if requested:
            offered = [m.get("modelId") for m in models.get("availableModels", [])]
            if offered and requested not in offered:
                raise NoAnswer(
                    f"Antigravity does not offer {requested} to this account. "
                    f"After antigravity: goes one of {', '.join(map(str, offered))}"
                )
            self.model = requested
            choice = {"sessionId": self.session, "modelId": requested}
            self.call("session/set_model", choice, deadline, log)
        elif self.model and not self.model.startswith("gemini"):
            # Every host reviews with its own maker's models, and it offers others as well.
            raise NoAnswer(
                f"Antigravity would use {self.model}. "
                f"Name a Gemini model, or this one if it is meant: antigravity:{self.model}"
            )
        # Other makers' models get a line of text in place of a sound, and nobody is told.
        self.hears = accepts.get("audio") is True and str(self.model).startswith("gemini")


class Antigravity(live.Session):
    transport = TRANSPORT
    sound = None

    def _open(self, system):
        def prepare(root):
            home = root / "gemini"
            own, agents = home / "antigravity-cli", home / "config/agents"
            for folder in (own, agents):
                folder.mkdir(parents=True)
            (own / "settings.json").write_text(json.dumps(SETTINGS), encoding="utf-8")
            (agents / f"{AGENT}.md").write_text(PROFILE + system + "\n", encoding="utf-8")
            if self.login and self.login.is_file():
                shutil.copyfile(self.login, own / self.login.name)
            return [*self.command, *FLAGS, "--gemini-dir", str(home)], _environment(root)

        return Connection(prepare)

    def hears(self):
        """Whether this account's model gets sound. Asked once, in a conversation thrown away."""
        if self.sound is None:
            process = self._open("Critic")
            timer = threading.Timer(FIRST_START, process.expire)
            timer.start()
            try:
                process.begin(self.requested, time.monotonic() + FIRST_START, io.BytesIO())
                self.sound = process.hears
            finally:
                timer.cancel()
                timer.join()
                process.close()
        return self.sound

    def _turn(self, process, request, start, image_start, deadline, log):
        if process.session is None:
            process.begin(self.requested, deadline, log)
        while not process.events.empty():  # A title or a count that came after the last answer.
            process.notice(process.read(deadline, log))
        said = {}
        prompt = {"sessionId": process.session, "prompt": turn_input(request, start, image_start)}
        done = process.call("session/prompt", prompt, deadline, log, said)
        for text in said.values():
            if text.lstrip().startswith(TROUBLE):
                reason = " ".join(text.split(TROUBLE, 1)[1].split())[:300]
                raise NoAnswer(f"Antigravity could not answer: {reason}")
        if done.get("stopReason") != "end_turn":
            raise RuntimeError(f"Antigravity stopped early: {done.get('stopReason')}")
        if len(said) != 1:  # It tries again by itself and leaves the pieces of every try.
            raise RuntimeError(f"Antigravity gave {len(said)} messages instead of one answer")
        same = process.shown is None or process.model in process.shown
        require(same, "Antigravity changed its model")
        answer, fenced = live.unwrap(*said.values())
        return answer, {
            "model": process.model,
            "session_id": process.session,
            "cli_version": process.version,
            "usage": done.get("usage"),
            "fenced": fenced,
        }
