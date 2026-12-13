"""Bounded observation tool for the two verified 30 fps films."""
from pathlib import Path
import re

from prepare import CANDIDATES, digest, save, sheets
import study

DURATION = (68, 168)
FIXED = ((10, 40), (6, 98))


def uniform(index):
    return list(range(45, DURATION[index]*30, 90))


def dense(index, start):
    if type(start) is not int or not 0 <= start <= DURATION[index]-4:
        raise ValueError("outside movie")
    return [start*30 + n*10 for n in range(12)]


def request(text, reverse):
    match = re.fullmatch(r"C1[ =]+(-|[0-9]{1,3})\s+C2[ =]+(-|[0-9]{1,3})", text.strip())
    if not match:
        raise ValueError("invalid observation request")
    return {f"C{i+1}": dense(i ^ int(reverse), int(value))
            for i, value in enumerate(match.groups()) if value != "-"}


def ask(text, reverse):
    return (text.split("首行严格")[0] +
            "此步仅选择是否进一步观察，不做评价。附图含每片概览和两段加密抽帧。"
            "可为每片自主申请一段 4 秒加密抽帧，每秒 3 帧，选最能降低判断不确定性的区间。"
            "只输出两行，第一行 C1 空格 起始整秒，第二行 C2 空格 起始整秒。"
            f"C1 范围 0–{DURATION[int(reverse)]-4}，C2 范围 0–{DURATION[1-int(reverse)]-4}。"
            "某片不需复看时将秒数写为半角减号。")


def capture(folder, plan, reverse, selection):
    library = Path(plan["library"]) / "private"
    info = study.read(library / "manifest.json")
    folder.mkdir()
    pages, records = [], []
    for label, indices in selection.items():
        index = (int(label[-1])-1) ^ int(reverse)
        movie = library / f"{index}.mp4"
        src = info["sources"][index]
        if src["source_sha256"] != CANDIDATES[index][1] or digest(movie) != src["sha256"]:
            raise ValueError("unverified candidate")
        images, seconds = sheets(movie, label, indices=indices)
        record = dict(label=label, indices=indices, seconds=seconds, hashes=[])
        for image in images:
            page = folder / f"{len(pages)}.jpg"
            image.save(page, quality=94, subsampling=0)
            record["hashes"].append(digest(page))
            pages.append(page)
        records.append(record)
    save(folder / "frames.json", records)
    return pages


def selection(reverse, regular):
    result = {}
    for pos in (0, 1):
        index = pos ^ int(reverse)
        result[f"C{pos+1}"] = (uniform(index) if regular else
                               [n for start in FIXED[index] for n in dense(index, start)])
    return result


def observe(folder, plan, trial, images, text):
    folder.mkdir(parents=True)
    reverse, key = trial["reverse"], trial["key"]
    frames = capture(folder / "fixed", plan, reverse, selection(reverse, key == "4B"))
    if key == "4B":
        return frames + images[6:], text
    base = images[:6] + frames
    if key == "4C":
        return base + images[6:], text
    step = folder / "select"
    study.present(step, base + images[6:], ask(text, reverse))
    answer = (step / "answer/raw.md").read_text(encoding="utf-8")
    chosen = request(answer, reverse)
    extra = capture(folder / "extra", plan, reverse, chosen)
    return base + extra + images[6:], text + "\n本轮已完成选窗，补充抽帧位于参考片之前。申请起始秒（- 表示放弃）\n" + answer
