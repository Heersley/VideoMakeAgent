"""Open single-film screening. No authoring inputs or previous review state."""

import argparse
from dataclasses import asdict
from pathlib import Path

from langchain_core.messages import messages_from_dict

from creative_library.access import freeze
from critic.context import Context, Limits
from critic.dialogue import seal
from critic.evidence import MediaStore, manifest
from critic.harness import DEFAULT_ACTION_BUDGET, run_agent
from critic.inference import InferenceModel, settings
from critic.references import screening_tools
from critic.screening import Film, duration
from experiments.critic_001.visual import save
from tools.render_text import make_screen_lookup
from tools.text_review import sha256

TASK = "请独立评审这部作品。用户偏好是作品面向观众，优先整体质量、艺术表现与创意，阅读体验其次。"
LIMIT = DEFAULT_ACTION_BUDGET


def opening(video):
    return [TASK, f"作品编号 A，时长 {duration(video)} 秒。"]


def screen(batch, video, drawn, *, references=None, work=None, model=None):
    if (references is None) != (work is None):
        raise ValueError("Use --references and --work together")
    source = sha256(video), sha256(drawn)
    film = Film(video, make_screen_lookup(drawn, video=video))
    content = [{"type": "text", "text": text} for text in opening(video)]
    trial = batch / "trial"
    trial.mkdir()
    snapshot = freeze(references, trial, work, source[0]) if references is not None else None
    context = Context(MediaStore(trial), Limits.configured())
    model = InferenceModel(
        work=trial / "calls", action_budget=LIMIT, provider=model, context=context
    )
    with model.session():
        context.playback = model.playback()
        tools = screening_tools(
            film,
            trial,
            source[0],
            snapshot,
            playback=context.playback,
            image_limit=context.limits.images,
        )
        messages = run_agent(model, content, tools, limit=LIMIT)
    saved = context.archive.serialize(messages)
    save(trial / "messages.json", saved)
    save(trial / "evidence.json", manifest(messages_from_dict(saved)))
    actions = [call for m in messages for call in getattr(m, "tool_calls", [])]
    result = {
        "format": 3,
        "playback": asdict(context.playback),
        "limits": asdict(context.limits),
        "action_budget": LIMIT,
        "actions": actions,
        "final": messages[-1].content,
    }
    if snapshot:
        result["references_sha256"] = snapshot
    save(trial / "result.json", result)
    with (trial / "raw.md").open("xb") as f:
        f.write(messages[-1].content.encode("utf-8"))
    if source != (sha256(video), sha256(drawn)):
        raise ValueError("Media changed during review")
    seal(batch / "discussion", trial, video, drawn)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path, help="a new folder, such as .local/reviews/12.23/片名_V1")
    for key in ("video", "drawn"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--references", type=Path, help="library root for approved external shots")
    parser.add_argument("--work", help="shared work ID of all versions of the target")
    args = parser.parse_args()
    settings()
    args.batch.mkdir(parents=True, exist_ok=True)
    screen(args.batch.resolve(), args.video, args.drawn, references=args.references, work=args.work)
