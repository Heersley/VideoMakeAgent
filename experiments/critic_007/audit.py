"""Rebuild the allowed visual inputs and compare them with the saved run, offline."""

import argparse
import base64
import io
import json
from pathlib import Path

from critic.harness import ROLE
from critic.screening import Film, media_tools
from experiments.critic_001.visual import sheets
from tools.render_text import make_screen_lookup

from .run import LIMIT, TASK, opening


def read(path):
    return json.loads(path.read_bytes())


def audit(trial, video, drawn):
    film = Film(video, make_screen_lookup(drawn, video=video))
    tools = {fn.__name__: fn for fn in media_tools({"A": film})}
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
    result = read(trial / "result.json")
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
    for i, root in enumerate(calls):
        response = root / "response"
        info = read(response / "run.json")
        assert info["exit_code"] == 0
        if info.get("transport") == "chat-completions":
            direct += 1
        else:
            assert not info["inspect"]
            events = (response / "events.jsonl").read_bytes().splitlines()
            threads.add(json.loads(events[0])["thread_id"])
        prompt = (response / "prompt.txt").read_text(encoding="utf-8")
        packet = json.loads(prompt.split("\n", 1)[1])
        assert {s["name"] for s in packet["available_actions"]} == (
            set() if (direct or info.get("transport") == "codex_isolated") and i == limit else set(tools)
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
    assert len(calls) in (len(threads), direct)
    print("Verified", len(calls), "direct requests" if direct else "CLI threads")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("trial", "video", "drawn"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    audit(args.trial, args.video, args.drawn)
