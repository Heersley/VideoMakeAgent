"""Rebuild the allowed visual inputs and compare them with the saved run, offline."""

import argparse
import base64
import io
import json
from pathlib import Path

from langchain_core.tools import StructuredTool
from langchain_core.utils.function_calling import convert_to_openai_tool

from critic import app_server, codex_isolated
from critic.inference import Request
from critic.playback import Playback
from critic.protocol import LEGACY_ROLE as ROLE
from critic.protocol import instructions
from critic.references import screening_tools
from critic.screening import Film
from experiments.critic_001.visual import sheets
from tools.render_text import make_screen_lookup
from tools.text_review import sha256

from .run import LIMIT, TASK, opening


def read(path):
    return json.loads(path.read_bytes())


def audit(trial, video, drawn):
    if not __debug__:
        raise RuntimeError("Review audit requires Python assertions enabled")
    film = Film(video, make_screen_lookup(drawn, video=video))
    result = read(trial / "result.json")
    playback = Playback(**result["playback"]) if result.get("format") == 3 else None
    bound = screening_tools(
        film,
        trial,
        sha256(video),
        result.get("references_sha256"),
        playback=playback,
        image_limit=result.get("limits", {}).get("images", 60),
    )
    if result.get("format") in (2, 3):
        from critic.replay import replay

        return replay(trial, result, opening(video), bound, playback)
    tools = {fn.__name__: fn for fn in bound}
    if "references_sha256" in result:
        # Legacy trials used earlier descriptions. Check the entire new schema,
        # including descriptions, to catch unintended guidance in reference runs.
        schemas = [
            convert_to_openai_tool(StructuredTool.from_function(fn))["function"] for fn in bound
        ]
    images = []
    if (trial / "overview.json").exists():
        # Original 007 archives included three unsolicited sheets.
        pages, seconds = sheets(video, "A", 3)
        assert seconds == read(trial / "overview.json")
        for page in pages:
            buf = io.BytesIO()
            page.save(buf, "JPEG", quality=94, subsampling=0)
            images.append(buf.getvalue())
        initial = [TASK, "[附图 1]", "[附图 2]", "[附图 3]"]
    else:
        initial = opening(video)
    # Archives created before budgets were recorded used five observations.
    limit = result.get("action_budget", 5)
    assert type(limit) is int and limit in (5, LIMIT)
    history = [["system", [ROLE]], ["human", initial]]
    calls = sorted(
        (trial / "calls").iterdir(), key=lambda p: read(p / "response/run.json")["started"]
    )
    assert len(calls) == len(result["actions"]) + 1 <= limit + 1
    threads = set()
    direct = 0
    turns = set()
    previous_images = 0
    for i, root in enumerate(calls):
        response = root / "response"
        info = read(response / "run.json")
        assert info["exit_code"] == 0
        if info.get("transport") in ("chat-completions", "langchain"):
            direct += 1
        elif info.get("transport") == "codex_app_server":
            assert not info["inspect"] and info["turn_id"] not in turns
            turns.add(info["turn_id"])
            threads.add(info["thread_id"])
            events = [
                json.loads(line) for line in (response / "events.jsonl").read_bytes().splitlines()
            ]
            app_server.check_log(events, info, (response / "raw.md").read_bytes().decode())
        else:
            assert not info["inspect"]
            events = (response / "events.jsonl").read_bytes().splitlines()
            threads.add(json.loads(events[0])["thread_id"])
            if info.get("transport") == "codex_isolated":
                with (response / "events.jsonl").open("rb") as stream:
                    raw, usage = codex_isolated._audit(stream, io.BytesIO())
                assert raw.encode() == (response / "raw.md").read_bytes()
                assert usage == info["usage"]
        prompt = (response / "prompt.txt").read_text(encoding="utf-8")
        packet = json.loads(prompt.split("\n", 1)[1])
        if info.get("transport") == "codex_app_server":
            assert info["start"] == (len(history) - 1 if i else 0)
            assert info["image_start"] == previous_images
            assert info["images_sent"] == len(images) - previous_images
            urls = ["data:image/jpeg;base64," + base64.b64encode(b).decode() for b in images]
            request = Request(
                ROLE + "\n" + instructions(False),
                packet["history"],
                urls,
                packet["available_actions"],
                limit - i,
            )
            sent = app_server.turn_input(request, info["start"], previous_images)
            assert app_server.digest(sent) == info["input_digest"]
            previous_images = len(images)
        if "references_sha256" in result:
            assert packet["available_actions"] == (schemas if i < limit else [])
            assert [h["name"] for h in packet["history"]] == [
                None,
                None,
                *(name for c in result["actions"][:i] for name in (None, c["name"])),
            ]
        assert {s["name"] for s in packet["available_actions"]} == (
            set()
            if (turns or direct or info.get("transport") == "codex_isolated") and i == limit
            else set(tools)
        )
        assert [[h["role"], h["content"]] for h in packet["history"]] == history
        assert [c for h in packet["history"] for c in h["calls"]] == result["actions"][:i]
        assert len(list((root / "packet").iterdir())) == len(images)
        for n, image in enumerate(images, 1):
            assert (root / "packet" / f"{n}.jpg").read_bytes() == image
        answer = read(response / "raw.md")
        print(root.name, len(images), info["seconds"], info["usage"])
        if i == len(calls) - 1:
            assert answer["final"] == result["final"] == (trial / "raw.md").read_bytes().decode()
            break
        action = result["actions"][i]
        assert action["name"] == answer["action"] and action["args"] == answer["args"]
        output = tools[action["name"]](**action["args"])
        history.append(["ai", [""]])
        content = []
        if isinstance(output, dict):
            content.append(json.dumps(output, ensure_ascii=False))
        else:
            for block in output:
                if block["type"] == "text":
                    content.append(block["text"])
                else:
                    images.append(base64.b64decode(block["image_url"]["url"].split(",")[1]))
                    content.append(f"[附图 {len(images)}]")
        history.append(["tool", content])
    if turns:
        assert len(turns) == len(calls) and len(threads) == 1
        print("Verified", len(turns), "App Server turns")
        return
    assert len(calls) in (len(threads), direct)
    print("Verified", len(calls), "direct requests" if direct else "CLI threads")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("trial", "video", "drawn"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    audit(args.trial, args.video, args.drawn)
