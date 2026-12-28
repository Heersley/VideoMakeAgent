"""Explicit, non-fallback transports. Host actions are never delegated to a provider."""

import os
from contextlib import contextmanager

import httpx
from langchain.chat_models import init_chat_model
from langchain_core.globals import get_llm_cache
from langchain_core.messages import HumanMessage, SystemMessage

from critic import antigravity_isolated, claude_isolated
from critic.codex_isolated import NoAnswer
from critic.playback import Playback
from critic.protocol import unique_fields
from critic.selection import HOSTS, SelectionError, choices, resolve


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
    elif session.transport == antigravity_isolated.TRANSPORT:
        # It takes MP4 as well, but how densely it samples one is unknown. Pictures are certain.
        audio, video = session.hears(), None
    elif session.transport == "langchain":
        profile = session.model.profile or {}
        audio, video = profile.get("audio_inputs"), profile.get("video_inputs")
    else:
        audio, video = None, False
    return Playback(_enabled("AUDIO", audio), _enabled("VIDEO", video))


# Subscription hosts that own a live process. A worker keeps one per discussion.
SESSION_HOSTS = tuple(f"{name}_isolated" for name in HOSTS)


def settings(choice=None):
    """The backend and what it starts with. Tells before a review begins that a program or its login is missing."""
    choice = choice or resolve()
    if choice.backend in SESSION_HOSTS:
        try:
            config = HOSTS[choice.service][0].settings()
        except RuntimeError as exc:
            raise SelectionError(f"{exc}\n{choices()}") from exc
        if choice.service != "codex":  # it takes its model when a session opens
            config = (config[0], choice.model or None, *config[2:])
        return choice.backend, config
    if choice.backend == "langchain":
        return choice.backend, tuple(choice.model.split(":", 1))
    return choice.backend, (choice.url, choice.model)


class ChatAPI:
    transport = "chat-completions"

    def __init__(self, client, endpoint, model):
        self.client = client
        self.endpoint = endpoint
        self.model = model

    def complete(self, request, info, folder):
        info["model"] = self.model
        try:
            response = self.client.post(
                self.endpoint,
                json={
                    "model": self.model,
                    "messages": request.chat_input(self.transport),
                    "stream": False,
                },
            )
        except httpx.HTTPError as error:
            raise NoAnswer(f"{self.endpoint} cannot be reached: {type(error).__name__}") from error
        if response.status_code != 200:
            raise NoAnswer(f"Critic endpoint returned HTTP {response.status_code}")
        data = response.json(object_pairs_hook=unique_fields)
        if isinstance(data.get("model"), str) and data["model"]:
            info["model"] = data["model"]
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
        try:
            reply = self.model.invoke(
                [
                    SystemMessage(content=system["content"]),
                    HumanMessage(content=user["content"]),
                ]
            )
        except Exception as error:  # every provider has its own. Only the name, for the text may quote a key
            raise NoAnswer(f"{self.name} did not answer: {type(error).__name__}") from error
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
def open_provider(model=None, choice=None):
    if model is not None:
        yield LangChainChat(model, type(model).__name__)
        return
    choice = choice or resolve()
    backend, config = settings(choice)
    if backend == "codex_isolated":
        from critic.app_server import AppServer

        with AppServer(*config, requested=choice.model) as server:
            yield server
    elif backend == "claude_isolated":
        with claude_isolated.ClaudeCode(*config) as session:
            yield session
    elif backend == "antigravity_isolated":
        with antigravity_isolated.Antigravity(*config) as session:
            yield session
    elif backend == "langchain":
        provider, name = config
        try:
            chat = init_chat_model(name, model_provider=provider, max_retries=0)
        except ImportError as error:
            raise SelectionError(f"还缺 {provider} 的 LangChain 集成包。{error}") from error
        yield LangChainChat(chat, f"{provider}:{name}")
    else:
        headers = {"Authorization": f"Bearer {choice.key}"} if choice.key else {}
        with httpx.Client(
            timeout=600, trust_env=False, follow_redirects=False, headers=headers
        ) as client:
            yield ChatAPI(client, *config)
