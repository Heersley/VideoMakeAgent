"""Explicit inference transports for the same Critic action protocol."""

import base64
import json
import math
import os
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool

from critic import codex_isolated
from critic.harness import ACTION_NAMES, DEFAULT_ACTION_BUDGET


def settings():
    backend = os.getenv("VMA_CRITIC_BACKEND", "").strip()
    if backend == "codex_isolated":
        return backend, codex_isolated.settings()
    if backend == "api":
        return backend, _api_settings()
    raise RuntimeError("Set VMA_CRITIC_BACKEND explicitly to api or codex_isolated")


def _api_settings():
    endpoint = os.getenv("VMA_CRITIC_URL", "").strip()
    model = os.getenv("VMA_CRITIC_MODEL", "").strip()
    if not endpoint or not model:
        raise RuntimeError("Set VMA_CRITIC_URL and VMA_CRITIC_MODEL for direct visual inference")
    url = urlsplit(endpoint)
    local = url.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or not (url.scheme == "https" or local and url.scheme == "http")
    ):
        raise ValueError("Expected HTTPS or local HTTP endpoint without credentials or query")
    return endpoint, model


def infer(role, prompt, images, result):
    backend, config = settings()
    if backend == "codex_isolated":
        return codex_isolated.infer(*config, prompt, images, result)
    endpoint, model = config
    key = os.getenv("VMA_CRITIC_API_KEY")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    protocol, packet = prompt.split("\n", 1)
    content = [{"type": "text", "text": packet}]
    content.extend({"type": "image_url", "image_url": {"url": url}} for url in images)
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": role + "\n" + protocol},
            {"role": "user", "content": content},
        ],
        "stream": False,
    }
    result.mkdir()
    (result / "prompt.txt").write_bytes(prompt.encode())
    start = monotonic()
    info = {
        "transport": "chat-completions",
        "model": model,
        "started": datetime.now(UTC).isoformat(),
        "exit_code": 1,
    }
    try:
        with httpx.Client(timeout=600, trust_env=False, follow_redirects=False) as client:
            response = client.post(endpoint, json=body, headers=headers)
        if response.status_code != 200:
            raise RuntimeError(f"Critic endpoint returned HTTP {response.status_code}")
        data = response.json()
        (choice,) = data["choices"]
        msg = choice["message"]
        if (
            choice["finish_reason"] != "stop"
            or msg["role"] != "assistant"
            or msg.get("tool_calls")
            or msg.get("function_call")
            or not isinstance(msg["content"], str)
        ):
            raise ValueError("Expected a single text response without native tool calls")
        (result / "raw.md").write_bytes(msg["content"].encode())
        info.update(usage=data.get("usage"), exit_code=0)
        return json.loads(msg["content"])
    finally:
        info["seconds"] = round(monotonic() - start, 2)
        (result / "run.json").write_text(json.dumps(info, indent=2), encoding="utf8")


class InferenceModel(BaseChatModel):
    work: Path
    action_budget: int = DEFAULT_ACTION_BUDGET

    @property
    def _llm_type(self):
        return "critic-inference"

    def bind_tools(self, tools, **kwargs):
        schemas = [convert_to_openai_tool(t)["function"] for t in tools]
        if any(s["name"] not in ACTION_NAMES for s in schemas):
            raise ValueError("Unsupported Critic tool")
        return self.bind(schemas=schemas)

    def protocol(self, remaining):
        return (
            '只返回一行 JSON。输出 {"final":"中文评审意见"}，或在有可用动作时返回 '
            '{"action":"动作名","args":{参数名:参数值}}。'
            f"剩余动作上限 {remaining}。\n"
        )

    def available_actions(self, role, observations):
        return observations

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        root = self.work / uuid4().hex[:12]
        packet = root / "packet"
        packet.mkdir(parents=True)
        images, history = [], []
        for m in messages:
            content = []
            for part in m.content if isinstance(m.content, list) else [m.content]:
                if isinstance(part, str):
                    content.append(part)
                elif part["type"] == "text":
                    content.append(part["text"])
                elif part["type"] == "image_url":
                    url = part["image_url"]["url"]
                    prefix, encoded = url.split(",", 1)
                    if prefix != "data:image/jpeg;base64":
                        raise ValueError("Expected embedded image")
                    path = packet / f"{len(images) + 1}.jpg"
                    path.write_bytes(base64.b64decode(encoded, validate=True))
                    images.append(url)
                    content.append(f"[附图 {len(images)}]")
                else:
                    raise ValueError("Unsupported block")
            history.append(
                {
                    "role": m.type,
                    "content": content,
                    "calls": getattr(m, "tool_calls", []),
                    "name": m.name,
                }
            )
            if m.type == "ai" and "communication" in m.additional_kwargs:
                history[-1]["communication"] = m.additional_kwargs["communication"]
        start = max((i for i, item in enumerate(history) if item["role"] == "human"), default=0)
        remaining = max(0, self.action_budget - sum(len(item["calls"]) for item in history[start:]))
        if messages[0].type != "system" or not isinstance(messages[0].content, str):
            raise ValueError("Missing Critic role")
        schemas = self.available_actions(
            messages[0].content, kwargs.get("schemas", []) if remaining else []
        )
        data = {"available_actions": schemas, "history": history}
        prompt = self.protocol(remaining) + json.dumps(data, ensure_ascii=False)
        answer = infer(messages[0].content, prompt, images, root / "response")
        msg = self.parse_answer(answer, schemas)
        return ChatResult(generations=[ChatGeneration(message=msg)])

    def parse_answer(self, answer, schemas):
        if not isinstance(answer, dict):
            raise TypeError("Expected a JSON object")
        if (
            set(answer) == {"final"}
            and isinstance(answer["final"], str)
            and answer["final"].strip()
        ):
            return AIMessage(content=answer["final"])
        if set(answer) != {"action", "args"} or not isinstance(answer["args"], dict):
            raise ValueError("Invalid action")
        name, args = answer["action"], answer["args"]
        allowed = {s["name"]: s["parameters"] for s in schemas if s["name"] in ACTION_NAMES}
        if not isinstance(name, str) or name not in allowed:
            raise ValueError("Unavailable action")
        props = allowed[name]["properties"]
        required = set(allowed[name].get("required", props))
        if not required <= set(args) <= set(props):
            raise ValueError("Unexpected tool arguments")
        for key, value in args.items():
            if props[key]["type"] == "string":
                if not isinstance(value, str):
                    raise ValueError("Expected text")
            elif props[key]["type"] == "integer":
                if type(value) is not int:
                    raise ValueError("Expected integer")
            elif type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError("Expected finite number")
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": uuid4().hex}])
