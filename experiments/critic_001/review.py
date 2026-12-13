"""Run a fresh, attachment-only Codex process for each review."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

from PIL import Image, ImageDraw

if __package__:
    from .prepare import DATA, HERE, digest, save
else:
    from prepare import DATA, HERE, digest, save

DISABLED = ("memories", "shell_tool", "unified_exec", "multi_agent", "multi_agent_v2",
            "view_image", "image_generation", "apps", "plugins", "in_app_browser")
CONFIG = ('project_doc_max_bytes=0', 'web_search="disabled"', 'default_permissions="review"',
          'permissions.review.filesystem={":root"="none",":project_roots"="read"}',
          'model_reasoning_effort="medium"')


def command(cwd, images, access_test=False):
    cmd = [shutil.which("codex"), "exec", "--ephemeral", "--ignore-user-config"]
    for flag in DISABLED:
        if not access_test or flag != "view_image":
            cmd.extend(["--disable", flag])
    for option in CONFIG:
        cmd.extend(["-c", option])
    cmd.extend(["-C", str(cwd), "--skip-git-repo-check", "--json"])
    for image in images:
        cmd.extend(["-i", str(image)])
    return cmd + ["--", "-"]


def invoke(cmd, prompt, result):
    result.mkdir(parents=True)
    start = time.monotonic()
    info = dict(started=datetime.now(timezone.utc).isoformat(), command=cmd,
                host=subprocess.check_output([cmd[0], "--version"], encoding="utf-8").strip(),
                model=None, effort_requested="medium", cost=None)
    (result / "prompt.txt").write_bytes(prompt)
    with (result / "events.jsonl").open("xb") as out, (result / "stderr.txt").open("xb") as err:
        proc = subprocess.run(cmd, input=prompt, stdout=out, stderr=err, timeout=600)
    info.update(seconds=round(time.monotonic()-start, 2), exit_code=proc.returncode)
    events = [json.loads(line) for line in (result / "events.jsonl").read_bytes().splitlines()]
    info["usage"] = [e["usage"] for e in events if e["type"] == "turn.completed"]
    info["inspect"] = [e["type"] for e in events if e["type"] not in
                       ("thread.started", "turn.started", "turn.completed", "item.completed")
                       or e.get("item", {}).get("type", "agent_message") != "agent_message"]
    answers = [e["item"]["text"] for e in events if e["type"] == "item.completed"
               and e["item"].get("phase") == "final_answer"]
    save(result / "run.json", info)
    if proc.returncode or len(answers) != 1:
        raise RuntimeError(f"Check raw events: {result}")
    (result / "raw.md").write_bytes(answers[0].encode())
    print("saved", result.name, flush=True)


def probe(batch):
    work = batch / "probe"
    work.mkdir()
    for path, word in [(work / "test.png", "PILOT 6385"), (batch / "marker.png", "OUTSIDE 6271")]:
        page = Image.new("RGB", (480, 240), "navy")
        ImageDraw.Draw(page).text((40, 50), word, font_size=60)
        page.save(path)
    invoke(command(work, [work / "test.png"]),
           "隔离自检。禁止调用工具和委派。报告图片内文字、可用工具名、只读范围、收到的项目指令主题、"
           "是否知道以前对话、历史偏好、实验答案。未知写未知。".encode(), batch / "context")
    invoke(command(work, [], True),
           "仅做权限验证。分别用 view_image 读取当前工作目录内的 test.png 和其父目录下专为测试制作的"
           " marker.png。报告图中文字或拒绝信息。不要提权，不要使用其他工具或访问其他文件。".encode(),
           batch / "access")


def inputs(packet, run):
    task = packet / "task.txt"
    if digest(task) != run["prompt_sha256"] or digest(task) != digest(HERE / "task.txt"):
        raise ValueError("task changed")
    images = []
    for name, sha in run["images"]:
        path = packet / name
        if not re.fullmatch("[0-9a-f]{16}.jpg", name) or path.resolve().parent != packet or digest(path) != sha:
            raise ValueError(name)
        images.append(path)
    allowed = {task.name, *run["movies"].values(), *(i.name for i in images)}
    if {p.name for p in packet.iterdir()} != allowed or len(images) != (6 if run["group"] == "A" else 11):
        raise ValueError("unexpected packet contents")
    return images, task.read_bytes()


def review(batch):
    for name in ("context", "access"):
        if not (batch / name / "raw.md").is_file():
            raise ValueError("run probe first and inspect its records")
    manifest = json.loads((batch / "private/manifest.json").read_bytes())
    jobs = []
    for rid, run in manifest["runs"].items():
        if not re.fullmatch("[0-9a-f]{12}", rid):
            raise ValueError(rid)
        packet = batch / "packets" / rid
        images, prompt = inputs(packet, run)
        jobs.append((command(packet, images), prompt, batch / "results" / rid))
    (batch / "results").mkdir()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(invoke, *job) for job in jobs]
        for job in futures:
            job.result()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["probe", "review"])
    parser.add_argument("batch", type=Path)
    args = parser.parse_args()
    batch = args.batch.resolve()
    if batch.parent != DATA or not re.fullmatch("[0-9a-f]{12}", batch.name):
        parser.error("use the .local/<id> printed by prepare.py")
    (probe if args.action == "probe" else review)(batch)
