"""Open single-film screening. No authoring inputs or previous review state."""
import argparse
from pathlib import Path

from langchain_core.messages import messages_to_dict

from critic.dialogue import seal
from critic.harness import DEFAULT_ACTION_BUDGET, run_agent
from critic.inference import InferenceModel, settings
from critic.screening import Film, duration, media_tools
from experiments.critic_001.visual import save
from tools.render_text import make_screen_lookup
from tools.text_review import sha256

TASK = "请独立评审这部作品。用户偏好是作品面向观众，优先整体质量、艺术表现与创意，阅读体验其次。"
LIMIT = DEFAULT_ACTION_BUDGET


def opening(video):
    return [TASK, f"作品编号 A，时长 {duration(video)} 秒。"]


def screen(batch, video, drawn):
    source = sha256(video), sha256(drawn)
    film = Film(video, make_screen_lookup(drawn, video=video))
    content = [{"type": "text", "text": text} for text in opening(video)]
    trial = batch / "trial"
    trial.mkdir()
    model = InferenceModel(work=trial / "calls", action_budget=LIMIT)
    messages = run_agent(model, content, media_tools({"A": film}), limit=LIMIT)
    save(trial / "messages.json", messages_to_dict(messages))
    actions = [call for m in messages for call in getattr(m, "tool_calls", [])]
    save(trial / "result.json", {
        "action_budget": LIMIT, "actions": actions, "final": messages[-1].content
    })
    with (trial / "raw.md").open("xb") as f:
        f.write(messages[-1].content.encode("utf-8"))
    if source != (sha256(video), sha256(drawn)):
        raise ValueError("Media changed during review")
    seal(batch / "discussion", trial, video, drawn)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("batch", "video", "drawn"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    settings()
    screen(args.batch.resolve(), args.video, args.drawn)
