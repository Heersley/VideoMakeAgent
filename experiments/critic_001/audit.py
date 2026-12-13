"""Host-side consistency checks and unblinding after all answers exist."""
import json
from pathlib import Path
import re
import sys

from prepare import digest, schedule
from review import command, inputs


def audit(batch):
    manifest = json.loads((batch / "private/manifest.json").read_bytes())
    planned = schedule(manifest["seed"])
    if len(manifest["runs"]) != len(planned):
        raise ValueError("incomplete schedule")
    threads, rows = set(), []
    for (rid, run), (group, order) in zip(manifest["runs"].items(), planned):
        packet = batch / "packets" / rid
        images, prompt = inputs(packet, run)
        folder = batch / "results" / rid
        info = json.loads((folder / "run.json").read_bytes())
        answer = (folder / "raw.md").read_text(encoding="utf-8")
        events = [json.loads(line) for line in (folder / "events.jsonl").read_bytes().splitlines()]
        if [e["type"] for e in events] != ["thread.started", "turn.started", "item.completed", "turn.completed"]:
            raise ValueError(f"inspect events before inclusion: {rid}")
        thread = events[0]["thread_id"]
        if thread in threads:
            raise ValueError("shared thread")
        threads.add(thread)
        item = events[2]["item"]
        checks = [
            info["exit_code"] == 0, not info["inspect"],
            info["command"][1:] == command(packet, images)[1:],
            (folder / "prompt.txt").read_bytes() == prompt,
            item["phase"] == "final_answer", item["type"] == "agent_message",
            answer == item["text"].replace("\r\n", "\n"),
            group == run["group"], order == [run["mapping"][k] for k in ("C1", "C2")],
        ]
        if not all(checks):
            raise ValueError(f"input/output mismatch: {rid}")
        match = re.fullmatch(r"选择\s*(C[12]|并列|证据不足)", answer.splitlines()[0].strip("* "))
        if not match:
            raise ValueError(f"inspect verdict manually: {rid}")
        choice = match[1]
        source = run["mapping"].get(choice)
        rows.append(dict(run=rid, group=group, order=order, choice=choice, source=source,
                         feedback=manifest["user_feedback"].get(str(source)),
                         seconds=info["seconds"], usage=events[-1]["usage"],
                         raw_sha256=digest(folder / "raw.md")))
    return rows


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1]).resolve()), indent=2, ensure_ascii=False))
