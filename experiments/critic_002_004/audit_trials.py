"""Unblind only complete, internally consistent runs. No LLM scoring."""
from pathlib import Path
import json
import re
import sys

from study import HERE, DATA, command, digest, prompt, read, schedule, invoke, inputs
from windows import ask, request, selection


def check(ok, location):
    if not ok:
        raise ValueError(f"inspect {location}")


def check_call(folder, hashes, text, threads, retry_missing=False):
    packet = folder / "packet"
    answer = folder / "answer"
    attachments = read(folder / "attachments.json")
    images = [packet / a["name"] for a in attachments]
    check(set(images) == set(packet.iterdir()) and all(p.resolve().parent == packet for p in images), packet)
    check(hashes == [a["sha"] for a in attachments] == list(map(digest, images)), packet)
    cmd = command(packet, images)
    failed = []
    for attempt in (0, 1):
        if attempt:
            answer = folder / "retry"
            if retry_missing and not answer.exists():
                invoke(cmd, text.encode(), answer)
        info = read(answer / "run.json")
        check(info["command"][1:] == cmd[1:], answer)
        check((answer / "prompt.txt").read_bytes() == text.encode(), answer)
        events = [json.loads(x) for x in (answer / "events.jsonl").read_bytes().splitlines()]
        thread = events[0]["thread_id"]
        check(thread not in threads, answer)
        threads.add(thread)
        types = [e["type"] for e in events]
        if not attempt and types == ["thread.started", "turn.started", "error", "turn.failed"]:
            check("usage limit" in events[2]["message"] and info["exit_code"]
                  and not (answer / "raw.md").exists(), answer)
            failed.append(dict(reason="usage limit", seconds=info["seconds"],
                               events_sha256=digest(answer / "events.jsonl")))
            continue
        check(not info["exit_code"] and types == [
            "thread.started", "turn.started", "item.completed", "turn.completed"], answer)
        break
    item = events[2]["item"]
    raw = answer / "raw.md"
    check(item["type"] == "agent_message" and item["phase"] == "final_answer"
          and raw.read_bytes() == item["text"].encode(), raw)
    return item["text"], dict(raw_sha256=digest(raw), seconds=info["seconds"], failures=failed,
                             host=info["host"], usage=events[-1]["usage"])


def frame_hashes(folder, selection):
    records = read(folder / "frames.json")
    check([row["label"] for row in records] == list(selection), folder)
    hashes = []
    for row in records:
        indices = selection[row["label"]]
        check(indices == row["indices"] and row["seconds"] == [round(i/30, 2) for i in indices], folder)
        check(len(row["hashes"]) == (len(indices)+11)//12, folder)
        hashes.extend(row["hashes"])
    check(hashes == [digest(folder / f"{i}.jpg") for i in range(len(hashes))], folder)
    return hashes


def audit(batch, retry_missing=False):
    plan = read(batch / "plan.json")
    check(list(plan["trials"].values()) == list(schedule(plan["seed"])), batch)
    check(plan["protocol"] == digest(HERE / "PLAN.md"), batch)
    library = Path(plan["library"])
    originals = read(library / "private/manifest.json")["runs"]
    for reverse in (False, True):
        source = plan["packets"][str(reverse)]
        packet = Path(source["images"][0]).parent
        check(packet.parent == library / "packets", packet)
        run = originals[packet.name]
        check([run["mapping"][k] for k in ("C1", "C2")] == [int(reverse), 1-int(reverse)], packet)
        check([run["mapping"][f"R{i}"] for i in range(1, 6)] == list(range(2, 7)), packet)
        images, _ = inputs(packet, run)
        check(images == list(map(Path, source["images"])) and source["seconds"] == run["seconds"], packet)
        check(list(map(digest, images)) == source["hashes"], packet)
    threads, rows = set(), []
    for rid, trial in plan["trials"].items():
        folder = batch / "runs" / rid
        key, rev = trial["key"], trial["reverse"]
        text = prompt(key)
        check(text == plan["prompts"][key], folder)
        source = plan["packets"][str(rev)]
        hashes = source["hashes"]
        pages, refs = hashes[:6], hashes[6:]
        row = dict(id=rid, **trial)
        if key.startswith("4"):
            fixed = frame_hashes(folder / "fixed", selection(rev, key == "4B"))
            pages = fixed if key == "4B" else pages + fixed
        if key == "4D":
            raw, row["selection"] = check_call(folder / "select", pages + refs, ask(text, rev), threads)
            chosen = request(raw, rev)
            row["starts"] = {label: indices[0]//30 for label, indices in chosen.items()}
            pages += frame_hashes(folder / "extra", chosen)
            text += "\n本轮已完成选窗，补充抽帧位于参考片之前。申请起始秒（- 表示放弃）\n" + raw
        raw, row["final"] = check_call(folder / "final", pages + refs, text, threads, retry_missing)
        choice = re.fullmatch(r"选择\s*(C1|C2|并列|各有优劣|证据不足)", raw.splitlines()[0].strip("* "))
        check(choice, folder)
        row["choice"] = choice[1]
        row["film"] = (1 + ((int(choice[1][-1])-1) ^ int(rev)) if choice[1] in ("C1", "C2") else choice[1])
        rows.append(row)
    return sorted(rows, key=lambda r: (r["key"] != "A", r["key"], r["rep"], r["reverse"]))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--retry-missing", action="store_true")
    args = parser.parse_args()
    batch = args.batch.resolve()
    check(batch.parent == DATA and re.fullmatch("[a-f0-9]{12}", batch.name), batch)
    results = audit(batch, args.retry_missing)
    print(json.dumps(results, ensure_ascii=False, indent=2))
