"""Same anonymous overview and preference, with or without the Critic media tools."""
import argparse
import base64
import io
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from critic.harness import ROLE, run_agent
from critic.screening import legacy_film, media_tools
from experiments.critic_001.prepare import save, sheets
from experiments.critic_005.cli_model import CliModel
from experiments.critic_006.prepare import movies

TASK = "请独立评审这两部作品。用户偏好是作品面向观众，优先整体质量、艺术表现与创意，阅读体验其次。"
LIMIT = 5


def overview(films):
    blocks = [{"type": "text", "text": TASK}]
    for label, film in films.items():
        pages, _ = sheets(film.video, label, 3)
        for page in pages:
            stream = io.BytesIO()
            page.save(stream, "JPEG", quality=94, subsampling=0)
            url = "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode("ascii")
            blocks.append({"type": "image_url", "image_url": {"url": url}})
    return blocks


def judge(root, content, tools):
    model = CliModel(work=root / "calls", action_budget=LIMIT if tools else 0)
    if tools:
        messages = run_agent(model, content, tools, limit=LIMIT)
    else:
        messages = [model.bind_tools([]).invoke([SystemMessage(content=ROLE), HumanMessage(content=content)])]
    actions = [dict(name=c["name"], args=c["args"]) for msg in messages
               for c in getattr(msg, "tool_calls", [])]
    save(root / "result.json", dict(actions=actions, final=messages[-1].content))


def inputs(library, batch):
    for name in ("context", "access"):
        if not (batch / name / "raw.md").is_file():
            raise ValueError("Run and check the isolation probes first")
    folder = batch / "private"
    mapping = json.loads((folder / "mapping.json").read_bytes())
    if list(mapping) != ["A", "B"] or sorted(mapping.values()) != [0, 1]:
        raise ValueError("Invalid mapping")
    paths = movies(library)
    films = {label: legacy_film(paths[index], folder / f"{label}.json")
             for label, index in mapping.items()}
    return overview(films), media_tools(films)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("library", type=Path)
    parser.add_argument("batch", type=Path)
    args = parser.parse_args()
    batch = args.batch.resolve()
    content, tools = inputs(args.library, batch)
    trials = batch / "trials"
    trials.mkdir()
    ids = {arm: secrets.token_hex(6) for arm in ("fixed", "agent")}
    save(batch / "private/arms.json", ids)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(judge, trials / ids[arm], content, actions)
                for arm, actions in [("fixed", []), ("agent", tools)]]
        for job in jobs:
            job.result()
