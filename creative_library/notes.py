"""What the user wants, and what happened while films were made: two text files that anyone can open and edit.

偏好.md    底线, 方向, 建议: what the user decided, for good
经验.md    film by film: 反馈 from the user, 评语 from Critic, 经验 from observations, 推测 for unverified ideas

A record keeps its number. Earlier wordings are in the local Git, see tools/history.py.
"""

import re
from datetime import datetime
from pathlib import Path

from creative_library import meaning

WISHES, STORY = "偏好.md", "经验.md"
LEVELS = {"底线": "必须遵守。", "方向": "只说追求什么、放开什么，做法由 Director 定。", "建议": "可以不采纳，也不用解释。"}
KINDS = {**dict.fromkeys(LEVELS, WISHES), "反馈": STORY, "评语": STORY, "经验": STORY, "推测": STORY}
EVERYWHERE = "所有作品"
HEAD = re.compile(r"^### (\d+) · (.+?) · (\d{4}-\d\d-\d\d)$")
START = {
    WISHES: "# 偏好\n\n创作时遵守适用的底线。方向和建议按需查阅。\n" + "".join(f"\n## {k}\n\n{v}\n" for k, v in LEVELS.items()),
    STORY: "# 经验\n\n按片子分。反馈是用户对那一部说的话，只算那一部；评语来自 Critic；经验是发生过的事和结果；推测还没有验证。\n",
}


# Optional fields stay in the editable, versioned Markdown. Older entries need no migration.
FIELDS = {"condition": "适用条件", "design": "具体做法", "reason": "原因推测", "outcome": "观察结果"}
DETAIL = re.compile(r"^\*\*(适用条件|具体做法|原因推测|观察结果|反例)\*\* (.+)$", re.M)


def unpack(text):
    body, separator, source = text.partition("\n出处：")
    if not separator:
        body, source = text, ""
    details = dict(DETAIL.findall(body))
    other = details.pop("反例", "")
    return dict(summary=DETAIL.sub("", body).strip(), source=source.strip(), details=details,
                counter=int(other[1:]) if re.fullmatch(r"#\d{1,9}", other) else None)


def read(root, *, wishes_only=False):
    """Read records. Looking up constraints never opens the film history."""
    found = []
    files = (WISHES,) if wishes_only else (WISHES, STORY)
    for name in files:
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
    for n in found:
        n["text"] = "\n".join(n.pop("lines")).strip()
        n.update(unpack(n["text"]))
        n["contrasts"] = []
    by_id = {n["number"]: n for n in found if n["kind"] not in LEVELS}
    for n in by_id.values():
        other = by_id.get(n["counter"])
        if other and other is not n and other["number"] not in n["contrasts"]:
            n["contrasts"].append(other["number"])
            other["contrasts"].append(n["number"])
    return found


def search(root, words, *, records=None):
    """Records in which the words occur, those with most of them first. Then records that say something similar in other words."""
    words = [w.lower() for w in words if w.strip()]
    records = read(root) if records is None else records
    scored = [(sum(w in f"{n['subject']} {n['kind']} {n['text']}".lower() for w in words), n) for n in records]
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


def write(root, kind, text, source, subject=None, *, counter_to=None, **fields):
    """Adds one record and returns its number."""
    if kind not in KINDS:
        raise ValueError(f"One of {', '.join(KINDS)}")
    if not text.strip() or not source.strip():
        raise ValueError("A record needs a text and its source")
    if kind not in LEVELS and not subject:
        raise ValueError("Say which film this is about: --film")
    subject = subject or EVERYWHERE
    path = Path(root) / KINDS[kind]
    records = read(root)
    number = max((n["number"] for n in records), default=0) + 1
    if len(subject.splitlines()) != 1 or any(
        re.search(r"(?m)^(?:##+ |出处：)", v) or DETAIL.search(v) for v in (text, source)
    ):
        raise ValueError("Keep headings, sources and structured fields separate")
    extra = []
    for key, value in fields.items():
        if value is not None:
            if key not in FIELDS or not value.strip() or len(value.splitlines()) != 1:
                raise ValueError("Each detail needs a single line")
            extra.append(f"**{FIELDS[key]}** {value.strip()}")
    if counter_to is not None:
        if not any(n["number"] == counter_to and n["kind"] not in LEVELS for n in records):
            raise ValueError("A counterexample must refer to an existing film note")
        extra.append(f"**反例** #{counter_to}")
    if extra:
        if kind in LEVELS:
            raise ValueError("Film details belong to an individual work")
        text = text.strip() + "\n\n" + "\n".join(extra)
    document = path.read_text(encoding="utf-8") if path.is_file() else START[path.name]
    record = entry(number, kind, subject, f"{datetime.now():%Y-%m-%d}", text, source)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(insert(document, kind if kind in LEVELS else subject, record), encoding="utf-8", newline="\n")
    return number
