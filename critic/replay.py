"""Reproduce compact first reviews from original media, without any inference calls."""

import json

from langchain_core.messages import (
    AIMessage,
    SystemMessage,
    messages_from_dict,
)
from langchain_core.tools import StructuredTool
from langchain_core.utils.function_calling import convert_to_openai_tool

from critic import app_server, claude_isolated
from critic.context import Context, Limits
from critic.evidence import MediaStore, verify_manifest
from critic.inference import prepare
from critic.protocol import (
    DEFAULT_ACTION_BUDGET,
    LEGACY_ROLE,
    ROLE,
    decode,
    instructions,
    parse_answer,
)


def read(path):
    return decode(path.read_bytes())


def replay(trial, result, opening, bound, playback=None):
    if not __debug__:
        raise RuntimeError("Review audit requires assertions enabled")
    archive = MediaStore(trial, readonly=True)
    memory = Context(archive, Limits(**result["limits"]), playback)
    role = ROLE if playback is not None else LEGACY_ROLE
    tools = {fn.__name__: fn for fn in [*bound, memory.tool()]}
    schemas = [
        convert_to_openai_tool(StructuredTool.from_function(fn))["function"]
        for fn in tools.values()
    ]
    limit = result["action_budget"]
    assert limit == DEFAULT_ACTION_BUDGET
    actions = result["actions"]
    messages = messages_from_dict(read(trial / "messages.json"))
    verify_manifest(trial, messages)
    assert len(messages) == 2 * len(actions) + 2
    assert messages[0].type == "human" and messages[0].content == [
        {"type": "text", "text": text} for text in opening
    ]
    roots = sorted((trial / "calls").iterdir(), key=lambda p: read(p / "response/run.json")["step"])
    assert len(roots) == len(actions) + 1 <= 2 * limit + 1
    provider = None
    previous = None
    seen_turns, threads, inits = set(), set(), {}
    for i, root in enumerate(roots):
        response = root / "response"
        info = read(response / "run.json")
        assert info["exit_code"] == 0 and info["step"] == i
        assert info["transport"] in (
            "codex_app_server",
            "chat-completions",
            "langchain",
            claude_isolated.TRANSPORT,
        )
        identity = (info["transport"], info["model"], info.get("pid"))
        if provider is None:
            provider = identity
        assert identity == provider
        request = prepare(
            [SystemMessage(content=role), *messages[: 2 * i + 1]],
            schemas,
            limit,
            False,
            lambda _: instructions(False),
            memory,
        )
        prompt = request.prompt().encode()
        assert (response / "prompt.txt").read_bytes() == prompt
        assert info["context"] == request.context and info["prompt_bytes"] == len(prompt)
        assert read(root / "packet/images.json") == request.images
        assert info["active_images"] == len(request.images)
        if playback is not None:
            assert read(root / "packet/media.json") == request.media
            assert info["active_media"] == len(request.media)
            assert not playback.video or info["transport"] == "langchain"
        raw = (response / "raw.md").read_bytes().decode()
        codex = info["transport"] == "codex_app_server"
        # Claude Code records from 0.19.0 were stateless and have no start field.
        continued = codex or (info["transport"] == claude_isolated.TRANSPORT and "start" in info)
        session = "thread_id" if codex else "session_id"
        if continued:
            if codex:
                assert not info["inspect"] and info["turn_id"] not in seen_turns
                seen_turns.add(info["turn_id"])
            if (
                previous is not None
                and previous[0] == request.history[:-1]
                and (request.images[: len(previous[1])] == previous[1])
                and request.media[: request.media_start(len(request.history) - 1)] == previous[3]
            ):
                start, offset = len(request.history) - 1, len(previous[1])
                assert info[session] == previous[2]
            else:
                start, offset = 0, 0
                assert info[session] not in threads
                threads.add(info[session])
            assert (start, offset) == (info["start"], info["image_start"])
            assert info["images_sent"] == len(request.images) - offset
            if playback is not None:
                assert info["media_sent"] == len(request.media) - request.media_start(start)
            events = [
                decode(line) for line in (response / "events.jsonl").read_bytes().splitlines()
            ]
            if codex:
                sent = app_server.turn_input(request, start, offset)
                assert app_server.digest(sent) == info["input_digest"]
                app_server.check_log(events, info, raw)
            else:
                sent = claude_isolated.turn_input(request, start, offset)
                assert claude_isolated.digest(sent) == info["input_digest"]
                inits[info[session]] = claude_isolated.check_log(
                    events, info, raw, inits.get(info[session])
                )
        else:
            assert info["images_sent"] == len(request.images)
            if playback is not None:
                assert info["media_sent"] == len(request.media)
            rebuilt = {"transport": info["transport"]}
            request.chat_input(rebuilt)
            assert info["input_digest"] == rebuilt["input_digest"]
            if info["transport"] == claude_isolated.TRANSPORT:
                events = [
                    decode(line) for line in (response / "events.jsonl").read_bytes().splitlines()
                ]
                claude_isolated.check_log(events, info, raw)
        answer = parse_answer(decode(raw), request.actions)
        request.validate(answer, memory)
        recorded = messages[2 * i + 1]
        assert isinstance(recorded, AIMessage) and recorded.content == answer.content
        if i == len(actions):
            assert not recorded.tool_calls and not answer.tool_calls
            assert answer.content == result["final"] == (trial / "raw.md").read_bytes().decode()
            break
        (call,) = answer.tool_calls
        action = actions[i]
        assert recorded.tool_calls == [action] and action == {**call, "id": action["id"]}
        actual = messages[2 * i + 2]
        assert (
            actual.type == "tool"
            and actual.tool_call_id == action["id"]
            and actual.name == action["name"]
        )
        value = tools[action["name"]](**action["args"])
        if isinstance(value, dict):
            expected = json.dumps(value, ensure_ascii=False)
        else:
            expected = archive.compact(value)
        assert actual.content == expected
        previous = (
            [*request.history, {"role": "ai", "content": [""], "calls": [action], "name": None}],
            request.images,
            info.get(session),
            request.media,
        )
    print(
        "Verified",
        len(roots),
        "requests,",
        len(threads),
        "ephemeral threads and all observed evidence",
    )
