"""The first review of one film: a fresh Critic, no notes from its makers, no earlier verdicts."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from creative_library.films import ROOT
from critic.context import Context, Limits
from critic.dialogue import open_discussion
from critic.evidence import MediaStore
from critic.harness import DEFAULT_ACTION_BUDGET, run_agent
from critic.inference import InferenceModel, settings
from critic.protocol import REFERENCE_BUDGET
from critic.references import opening as about_references
from critic.references import screening_tools, shelf
from critic.screening import Film, duration
from experiments.critic_001.visual import save
from tools.history import LOCAL, keep
from tools.render_text import make_screen_lookup

TASK = "请独立评审这部作品。用户偏好是作品面向观众，内容要适合它的受众，优先整体质量、艺术表现与创意，阅读体验其次。"
LIMIT = DEFAULT_ACTION_BUDGET


def opening(video, references=(), audience=None):
    """All that the Critic is told. audience: whom the film is for, only where the user has said so."""
    about = [f"用户说明，作品面向{audience}。"] if audience else []
    return [TASK, *about, f"作品编号 A，时长 {duration(video)} 秒。", *about_references(references)]


def same_length(video, drawn):
    """A text record of another version nearly always has another length."""
    record = json.loads(Path(drawn).read_bytes())
    return abs(record["frames"] / record["fps"] - duration(video)) < 0.1


def screen(batch, video, drawn, *, model=None, library=None, audience=None):
    if not same_length(video, drawn):
        raise ValueError("The text record does not belong to this film: their lengths differ")
    references = shelf(library)
    content = [{"type": "text", "text": text} for text in opening(video, references, audience)]
    trial = batch / "trial"
    trial.mkdir()
    context = Context(MediaStore(trial), Limits.configured())
    model = InferenceModel(
        work=trial / "calls", action_budget=LIMIT, references=REFERENCE_BUDGET if references else 0, provider=model, context=context
    )
    with model.session():
        context.playback = model.playback()
        tools = screening_tools(
            Film(video, make_screen_lookup(drawn)), library, playback=context.playback, image_limit=context.limits.images
        )
        messages = run_agent(model, content, tools, limit=LIMIT)
    save(trial / "messages.json", context.archive.serialize(messages))
    save(trial / "result.json", {
        "playback": asdict(context.playback),
        "limits": asdict(context.limits),
        "action_budget": LIMIT,
        "actions": [call for m in messages for call in getattr(m, "tool_calls", [])],
        "final": messages[-1].content,
    })
    (trial / "raw.md").write_text(messages[-1].content, encoding="utf-8", newline="\n")
    open_discussion(batch / "discussion", video, drawn)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path, help="a new folder, such as .local/reviews/12.23/片名_V1")
    for key in ("video", "drawn"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--audience", help="whom the film is for, in the user's own words, such as 信息学竞赛选手")
    args = parser.parse_args()
    settings()
    batch = args.batch.resolve()
    batch.mkdir(parents=True, exist_ok=True)
    screen(batch, args.video, args.drawn, library=ROOT, audience=args.audience)
    if batch.is_relative_to(LOCAL / "reviews"):
        keep(f"首评 {batch.name}", *(batch / "trial" / name for name in ("raw.md", "messages.json", "result.json")))
    print(batch / "trial/raw.md")
