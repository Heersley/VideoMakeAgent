"""A fresh Critic reviews one film, with the original brief when supplied."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from creative_library.films import ROOT
from critic.codex_isolated import NoAnswer
from critic.context import Context, Limits
from critic.dialogue import open_discussion
from critic.evidence import MediaStore
from critic.harness import DEFAULT_ACTION_BUDGET, run_agent
from critic.inference import InferenceModel, settings
from critic.protocol import READ_SKILL, REFERENCE_BUDGET
from critic.references import opening as about_references
from critic.references import screening_tools, shelf
from critic.screening import Film, duration
from critic.selection import SelectionError, explain, load_env, resolve
from critic.skills import CORE
from experiments.critic_001.visual import save
from tools.history import LOCAL, keep
from tools.locate import PROJECT
from tools.render_text import make_screen_lookup

TASK = "请以独立影评人的身份，依据观看体验评价这部匿名作品。\n\n创作原则"
PRINCIPLES = PROJECT / "docs/PRINCIPLES.md"
LIMIT = DEFAULT_ACTION_BUDGET


def principles():
    """What the user asks of a good work, word for word. The Director goes by the same page."""
    lines = [line for line in PRINCIPLES.read_text(encoding="utf-8").splitlines() if line.startswith("- ")]
    if not lines:
        raise ValueError(f"No principles in {PRINCIPLES.name}. Each one is a line that begins with '- '")
    return "\n".join(lines)


def opening(video, references=(), *, brief=None):
    parts = [f"{TASK}\n{principles()}", f"作品编号 A，时长 {duration(video)} 秒。"]
    if brief:
        parts.append(f"创作委托原文\n{brief}")
    return [*parts, *CORE.values(), *about_references(references)]


def same_length(video, drawn):
    """A text record of another version nearly always has another length."""
    record = json.loads(Path(drawn).read_bytes())
    return abs(record["frames"] / record["fps"] - duration(video)) < 0.1


def screen(batch, video, drawn, *, brief=None, model=None, library=None, choice=None):
    choice = choice or resolve(model=model)
    if not same_length(video, drawn):
        raise ValueError("The text record does not belong to this film: their lengths differ")
    references = shelf(library)
    content = [{"type": "text", "text": text} for text in opening(video, references, brief=brief)]
    trial = batch / "trial"
    trial.mkdir()
    context = Context(MediaStore(trial), Limits.configured())
    model = InferenceModel(
        work=trial / "calls", action_budget=LIMIT, references=REFERENCE_BUDGET if references else 0,
        provider=model, choice=choice, context=context
    )
    with model.session():
        context.playback = model.playback()
        tools = screening_tools(
            Film(video, make_screen_lookup(drawn)), library, playback=context.playback, image_limit=context.limits.images
        )
        messages = run_agent(model, content, tools, limit=LIMIT)
    save(trial / "messages.json", context.archive.serialize(messages))
    actions = [call for m in messages for call in getattr(m, "tool_calls", [])]
    save(trial / "result.json", {
        "reviewer": model.reviewer(),
        "playback": asdict(context.playback),
        "limits": asdict(context.limits),
        "action_budget": LIMIT,
        "actions": actions,
        "skills": [*CORE, *(c["args"]["name"] for c in actions if c["name"] == READ_SKILL)],
        "final": messages[-1].content,
    })
    (trial / "raw.md").write_text(messages[-1].content, encoding="utf-8", newline="\n")
    open_discussion(batch / "discussion", video, drawn)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brief", help="用户的创作要求原文，包含明确指定的受众和约束")
    parser.add_argument("--critic", metavar="WHO", help="for this review only, such as claude:opus, codex or api. See videomakeagent models")
    parser.add_argument("batch", type=Path, help="a new folder, such as .local/reviews/12.23/片名_V1")
    for key in ("video", "drawn"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    try:
        load_env()
        chosen = resolve(args.critic)
        settings(chosen)  # what is missing shows before anything is begun
    except SelectionError as exc:
        raise SystemExit(explain(exc)) from None
    batch = args.batch.resolve()
    if (batch / "trial").exists():
        raise SystemExit(f"{args.batch} 里已经有一场首评，做完没做完都留着。请换一个批次名字。")
    batch.mkdir(parents=True, exist_ok=True)
    try:
        screen(batch, args.video, args.drawn, brief=args.brief, library=ROOT, choice=chosen)
    except (SelectionError, NoAnswer) as exc:
        raise SystemExit(explain(exc)) from None
    if batch.is_relative_to(LOCAL / "reviews"):
        keep(f"首评 {batch.name}", *(batch / "trial" / name for name in ("raw.md", "messages.json", "result.json")))
    print(batch / "trial/raw.md")
