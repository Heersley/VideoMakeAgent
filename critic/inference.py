"""One audited LangChain model boundary, shared by independent and discussion graphs."""

import base64
import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field, PrivateAttr

from critic import codex_isolated
from critic.protocol import (
    ACTION_NAMES,
    CONTACT,
    DEFAULT_ACTION_BUDGET,
    DIALOGUE,
    decode,
    instructions,
    parse_answer,
)
from critic.providers import open_provider, settings

__all__ = ["InferenceModel", "settings"]


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def history_blocks(messages):
    """Render portable content only. Never replay a provider's private reasoning or metadata."""
    history, images = [], []
    for msg in messages:
        parts = []
        calls = getattr(msg, "tool_calls", [])
        for part in msg.content_blocks:
            if part["type"] == "text":
                parts.append(part["text"])
            elif part["type"] == "image":
                if part.get("mime_type") != "image/jpeg" or not part.get("base64"):
                    raise ValueError("Expected embedded JPEG")
                images.append("data:image/jpeg;base64," + part["base64"])
                parts.append(f"[附图 {len(images)}]")
            elif part["type"] == "tool_call" and msg.type == "ai":
                if not any(
                    all(part[k] == call[k] for k in ("name", "id", "args")) for call in calls
                ):
                    raise ValueError("Unmatched tool call")
            elif part["type"] != "reasoning" or msg.type != "ai":
                raise ValueError("Unsupported block")
        entry = {"role": msg.type, "content": parts or [""], "calls": calls, "name": msg.name}
        if msg.type == "ai" and "communication" in msg.additional_kwargs:
            entry["communication"] = msg.additional_kwargs["communication"]
        history.append(entry)
    return history, images


@dataclass
class Request:
    system: str
    history: list
    images: list
    actions: list
    remaining: int

    def packet(self, start=0):
        return encode(
            {
                "available_actions": self.actions,
                "history": self.history[start:],
                "budget": f"剩余观察动作上限 {self.remaining}。",
            }
        )

    def content(self):
        return [
            {"type": "text", "text": self.packet()},
            *({"type": "image_url", "image_url": {"url": url}} for url in self.images),
        ]


def infer(session, request, root, discussion):
    """Persist the same request and verified result for every transport, even injected models."""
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
        prompt = request.system.replace("\n", " ") + "\n" + request.packet()
        codex_isolated._check_prompt(prompt)
        (response / "prompt.txt").write_bytes(prompt.encode())
        for index, url in enumerate(request.images, 1):
            (packet / f"{index}.jpg").write_bytes(
                base64.b64decode(url.split(",", 1)[1], validate=True)
            )
        raw = session.complete(request, info, response)
        (response / "raw.md").write_bytes(raw.encode())
        message = parse_answer(decode(raw), request.actions, discussion=discussion)
        if hasattr(session, "accepted"):
            session.accepted(request, history_blocks([message])[0][0])
        info["exit_code"] = 0
        return message
    except codex_isolated.IsolationViolation as error:
        info["inspect"] = [str(error)]
        raise
    finally:
        info["seconds"] = round(monotonic() - started, 3)
        (response / "run.json").write_text(encode(info), encoding="utf8")


class InferenceModel(BaseChatModel):
    work: Path
    action_budget: int = DEFAULT_ACTION_BUDGET
    discussion: bool = False
    provider: BaseChatModel | None = Field(default=None, exclude=True, repr=False)
    _session: object = PrivateAttr(default=None)

    @property
    def _llm_type(self):
        return "critic-inference"

    @contextmanager
    def session(self):
        if self._session is not None:
            yield self
            return
        with open_provider(self.provider) as session:
            self._session = session
            try:
                yield self
            finally:
                self._session = None

    def bind_tools(self, tools, **kwargs):
        schemas = [convert_to_openai_tool(t)["function"] for t in tools]
        if any(s["name"] not in ACTION_NAMES for s in schemas):
            raise ValueError("Unsupported Critic tool")
        return self.bind(schemas=schemas)

    def protocol(self, remaining):
        return instructions(self.discussion)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if not messages or messages[0].type != "system" or not isinstance(messages[0].content, str):
            raise ValueError("Missing Critic role")
        role = messages[0].content
        if self.discussion != (role == DIALOGUE):
            raise ValueError("Mismatched Critic phase")
        history, images = history_blocks(messages)
        start = max(i for i, item in enumerate(history) if item["role"] == "human")
        remaining = max(0, self.action_budget - sum(len(item["calls"]) for item in history[start:]))
        actions = list(kwargs.get("schemas", [])) if remaining else []
        if self.discussion:
            actions.append(CONTACT)
        request = Request(
            role + "\n" + self.protocol(remaining), history, images, actions, remaining
        )
        with self.session():
            answer = infer(self._session, request, self.work / uuid4().hex, self.discussion)
        return ChatResult(generations=[ChatGeneration(message=answer)])
