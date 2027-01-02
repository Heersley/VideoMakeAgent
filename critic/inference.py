"""One LangChain model boundary, shared by independent and discussion graphs."""

import base64
import json
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Literal
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field, PrivateAttr

from critic import codex_isolated
from critic.context import CapacityError, Context, Window, is_edit
from critic.evidence import MIME, history_blocks
from critic.protocol import (
    ACTION_NAMES,
    CONTACT,
    DEFAULT_ACTION_BUDGET,
    DIALOGUE,
    MANAGE,
    READ_SKILL,
    REFERENCES,
    about_reference,
    decode,
    instructions,
    next_look,
    parse_answer,
)
from critic.providers import capabilities, open_provider, settings
from critic.selection import Choice, resolve

__all__ = ["InferenceModel", "settings"]


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


@dataclass
class Request:
    system: str
    history: list
    images: list
    actions: list
    remaining: int

    references: int | None = None
    context: dict | None = None
    store: object = None
    media: list = field(default_factory=list)

    def state(self):
        state = {"budget": f"剩余观察动作上限 {self.remaining}。"}
        if self.references is not None:
            state["reference_budget"] = f"查外部参考片另有 {self.references} 次。"
        if self.context is not None:
            state["context"] = self.context
        return state

    def packet(self, start=0):
        return encode(
            {"available_actions": self.actions, "history": self.history[start:], **self.state()}
        )

    def urls(self, start=0):
        for image in self.images[start:]:
            yield self.store.url(image) if self.store else image

    def media_start(self, start):
        return sum(len(row.get("media_positions", [])) for row in self.history[:start])

    def media_blocks(self, transport, start=0):
        for item in self.media[start:]:
            kind = item["type"]
            data = self.store.encoded(item["sha256"], kind)
            if transport == "langchain":
                yield {"type": kind, "mime_type": MIME[kind], "base64": data}
            elif kind != "audio":
                raise ValueError("Unexpected video on this transport")
            elif transport == "chat-completions":
                yield {"type": "input_audio", "input_audio": {"data": data, "format": "wav"}}
            elif transport == "codex_app_server":
                yield "data:audio/wav;base64," + data
            else:
                raise ValueError("Unknown playback transport")

    def content(self, transport="langchain", start=0, image_start=0):
        """Visible rows from `start`, attachments first seen after `image_start`, then the state."""
        if not self.store:
            if start or image_start:
                raise ValueError("Only evidence-backed requests can be continued")
            return [
                {"type": "text", "text": self.packet()},
                *({"type": "image_url", "image_url": {"url": v}} for v in self.urls()),
            ]
        # Keep text and JPEGs adjacent and append-only. Changing the remaining
        # budget must not invalidate a prefix containing earlier observations.
        blocks = []
        images = iter(self.urls(image_start))
        media = iter(self.media_blocks(transport, self.media_start(start)))
        for entry in self.history[start:]:
            blocks.append({"type": "text", "text": encode(entry)})
            for _ in entry.get("image_positions", []):
                blocks.append({"type": "image_url", "image_url": {"url": next(images)}})
            for _ in entry.get("media_positions", []):
                blocks.append(next(media))
        state = {"available_actions": [s["name"] for s in self.actions], **self.state()}
        blocks.append({"type": "text", "text": encode(state)})
        return blocks

    def prompt(self):
        return self.system.replace("\n", " ") + "\n" + self.packet()

    def chat_input(self, transport):
        return [
            {"role": "system", "content": self.system},
            {"role": "user", "content": self.content(transport)},
        ]

    def validate(self, message, memory):
        if memory is None or not message.tool_calls:
            return
        (call,) = message.tool_calls
        if call["name"] == MANAGE:
            if is_edit(call) and not self.context["management_remaining"]:
                raise ValueError("Context management budget exhausted")
            memory.window.check(**call["args"])


def prepare(messages, schemas, budget, discussion, protocol, memory, references=0):
    if not messages or messages[0].type != "system" or not isinstance(messages[0].content, str):
        raise ValueError("Missing Critic role")
    role = messages[0].content
    if discussion != (role == DIALOGUE):
        raise ValueError("Mismatched Critic phase")
    store = memory.archive if memory else None
    history, images = history_blocks(messages, store)
    start = max(i for i, item in enumerate(history) if item["role"] == "human")
    calls = [c for h in history[start:] for c in h["calls"] if c["name"] != READ_SKILL]
    edits, elsewhere = sum(map(is_edit, calls)), sum(map(about_reference, calls))
    remaining, left = max(0, budget - len(calls) + edits + elsewhere), max(0, references - elsewhere)
    if edits > budget:
        raise ValueError("Critic budget exceeded")
    system = role + "\n" + protocol(remaining)
    status = None
    media = []
    actions = [s for s in schemas if remaining or left or s["name"] == READ_SKILL]
    if not left:
        actions = [s for s in actions if s["name"] not in REFERENCES]
    if memory:
        memory.left = {False: remaining, True: left}
        window = memory.window = Window(history, images, memory.limits)
        history, images = window.rows, window.images
        media = window.media
        for attachment in media:
            kind = attachment["type"]
            if not memory.playback or not getattr(memory.playback, kind):
                raise ValueError(f"Selected model cannot receive active {kind} evidence")
        status = window.status(budget - edits)
        if not window.original:
            actions = [s for s in actions if s["name"] != MANAGE]
        if window.skills:
            # Narrow validation without changing the cached system prompt.
            skill = deepcopy(next(s for s in actions if s["name"] == READ_SKILL))
            names = skill["parameters"]["properties"]["name"]
            names["enum"] = [n for n in names["enum"] if n not in window.skills]
            status["unread_skills"] = names["enum"]
            actions = [s for s in actions if s["name"] != READ_SKILL]
            if names["enum"]:
                actions.append(skill)
        system += "\n相同编号的附图对应同一张图片，可在不同时间出现。"
        system += "\n工具定义 " + encode([*schemas, *([CONTACT] if discussion else [])])
    if discussion:
        actions.append(CONTACT)
    return Request(system, history, images, actions, remaining, left if references else None, status, store, media)


