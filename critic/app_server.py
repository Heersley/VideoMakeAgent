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
    if start and request.history[-1]["role"] == "tool":
        output = [{"type": "input_text", "text": text}]
        output.extend({"type": "input_image", "image_url": url} for url in images)
        return {"input": [], "toolOutput": {"name": request.history[-1]["name"], "output": output}}
    return {
        "input": [
            {"type": "text", "text": text},
            *({"type": "image", "url": url} for url in images),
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
    expected = [
        "turn/started",
        "item/started",
        "item/completed",
        "item/started",
        "item/completed",
        "turn/completed",
    ]
    require([e["event"] for e in events] == expected)
    require(all(e["thread"] == info["thread_id"] and e["turn"] == info["turn_id"] for e in events))
    for first, item_type in ((1, kind), (3, "agentMessage")):
        opened, closed = events[first : first + 2]
        require(opened["type"] == closed["type"] == item_type and opened["id"] == closed["id"])
    require(events[2]["digest"] == info["input_digest"] and events[4]["digest"] == digest(raw))
    require(events[5]["usage"] == info.get("usage"))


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

    def _start(self, system):
        if self.thread is None:
            self._rpc("initialize", {"clientInfo": {"name": "vma_critic", "version": "1.0"}})
            self._send("initialized")
        else:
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
                require(
                    len(turn["items"]) == 1
                    and turn["items"][0]["type"] == "agentMessage"
                    and turn["items"][0]["text"] == raw
                    and turn["items"][0]["id"] == events[-1]["id"]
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
                require(method in ("item/started", "item/completed"))
                item = data["item"]
                kind = item["type"]
                require(
                    kind == (info["input_kind"] if not echo else "agentMessage") and raw is None
                )
                require(isinstance(item["id"], str))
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
        ):
            start = 0
            self.image_count = 0
        timer = threading.Timer(600, self.proc.kill)
        timer.start()
        try:
            if start == 0:
                self._start(request.system)
            sent = turn_input(request, start, self.image_count)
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
