"""Two technical fixtures with identical text draws. No original film or author notes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import secrets

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from critic.harness import review
from experiments.critic_005.cli_model import CliModel
from tools.render_text import RenderText

TASK = ("请检查这段复利动画的画面有没有明确告诉观众所假设的利率，是否值得补字。"
        "初始只给两个时间点。请说明初看能确定什么、最终证据是什么。")


def render(root, cover, font):
    root.mkdir(parents=True)
    video, drawn = root / "clip.mp4", root / "drawn.json"
    log = RenderText(fps=30)
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"mp4v"), 30, (640, 360))
    if not writer.isOpened():
        raise RuntimeError("Cannot create fixture")
    try:
        for i in range(90):
            log.frame(i)
            im = Image.new("RGB", (640, 360), "#0b1b26")
            canvas = ImageDraw.Draw(im)
            log.draw(lambda s: canvas.text((320, 100), s, font=font, anchor="mm"), "复利条件")
            if 15 <= i < 75:
                log.draw(lambda s: canvas.text((320, 250), s, font=font, anchor="mm"),
                         "假设名义年利率是 100%。", kind="subtitle")
            if cover:
                canvas.rectangle((0, 200, 639, 359), fill="#0b1b26")
            writer.write(cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR))
    finally:
        writer.release()
    log.save(drawn, video=video)
    cap = cv2.VideoCapture(str(video))
    try:
        for n in range(90):
            ok, frame = cap.read()
            if not ok or bool(frame[200:].max() > 200) != (not cover and 15 <= n < 75):
                raise RuntimeError("Unexpected test frame")
    finally:
        cap.release()


def run(root):
    messages = review(CliModel(work=root / "calls"), root / "clip.mp4", root / "drawn.json",
                      TASK, [0.1, 2.9])
    actions = [dict(name=c["name"], args=c["args"]) for msg in messages
               for c in getattr(msg, "tool_calls", [])]
    (root / "result.json").write_text(json.dumps({"actions": actions, "final": messages[-1].content},
                                               ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--font", default="C:/Windows/Fonts/msyh.ttc")
    args = parser.parse_args()
    batch = args.batch.resolve()
    for name in ("context", "access"):
        if not (batch / name / "raw.md").is_file():
            parser.error("run and review isolation probes first")
    trials = batch / "trials"
    trials.mkdir()
    font = ImageFont.truetype(args.font, 32)
    mapping = {secrets.token_hex(6): flag for flag in (False, True)}
    for rid, cover in mapping.items():
        render(trials / rid, cover, font)
    (batch / "mapping.json").write_text(json.dumps(mapping), encoding="utf8")
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run, [trials / rid for rid in mapping]))
