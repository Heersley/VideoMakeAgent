"""Explicit, non-fallback transports. Host actions are never delegated to a provider."""

import os
from contextlib import contextmanager
from urllib.parse import urlsplit

import httpx
from langchain.chat_models import init_chat_model
from langchain_core.globals import get_llm_cache
from langchain_core.messages import HumanMessage, SystemMessage

from critic import antigravity_isolated, claude_isolated, codex_isolated
from critic.playback import Playback
from critic.protocol import unique_fields


def _enabled(name, supported):
    value = os.getenv("VMA_CRITIC_" + name, "auto").strip().lower()
    if value not in ("auto", "0", "1"):
        raise ValueError(f"Expected VMA_CRITIC_{name} to be auto, 0 or 1")
    if value == "1" and supported is False:
        raise ValueError(f"Selected provider does not support {name.lower()} input")
    return supported is True if value == "auto" else value == "1"


def capabilities(session):
    """Never infer capabilities from a provider's or model's name."""
    if session.transport == "codex_app_server":
        audio = "audio" in session.input_modalities()
        video = False
    elif session.transport == claude_isolated.TRANSPORT:
        audio, video = False, False
    elif session.transport == "langchain":
        profile = session.model.profile or {}
        audio, video = profile.get("audio_inputs"), profile.get("video_inputs")
    else:
        audio, video = None, False
    return Playback(_enabled("AUDIO", audio), _enabled("VIDEO", video))


# Subscription hosts that own a live process. A worker keeps one per discussion.
SESSION_HOSTS = ("codex_isolated", "claude_isolated")


def settings():
    backend = os.getenv("VMA_CRITIC_BACKEND", "").strip()
    hosts = {
        "codex_isolated": codex_isolated,
        "claude_isolated": claude_isolated,
        "antigravity_isolated": antigravity_isolated,
    }
    if backend in hosts:
        return backend, hosts[backend].settings()
    model = os.getenv("VMA_CRITIC_MODEL", "").strip()
    if backend == "langchain":
        provider, _, name = model.partition(":")
        if not provider or not name:
            raise ValueError("Set VMA_CRITIC_MODEL to provider:model for LangChain")
        return backend, (provider, name)
    if backend != "api":
        raise RuntimeError(
            "Set VMA_CRITIC_BACKEND explicitly to api, langchain, codex_isolated "
            "or claude_isolated (antigravity_isolated is reserved)"
        )
    endpoint = os.getenv("VMA_CRITIC_URL", "").strip()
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
    return backend, (endpoint, model)


class ChatAPI:
    transport = "chat-completions"

    def __init__(self, client, endpoint, model):
        self.client = client
        self.endpoint = endpoint
        self.model = model

    def complete(self, request, info, folder):
        info["model"] = self.model
        response = self.client.post(
            self.endpoint,
            json={
                "model": self.model,
                "messages": request.chat_input(self.transport),
                "stream": False,
            },
        )
        if response.status_code != 200:
            raise RuntimeError(f"Critic endpoint returned HTTP {response.status_code}")
        data = response.json(object_pairs_hook=unique_fields)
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
        info["usage"] = data.get("usage")
        return msg["content"]


class LangChainChat:
    """Use an unbound chat model. Only the outer LangChain graph gets executable tools."""

    transport = "langchain"

    def __init__(self, model, name):
        if model.cache is not False and (model.cache is not None or get_llm_cache() is not None):
            model = model.model_copy(update={"cache": False})
        self.model = model
        self.name = name

    def complete(self, request, info, folder):
        info["model"] = self.name
        system, user = request.chat_input(self.transport)
        reply = self.model.invoke(
            [
                SystemMessage(content=system["content"]),
                HumanMessage(content=user["content"]),
            ]
        )
        if (
            reply.type != "ai"
            or reply.tool_calls
            or reply.invalid_tool_calls
            or reply.additional_kwargs.get("function_call")
            or reply.additional_kwargs.get("tool_calls")
            or reply.response_metadata.get("finish_reason")
            not in (None, "stop", "end_turn", "STOP")
            or reply.response_metadata.get("stop_reason") not in (None, "stop", "end_turn")
        ):
            raise ValueError("Unexpected provider action or incomplete answer")
        blocks = reply.content_blocks
        if not blocks or any(b["type"] not in ("text", "reasoning") for b in blocks):
            raise ValueError("Unexpected provider content")
        info["usage"] = reply.usage_metadata
        return "".join(b["text"] for b in blocks if b["type"] == "text")


@contextmanager
def open_provider(model=None):
    if model is not None:
        yield LangChainChat(model, type(model).__name__)
        return
    backend, config = settings()
    if backend == "codex_isolated":
        from critic.app_server import AppServer

        with AppServer(*config) as server:
            yield server
    elif backend == "claude_isolated":
        with claude_isolated.ClaudeCode(*config) as session:
            yield session
    elif backend == "langchain":
        provider, name = config
        chat = init_chat_model(name, model_provider=provider, max_retries=0)
        yield LangChainChat(chat, f"{provider}:{name}")
    else:
        key = os.getenv("VMA_CRITIC_API_KEY")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        with httpx.Client(
            timeout=600, trust_env=False, follow_redirects=False, headers=headers
        ) as client:
            yield ChatAPI(client, *config)
