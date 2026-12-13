"""Host-side trial registry. Never put the schedule or source labels in the packet."""
import argparse
import json
from pathlib import Path
import random
import re
import secrets
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "critic_001"))
from prepare import DATA, digest, save
from review import command, inputs, invoke

QUESTIONS = {
    "A": "你会把哪一部交给用户？",
    "2B": "哪一部拥有更优秀的视觉艺术表现和动画创意？",
    "2C": "哪一部更接近这些参考作品的创作水准和表现方式？",
    "2D": "哪一部更容易帮助普通观众理解 e 的数学特殊性？",
    "2E": "哪一部更适合手机端快速阅读？",
}
CONDITIONS = [*QUESTIONS, "3B", "3C", "4B", "4C", "4D"]
TYPES = {"3B": "「Vibe 知识大赏」类视频", "3C": "以数学为主题的创意科普动画"}
LIMITS = "仅依据所附带秒数抽帧，按页从左到右、从上到下看。没有声音或连续播放。禁止调用工具、委派或访问其他资料。"


def prompt(key):
    genre = TYPES.get(key, "抖音「Vibe 知识大赏」类视频")
    return (f"用户希望制作一部{genre}，选题为「自然对数的底数 e 为什么特殊」。"
            "请独立观看两部候选作品 C1、C2 和参考作品 R1–R5。"
            + QUESTIONS.get(key, QUESTIONS["A"]) + LIMITS +
            "首行严格写“选择 ”后接 C1、C2、并列、各有优劣或证据不足。"
            "正文限 220 字。两片各给一处带秒数的证据，说明决定性理由、值得保留的设计、"
            "主要问题、一项修改及代价。区分观察和推断，说明查看范围和局限。")


def schedule(seed):
    rng = random.Random(seed)
    for rep in (1, 2):
        block = [(key, reverse) for key in CONDITIONS for reverse in (False, True)]
        rng.shuffle(block)
        for key, reverse in block:
            yield dict(key=key, reverse=reverse, rep=rep)


def read(path):
    return json.loads(path.read_bytes())


def init(batch, library):
    manifest = read(library / "private/manifest.json")
    packets = {}
    for rid, run in manifest["runs"].items():
        if run["group"] == "B":
            images, _ = inputs(library / "packets" / rid, run)
            reverse = run["mapping"]["C1"] == 1
            packets[str(reverse)] = dict(images=[str(p) for p in images], seconds=run["seconds"],
                                         hashes=[h for _, h in run["images"]])
    if set(packets) != {"True", "False"} or packets["True"]["hashes"][6:] != packets["False"]["hashes"][6:]:
        raise ValueError("inconsistent reference library")
    seed = secrets.randbits(64)
    trials = {secrets.token_hex(6): t for t in schedule(seed)}
    save(batch / "plan.json", dict(seed=seed, packets=packets, library=str(library),
         trials=trials, prompts={k: prompt(k) for k in CONDITIONS}, protocol=digest(HERE / "PLAN.md")))


def present(folder, images, text):
    packet = folder / "packet"
    packet.mkdir(parents=True)
    records = []
    for src in images:
        dest = packet / (secrets.token_hex(8) + ".jpg")
        shutil.copyfile(src, dest)
        records.append(dict(name=dest.name, sha=digest(dest)))
    save(folder / "attachments.json", records)
    invoke(command(packet, [packet / i["name"] for i in records]), text.encode(), folder / "answer")


def trial(batch, plan, rid):
    t = plan["trials"][rid]
    key = t["key"]
    source = plan["packets"][str(t["reverse"])]
    images = list(map(Path, source["images"]))
    if list(map(digest, images)) != source["hashes"]:
        raise ValueError("changed materials")
    folder = batch / "runs" / rid
    text = plan["prompts"][key]
    if key.startswith("4"):
        from windows import observe
        images, text = observe(folder, plan, t, images, text)
    present(folder / "final", images, text)


def execute(batch, stage):
    plan = read(batch / "plan.json")
    if not all((batch / name / "raw.md").is_file() for name in ("context", "access")):
        raise ValueError("missing isolation probes")
    if digest(HERE / "PLAN.md") != plan["protocol"] or list(plan["trials"].values()) != list(schedule(plan["seed"])):
        raise ValueError("protocol changed")
    failures = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(trial, batch, plan, rid): rid for rid, t in plan["trials"].items()
                if t["key"].startswith("4") == (stage == "media") and not (batch / "runs" / rid).exists()}
        for job in as_completed(jobs):
            if job.exception():
                failures.append((jobs[job], str(job.exception())))
                print(failures[-1], flush=True)
    if failures:
        raise RuntimeError(failures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["init", "text", "media"])
    parser.add_argument("batch", type=Path)
    parser.add_argument("--library", type=Path, default=DATA / "856b3f7348a4")
    args = parser.parse_args()
    batch = args.batch.resolve()
    if batch.parent != DATA or not re.fullmatch("[a-f0-9]{12}", batch.name):
        parser.error("expected .local/<12 hex digits>")
    if args.stage == "init":
        init(batch, args.library.resolve())
    else:
        execute(batch, args.stage)
