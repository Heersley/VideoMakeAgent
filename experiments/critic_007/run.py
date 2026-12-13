"""Open single-film screening. No authoring inputs or previous review state."""
import argparse
import base64
import io
from pathlib import Path

from langchain_core.messages import messages_to_dict

from critic.dialogue import seal
from critic.harness import run_agent
from critic.screening import Film, media_tools
from experiments.critic_001.prepare import save, sheets
from experiments.critic_005.cli_model import CliModel
from tools.render_text import make_screen_lookup
from tools.text_review import sha256

TASK = "请独立评审这部作品。用户偏好是作品面向观众，优先整体质量、艺术表现与创意，阅读体验其次。"
LIMIT = 5


def screen(batch, video, drawn):
    for check in ("context", "access"):
        if not (batch / check / "raw.md").is_file():
            raise ValueError("Run and verify both isolation probes first")
    source = sha256(video), sha256(drawn)
    film = Film(video, make_screen_lookup(drawn, video=video))
    pages, seconds = sheets(video, "A", 3)
    content = [{"type": "text", "text": TASK}]
    for page in pages:
        buf = io.BytesIO()
        page.save(buf, "JPEG", quality=94, subsampling=0)
        url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        content.append({"type": "image_url", "image_url": {"url": url}})
    trial = batch / "trial"
    trial.mkdir()
    save(trial / "overview.json", seconds)
    model = CliModel(work=trial / "calls", action_budget=LIMIT)
    messages = run_agent(model, content, media_tools({"A": film}), limit=LIMIT)
    save(trial / "messages.json", messages_to_dict(messages))
    actions = [call for m in messages for call in getattr(m, "tool_calls", [])]
    save(trial / "result.json", {"actions": actions, "final": messages[-1].content})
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
    screen(args.batch.resolve(), args.video, args.drawn)
