"""Private stdio connection. One temporary Codex installation per active Critic session."""

import hashlib
import json
import os
import subprocess
import threading
from collections import deque
from contextlib import ExitStack
from pathlib import Path

from critic.codex_isolated import (
    CODE_MODE_DISABLED,
    IsolationViolation,
    _environment,
    _temporary_root,
)
from critic.protocol import decode

PROVIDER = "openai"
NOTICE = CODE_MODE_DISABLED["item"]["message"]


def require(condition, message="Unexpected App Server event or native tool"):
    if not condition:
        raise IsolationViolation(message)


def digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def turn_input(request, start, image_start):
    text = (
        request.packet(start)
        if not request.store
        else json.dumps(
            {
                "history": request.history[start:],
                "available_actions": [s["name"] for s in request.actions],
                **request.state(),
            },
            ensure_ascii=False,
        )
    )
    images = request.urls(image_start)
    audio = request.media_blocks("codex_app_server", request.media_start(start))
    if start and request.history[-1]["role"] == "tool":
        output = [{"type": "input_text", "text": text}]
        output.extend({"type": "input_image", "image_url": url} for url in images)
        output.extend({"type": "input_audio", "audio_url": url} for url in audio)
        return {"input": [], "toolOutput": {"name": request.history[-1]["name"], "output": output}}
    return {
        "input": [
            {"type": "text", "text": text},
            *({"type": "image", "url": url} for url in images),
            *({"type": "audio", "url": url} for url in audio),
        ]
    }


def _check_echo(item, sent):
    if "toolOutput" in sent:
        tool = sent["toolOutput"]
        require(
            item["type"] == "functionCallOutput"
            and item.get("name") == tool["name"]
            and item.get("namespace") is None
            and item.get("output") == tool["output"]
        )
    else:
        require(item["type"] == "userMessage")
        got = item["content"]
        require(len(got) == len(sent["input"]))
        for block, expected in zip(got, sent["input"]):
            require(all(block.get(k) == v for k, v in expected.items()))


def check_log(events, info, raw):
    """Audit the whitelisted lifecycle. Media and text are represented by digests."""
    kind = info["input_kind"]
    require(kind in ("userMessage", "functionCallOutput"))
    require(len(events) >= 6 and len(events) % 2 == 0)
    require(events[0]["event"] == "turn/started" and events[-1]["event"] == "turn/completed")
    require(all(e["thread"] == info["thread_id"] and e["turn"] == info["turn_id"] for e in events))
    seen = set()
    for first in range(1, len(events) - 1, 2):
        item_type = (
            kind if first == 1 else "agentMessage" if first == len(events) - 3 else "reasoning"
        )
        opened, closed = events[first : first + 2]
        require(opened["event"] == "item/started" and closed["event"] == "item/completed")
        require(opened["type"] == closed["type"] == item_type and opened["id"] == closed["id"])
        require(opened["id"] not in seen)
        seen.add(opened["id"])
        if item_type == "reasoning":
            require(set(opened) == set(closed) == {"event", "thread", "turn", "type", "id"})
    require(events[2]["digest"] == info["input_digest"] and events[-2]["digest"] == digest(raw))
    require(events[-1]["usage"] == info.get("usage"))


def _reasoning_id(item):
    # Reasoning is opaque provider state. Never copy its text into a log or a prompt.
    require(
        item["type"] == "reasoning"
        and set(item) <= {"id", "type", "content", "summary", "startedAtMs", "completedAtMs"}
    )
    require(isinstance(item["id"], str))
    return item["id"]


