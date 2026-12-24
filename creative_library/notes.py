"""What the user wants, and what happened while films were made: two text files that anyone can open and edit.

偏好.md    底线, 方向, 建议: what the user decided, for good
经验.md    film by film: 反馈, the user's own words about that film only; 经验, what happened; 推测, a guess nobody has checked

A record keeps its number. Earlier wordings are in the local Git, see tools/history.py.
"""

import re
from datetime import datetime
from pathlib import Path

from creative_library import meaning

WISHES, STORY = "偏好.md", "经验.md"
LEVELS = {"底线": "必须遵守。", "方向": "只说追求什么、放开什么，做法由 Director 定。", "建议": "可以不采纳，也不用解释。"}
KINDS = {**dict.fromkeys(LEVELS, WISHES), "反馈": STORY, "经验": STORY, "推测": STORY}
EVERYWHERE = "所有作品"
HEAD = re.compile(r"^### (\d+) · (.+?) · (\d{4}-\d\d-\d\d)$")
START = {
    WISHES: "# 偏好\n\n用户定的，以后都算。每次开工先读。\n" + "".join(f"\n## {k}\n\n{v}\n" for k, v in LEVELS.items()),
    STORY: "# 经验\n\n按片子分。反馈是用户对那一部说的话，只算那一部；经验是发生过的事和结果；推测还没有验证。\n",
}


def read(root):
    """Every record: number, kind, subject, date and text."""
    found = []
    for name in (WISHES, STORY):
        path = Path(root) / name
        section = None
        for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else ():
            if line.startswith("## "):
                section, note = line[3:].strip(), None
            elif head := HEAD.match(line):
                number, other, date = head.groups()
                kind, subject = (section, other) if name == WISHES else (other, section)
                found.append(note := {"number": int(number), "kind": kind, "subject": subject, "date": date, "lines": []})
            elif section and note:
                note["lines"].append(line)
    return [{**{k: v for k, v in n.items() if k != "lines"}, "text": "\n".join(n["lines"]).strip()} for n in found]


def search(root, words):
    """Records in which the words occur, those with most of them first. Then records that say something similar in other words."""
    words = [w.lower() for w in words if w.strip()]
    scored = [(sum(w in f"{n['subject']} {n['kind']} {n['text']}".lower() for w in words), n) for n in read(root)]
    near = meaning.nearest(root, " ".join(words), [n for hits, n in scored if not hits], lambda n: n["text"], 5)
    return [n for hits, n in sorted(scored, key=lambda s: -s[0]) if hits], near


def entry(number, kind, subject, date, text, source):
    middle = subject if kind in LEVELS else kind
    return f"### {number} · {middle} · {date}\n\n{text.strip()}\n\n出处：{source.strip()}\n"


def insert(document, section, record):
    """The document with a record at the end of a section, which is added when it is new."""
    parts = re.split(r"(?m)^(?=## )", document)
    for i, part in enumerate(parts):
        if part.partition("\n")[0] == f"## {section}":
            parts[i] = part.rstrip("\n") + "\n\n" + record + ("\n" if i + 1 < len(parts) else "")
            return "".join(parts)
    return document.rstrip("\n") + f"\n\n## {section}\n\n{record}"


def write(root, kind, text, source, subject=None):
    """Adds one record and returns its number."""
    if kind not in KINDS:
        raise ValueError(f"One of {', '.join(KINDS)}")
    if not text.strip() or not source.strip():
        raise ValueError("A record needs a text and its source")
    if kind not in LEVELS and not subject:
        raise ValueError("Say which film this is about: --film")
    subject = subject or EVERYWHERE
    path = Path(root) / KINDS[kind]
    number = max((n["number"] for n in read(root)), default=0) + 1
    document = path.read_text(encoding="utf-8") if path.is_file() else START[path.name]
    record = entry(number, kind, subject, f"{datetime.now():%Y-%m-%d}", text, source)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(insert(document, kind if kind in LEVELS else subject, record), encoding="utf-8", newline="\n")
    return number