def infer(session, request, root, discussion, memory):
    """Persist the same request and verified result for every transport, even injected models.

    Returns the message and whatever else the same answer asked for."""
    response = root / "response"
    packet = root / "packet"
    packet.mkdir(parents=True)
    response.mkdir()
    started = monotonic()
    info = {
        "transport": session.transport,
        "started": datetime.now(UTC).isoformat(),
        "exit_code": 1,
    }
    try:
        prompt = request.prompt()
        codex_isolated._check_prompt(prompt)
        (response / "prompt.txt").write_bytes(prompt.encode())
        if request.store:
            (packet / "images.json").write_bytes(encode(request.images).encode())
            if memory.playback is not None:
                (packet / "media.json").write_bytes(encode(request.media).encode())
                info.update(media_sent=len(request.media), active_media=len(request.media))
            info.update(
                step=sum(len(h["calls"]) for h in request.history),
                context=request.context,
                active_images=len(request.images),
                images_sent=len(request.images),
                prompt_bytes=len(prompt.encode()),
            )
        else:
            for index, url in enumerate(request.images, 1):
                (packet / f"{index}.jpg").write_bytes(
                    base64.b64decode(url.split(",", 1)[1], validate=True)
                )
        raw = session.complete(request, info, response)
        (response / "raw.md").write_bytes(raw.encode())
        first, *more = decode(raw)
        message = parse_answer(first, request.actions, discussion=discussion)
        request.validate(message, memory)
        if hasattr(session, "accepted"):
            session.accepted(request, history_blocks([message])[0][0])
        info["exit_code"] = 0
        return message, more, info.get("model")
    except RuntimeError as error:
        info["inspect"] = [str(error)]
        raise
    finally:
        info["seconds"] = round(monotonic() - started, 3)
        (response / "run.json").write_text(encode(info), encoding="utf8")


class InferenceModel(BaseChatModel):
    # A global LangChain answer cache would hand one review the answer of another.
    cache: Literal[False] = False
    work: Path
    action_budget: int = DEFAULT_ACTION_BUDGET
    references: int = 0  # looks at the shelf of external films, when there is one
    discussion: bool = False
    context: Context | None = Field(default=None, exclude=True, repr=False)
    provider: BaseChatModel | None = Field(default=None, exclude=True, repr=False)
    choice: Choice | None = Field(default=None, exclude=True, repr=False)
    _session: object = PrivateAttr(default=None)
    _actual: str | None = PrivateAttr(default=None)
    _waiting: list = PrivateAttr(default_factory=list)  # looks asked for together with the last one

    @property
    def _llm_type(self):
        return "critic-inference"

    @contextmanager
    def session(self):
        if self._session is not None:
            yield self
            return
        self.choice = self.choice or resolve(model=self.provider)
        with open_provider(self.provider, self.choice) as session:
            self._session = session
            try:
                yield self
            finally:
                self._session = None

    def reviewer(self):
        """Who answered, for our own record."""
        return self.choice.record(self._actual)

    def bind_tools(self, tools, **kwargs):
        schemas = [convert_to_openai_tool(t)["function"] for t in tools]
        if any(s["name"] not in ACTION_NAMES for s in schemas):
            raise ValueError("Unsupported Critic tool")
        return self.bind(schemas=schemas)

    def playback(self):
        if self._session is None:
            raise RuntimeError("No active Critic session")
        return capabilities(self._session)

    def protocol(self, remaining):
        return instructions(self.discussion)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        waiting, self._waiting = self._waiting, []
        try:
            request = prepare(
                messages,
                kwargs.get("schemas", []),
                self.action_budget,
                self.discussion,
                self.protocol,
                self.context,
                self.references,
            )
        except CapacityError:
            # The observation is valid, even though no further inference is possible.
            start = max(i for i, m in enumerate(messages) if m.type == "human")
            interruption = {
                "reason": "evidence_capacity",
                "messages": self.context.archive.serialize(messages[start:]),
            }
            self.work.mkdir(parents=True, exist_ok=True)
            (self.work / f"interrupted-{uuid4().hex}.json").write_bytes(
                encode(interruption).encode()
            )
            raise
        answer = next_look(waiting, request.actions) if messages[-1].type == "tool" else None
        if answer is None:
            with self.session():
                answer, waiting, actual = infer(
                    self._session, request, self.work / uuid4().hex, self.discussion, self.context
                )
                if self._actual and actual and actual != self._actual:
                    raise RuntimeError("Critic changed model within a session")
                self._actual = actual or self._actual
        self._waiting = waiting
        return ChatResult(generations=[ChatGeneration(message=answer)])