class AppServer:
    transport = "codex_app_server"

    def __init__(self, exe, auth):
        self.exe, self.auth = exe, auth
        self.stack = ExitStack()
        self.seq = 0
        self.thread = None
        self.retired = set()
        self.prefix = None
        self.image_count = 0
        self.image_prefix = []
        self.media_prefix = []
        self.initialized = False
        self.catalog_model = None
        self.modalities = None
        self.notified = False

    def __enter__(self):
        try:
            root = self.stack.enter_context(_temporary_root())
            self.cwd = root / "work"
            self.cwd.mkdir()
            self.proc = subprocess.Popen(
                [self.exe, "app-server", "--stdio", "--strict-config"],
                cwd=self.cwd,
                env=_environment(root, self.auth),
                shell=False,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.stack.callback(self._stop)
            return self
        except BaseException:
            self.stack.close()
            raise

    def __exit__(self, *exc):
        self.stack.close()

    def _stop(self):
        proc = self.proc
        try:
            try:
                proc.stdin.close()
                proc.wait(3)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()
        finally:
            proc.stdout.close()

    def _send(self, method, params=None):
        packet = {"method": method}
        if params is not None:
            self.seq += 1
            packet.update(id=self.seq, params=params)
        self.proc.stdin.write((json.dumps(packet, ensure_ascii=False) + "\n").encode())
        self.proc.stdin.flush()

    def _receive(self):
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("Codex App Server closed its response stream")
            try:
                event = decode(line)
            except ValueError:
                raise IsolationViolation("Malformed App Server event") from None
            require(isinstance(event, dict))
            if "id" in event:
                require("method" not in event, "App Server requested a host action")
                require(event["id"] == self.seq and type(event["id"]) is int)
                if "error" in event:
                    raise RuntimeError("Codex App Server rejected request")
                require(set(event) == {"id", "result"} and isinstance(event["result"], dict))
                return "result", event["result"]
            name, data = event.get("method"), event.get("params")
            require(isinstance(data, dict) and isinstance(name, str))
            if name == "account/updated":
                require(data.get("authMode") == "chatgpt", "Expected ChatGPT authentication")
                continue
            if name == "account/rateLimits/updated":
                continue
            if name == "remoteControl/status/changed":
                require(data["status"] == "disabled")
                continue
            if name == "error":
                raise RuntimeError("Codex inference failed. Check login, quota or connectivity")
            if (
                name in ("thread/closed", "thread/status/changed")
                and data["threadId"] in self.retired
            ):
                continue
            if name == "thread/started":
                require(
                    self.thread
                    and data["thread"]["id"] == self.thread
                    and data["thread"]["ephemeral"]
                )
                continue
            require(self.thread and data.get("threadId") == self.thread, "Unexpected Critic thread")
            if name == "warning":
                require(not self.notified and data.get("message") == NOTICE)
                self.notified = True
                continue
            if name == "thread/status/changed":
                require(
                    data["status"]["type"] in ("active", "idle")
                    and not data["status"].get("activeFlags")
                )
                continue
            return name, data

    def _rpc(self, method, params, *, early=None):
        self._send(method, params)
        kind, result = self._receive()
        # Notifications and RPC responses travel independently. Codex can announce
        # the turn (and echo its input) before acknowledging turn/start. Keep only
        # that bounded prefix, then audit it with the acknowledged turn ID below.
        if early is not None and kind == "turn/started":
            require(method == "turn/start" and not result["turn"]["items"])
            early.append((kind, result))
            kind, result = self._receive()
            expected = "functionCallOutput" if "toolOutput" in params else "userMessage"
            for name in ("item/started", "item/completed"):
                if kind == "result":
                    break
                require(kind == name and result["item"]["type"] == expected)
                early.append((kind, result))
                kind, result = self._receive()
        require(kind == "result")
        return result

    def _initialize(self):
        if not self.initialized:
            self._rpc("initialize", {"clientInfo": {"name": "vma_critic", "version": "1.0"}})
            self._send("initialized")
            self.initialized = True

    def input_modalities(self):
        if self.modalities is not None:
            return self.modalities
        timer = threading.Timer(60, self.proc.kill)
        timer.start()
        try:
            self._initialize()
            requested = os.getenv("VMA_CRITIC_CODEX_MODEL")
            models = self._rpc("model/list", {"limit": 100})["data"]
            entry = next(
                (
                    item
                    for item in models
                    if (item["id"] == requested if requested else item.get("isDefault"))
                ),
                None,
            )
            self.modalities = (
                tuple(entry.get("inputModalities", ["text", "image"]))
                if entry
                else ("text", "image")
            )
            if "audio" in self.modalities:
                self.catalog_model = entry["id"]
            return self.modalities
        finally:
            timer.cancel()
            timer.join()

    def _start(self, system):
        self._initialize()
        if self.thread is not None:
            self.retired.add(self.thread)
            self._rpc("thread/unsubscribe", {"threadId": self.thread})
        args = {
            "approvalPolicy": "never",
            "sandbox": "read-only",
            "cwd": str(self.cwd),
            "ephemeral": True,
            "modelProvider": PROVIDER,
            "baseInstructions": system,
        }
        model = os.getenv("VMA_CRITIC_CODEX_MODEL")
        if model:
            args["model"] = model
        response = self._rpc("thread/start", args)
        thread = response["thread"]
        require(
            thread["ephemeral"] is True
            and thread["id"]
            and thread["id"] not in self.retired
            and not thread["turns"]
            and not thread.get("parentThreadId")
            and not thread.get("forkedFromId")
            and Path(response["cwd"]).resolve() == self.cwd.resolve()
            and response["modelProvider"] == PROVIDER
            and response["approvalPolicy"] == "never"
            and response["sandbox"]["type"] == "readOnly"
            and response["sandbox"]["networkAccess"] is False
            and response["instructionSources"] == []
            and (not model or response["model"] == model),
            "Unexpected thread configuration",
        )
        require(
            not self.catalog_model or response["model"] == self.catalog_model,
            "Selected model differs from its capability declaration",
        )
        self.thread, self.model = thread["id"], response["model"]
        self.version = thread.get("cliVersion")
        self.system, self.notified = system, False

    def _turn(self, sent, info, log):
        early = deque()
        result = self._rpc("turn/start", {"threadId": self.thread, **sent}, early=early)["turn"]
        require(result["status"] == "inProgress" and not result["items"])
        tid = result["id"]
        info.update(
            turn_id=tid,
            input_digest=digest(sent),
            input_kind="functionCallOutput" if "toolOutput" in sent else "userMessage",
        )
        events = []
        raw = None
        started = False
        active = None
        echo = False
        reasoning = []
        while True:
            method, data = early.popleft() if early else self._receive()
            entry = {"event": method, "thread": self.thread, "turn": tid}
            if method == "turn/started":
                require(not started and data["turn"]["id"] == tid and not data["turn"]["items"])
                started = True
            elif method == "turn/completed":
                turn = data["turn"]
                if turn["status"] != "completed" or turn.get("error"):
                    raise RuntimeError("Codex did not complete the turn")
                require(turn["id"] == tid and raw is not None and not active)
                require(len(turn["items"]) >= 1)
                *prior, final = turn["items"]
                # Some versions omit all opaque items from the final public turn.
                if prior:
                    require([_reasoning_id(item) for item in prior] == reasoning)
                require(
                    final["type"] == "agentMessage"
                    and final["text"] == raw
                    and final["id"] == events[-1]["id"]
                )
                entry["usage"] = info.get("usage")
            else:
                require(started and data.get("turnId") == tid, "Unexpected App Server turn")
                if method == "thread/tokenUsage/updated":
                    usage = data["tokenUsage"]
                    require(all(type(n) is int and n >= 0 for n in usage["last"].values()))
                    info["usage"] = usage["last"]
                    info["context_window"] = usage.get("modelContextWindow")
                    continue
                if method == "item/agentMessage/delta":
                    require(active == ("agentMessage", data["itemId"]))
                    continue
                if method in (
                    "item/reasoning/summaryTextDelta",
                    "item/reasoning/summaryPartAdded",
                    "item/reasoning/textDelta",
                ):
                    require(active == ("reasoning", data["itemId"]))
                    continue
                require(method in ("item/started", "item/completed"))
                item = data["item"]
                kind = item["type"]
                require(
                    raw is None
                    and (
                        kind in ("agentMessage", "reasoning")
                        if echo
                        else kind == info["input_kind"]
                    )
                )
                require(isinstance(item["id"], str))
                if kind == "reasoning":
                    require(_reasoning_id(item) not in reasoning)
                if kind == "agentMessage":
                    require(
                        item.get("phase") in (None, "final_answer")
                        and not item.get("memoryCitation")
                        and not item.get("questions")
                        and not item.get("delivery")
                        and not item.get("tool_calls")
                        and not item.get("function_call")
                    )
                entry.update(type=kind, id=item["id"])
                if method == "item/started":
                    require(active is None)
                    active = kind, item["id"]
                else:
                    require(active == (kind, item["id"]))
                    active = None
                    if not echo:
                        _check_echo(item, sent)
                        entry["digest"] = info["input_digest"]
                        echo = True
                    elif kind == "reasoning":
                        reasoning.append(item["id"])
                    else:
                        raw = item["text"]
                        require(isinstance(raw, str))
                        entry["digest"] = digest(raw)
            events.append(entry)
            log.write(json.dumps(entry) + "\n")
            if method == "turn/completed":
                check_log(events, info, raw)
                return raw

    def complete(self, request, info, folder):
        # Rebuild only if the caller edited history, switched media, or folded observations.
        start = len(request.history) - 1
        if (
            self.thread is None
            or self.system != request.system
            or digest(request.history[:start]) != self.prefix
            or (request.store and request.images[: self.image_count] != self.image_prefix)
            or request.media[: request.media_start(start)] != self.media_prefix
        ):
            start = 0
            self.image_count = 0
        timer = threading.Timer(600, self.proc.kill)
        timer.start()
        try:
            if start == 0:
                self._start(request.system)
            sent = turn_input(request, start, self.image_count)
            if "active_media" in info:
                info.update(media_sent=len(request.media) - request.media_start(start))
            info.update(
                thread_id=self.thread,
                model=self.model,
                cli_version=self.version,
                inspect=[],
                pid=self.proc.pid,
                start=start,
                image_start=self.image_count,
                images_sent=len(request.images) - self.image_count,
            )
            with (folder / "events.jsonl").open("x", encoding="utf8") as log:
                return self._turn(sent, info, log)
        finally:
            timer.cancel()
            timer.join()

    def accepted(self, request, answer):
        self.prefix = digest([*request.history, answer])
        self.image_count = len(request.images)
        self.image_prefix = request.images[:] if request.store else []
        self.media_prefix = request.media[:]
