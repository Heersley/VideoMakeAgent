"""Nothing changes the Creative Library before the user has agreed, whichever agent is at work.

A command in WRITES only leaves a draft beside the library, a small file anyone can read. `confirm` carries
drafts out, and it needs the user. The agent's host asks them in a window: its hook (gate.py) shows the drafts
and then passes on their digest. Without such a hook a person can still confirm in a terminal; an agent cannot.
"""

import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

WRITES = ("remember", "classify", "withdraw", "import", "approve", "revoke")  # every command that changes the library
KINDS = {"preference": "偏好", "feedback": "反馈", "experience": "经验", "inference": "推断"}
LEVELS = {  # how far a preference binds the Director; the user decides
    "must": ("底线", "必须遵守"),
    "aim": ("方向", "只说追求什么、放开什么，不规定做法"),
    "may": ("建议", "可以不采纳，也不用解释"),
}
PROOF = "shown.txt"  # for a host whose window cannot add to the command: good for an hour and for one use


def propose(root, action, args, about=None):
    """Keeps a change as a draft. The library itself is not touched."""
    folder = Path(root) / "drafts"
    folder.mkdir(parents=True, exist_ok=True)
    number = max((int(p.stem) for p in folder.glob("[0-9]*.json")), default=0) + 1
    draft = {"id": number, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), "action": action, "args": args, "about": about}
    with open(folder / f"{number:03d}.json", "x", encoding="utf-8") as file:
        json.dump(draft, file, ensure_ascii=False, indent=2)
    return draft


def waiting(root, numbers=()):
    """Drafts that wait for the user: the ones asked for, or all of them."""
    found = {int(p.stem): p for p in (Path(root) / "drafts").glob("[0-9]*.json")}
    if missing := [n for n in numbers if n not in found]:
        raise ValueError(f"No draft {', '.join(map(str, missing))} is waiting")
    return [json.loads(found[n].read_text(encoding="utf-8")) for n in sorted(set(numbers) or found)]


def drop(root, draft):
    (Path(root) / "drafts" / f"{draft['id']:03d}.json").unlink()


def digest(drafts):
    return hashlib.sha256(json.dumps(drafts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]


def describe(draft):
    """One draft in plain words, for the user. What it changes is quoted, a number alone tells them nothing."""
    a, about = draft["args"], draft.get("about")
    head = f"草稿 {draft['id']} · "
    level = "定为{}（{}）".format(*LEVELS[a["level"]]) if a.get("level") else ""
    match draft["action"]:
        case "remember":
            kind, scope = KINDS[a["kind"]] + (level and f"，{level}"), "所有作品" if a["scope"] == "*" else a["scope"]
            if old := a.get("supersedes"):
                return f"{head}改写第 {old} 条{kind}\n范围：{scope}\n原内容：{about}\n新内容：{a['body']}\n来源：{a['source']}"
            return f"{head}新增一条{kind}\n范围：{scope}\n内容：{a['body']}\n来源：{a['source']}"
        case "classify":
            return f"{head}第 {a['id']} 条偏好{level}\n内容不变：{about}\n依据：{a['source']}"
        case "withdraw":
            return f"{head}撤回第 {a['id']} 条\n原内容：{about}\n依据：{a['source']}"
        case "import":
            return f"{head}{'重建' if a.get('replace') else '导入'}影片索引\n作品：{about}\n影片：{a['video']}\n清单：{a['manifest']}"
        case "approve":
            return f"{head}把第 {a['shot']} 号片段开放给 Critic 参考\n片段：{about}\n标签：{' '.join(a['tags'])}\n依据：{a['evidence']}"
        case "revoke":
            return f"{head}不再把第 {a['shot']} 号片段给 Critic 参考\n片段：{about}"
    raise ValueError("Unknown kind of draft")


def leave_proof(root, shown):
    """Notes that a host is asking the user about these drafts right now."""
    (Path(root) / "drafts" / PROOF).write_text(shown, encoding="utf-8")


def take_proof(root):
    """Uses up the note, if there is one."""
    note = Path(root) / "drafts" / PROOF
    if not note.is_file():
        return None
    fresh, seen = time.time() - note.stat().st_mtime < 3600, note.read_text(encoding="utf-8")
    note.unlink()
    return seen if fresh else None


def accepted(root, drafts, shown=None):
    """The drafts the user agrees to. Raises when no user has been asked."""
    if shown := shown or take_proof(root):
        if shown != digest(drafts):
            raise ValueError("These are not the drafts the user was shown. Ask again.")
        return drafts
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ValueError(
            "Nothing was written: the user has not been asked. Run this on its own: python -m creative_library confirm "
            + " ".join(str(d["id"]) for d in drafts)
            + " (the hook of Claude Code, Antigravity or Codex then asks the user; see creative_library/README.md)"
        )
    agreed = []
    for draft in drafts:
        print(f"\n{describe(draft)}")
        if input("写入片库？输入 y 写入，其他键先不写：").strip().lower() == "y":
            agreed.append(draft)
    return agreed
