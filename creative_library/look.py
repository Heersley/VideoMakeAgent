"""What the Director gets to see of the library: a picture to look at and a text to read.

The command line and tools/mcp_server.py both show this, so they cannot come to differ.
"""

import math
import re
from collections import Counter
from itertools import groupby, zip_longest
from pathlib import Path

from creative_library import films, meaning, notes, page
from tools.locate import PROGRAM, PROJECT, record

SHOWN = 20  # of each sort that a search finds; more words narrow it down
NEAR = 15  # shots that mean something similar
PER_FILM = 3  # lines that one film gets among them while other films have something too
WIDE = 1792  # of a picture; the fewer moments it shows, the larger each of them


def shorten(text, words, width=120):
    """The part of a text around the first word that was looked for."""
    text = " ".join(text.split())
    at = min((i for w in words if (i := text.lower().find(w.lower())) >= 0), default=0)
    left = max(0, at - width // 3)
    return ("…" if left else "") + text[left : left + width] + ("…" if left + width < len(text) else "")


def listed(title, lines, most=SHOWN):
    """A heading and its lines, or nothing when there are none."""
    more = [f"  还有 {len(lines) - most} 条，多给几个词可以缩小范围"] if len(lines) > most else []
    return [title, *(f"  {line}" for line in lines[:most]), *more] if lines else []


def interleave(rows):
    """Keep hit counts in order, but do not let one title monopolize a tied page."""
    for _, tied in groupby(rows, key=lambda row: row["hits"]):
        groups = {}
        for row in tied:
            groups.setdefault(row["film"], []).append(row)
        for batch in zip_longest(*groups.values()):
            yield from (row for row in batch if row is not None)


def varied(rows, key, seen):
    """The rows in their order, but only the first with the same key, and after PER_FILM of one film the others get their turn."""
    lines, first, rest = Counter(), [], []
    for row in rows:
        if key(row) not in seen:
            seen.add(key(row))
            lines[row["film"]] += 1
            (first if lines[row["film"]] <= PER_FILM else rest).append(row)
    return first + rest


def links(n):
    return "　反例 " + "、".join(f"#{i}" for i in n["contrasts"]) if n["contrasts"] else ""


def search(root, db, words, *, film=None):
    """Films, shots, words on the screen, wishes and experience: first those with the words, then those that mean something similar.

    Someone who looks through all films looks for ideas, and ten times the same idea would look like the only one. So every device
    gets one line, with how often it was used. Its name finds all of them, and so does a search within one film.
    """
    records = notes.read(root)
    if film is not None:
        title = films.film(db, film)["title"]
        records = [n for n in records if n["subject"] in title or title in n["subject"]]  # the notes may use a shorter name
    if words and all(re.fullmatch(r"#\d{1,9}", w) for w in words):
        asked = {int(w[1:]) for w in words}
        return "\n\n".join(f"#{n['number']}　{n['kind']}　{n['subject']}　{n['date']}{links(n)}\n{n['text']}"
                           for n in records if n["number"] in asked) or "此范围内没有这条记录。"
    found, shots, near = films.search(root, db, words, film_id=film)
    texts, akin = notes.search(root, words, records=records)
    scenes, similar = ([s for s in some if not s["drawn"]] for some in (shots, near))
    used, once = films.devices(db), ""
    if film is None:
        key = lambda s: s["device"] if s["device"] and s["device"] not in words else (s["film"], s["start"], s["what"])
        seen = set()
        scenes, similar = varied(interleave(scenes), key, seen), varied(similar, key, seen)[:NEAR]
        once = "每种做法只列一处，〔〕里是它的名字，后面是用过几次，搜名字看全部" if used else ""

    def when(s):
        times, among = used.get(s["device"], (1, 1))
        return (f"{s['film']}　{s['title']}　{films.clock(s['start'])}–{films.clock(s['stop'])}　{s['what']}"
                + (f"{times} 处，{among} 部片" if times > 1 else ""))

    note = lambda n: f"{n['number']}　{n['kind']}　{n['subject']}　{shorten(n['text'], words)}{links(n)}"
    shown = texts[:SHOWN] + akin
    paired = {i for n in shown for i in n["contrasts"]} - {n["number"] for n in shown}
    text = [
        *listed("影片", [page.line(f)[2:].replace("**", "") for f in found]),
        *listed(f"镜头（{once}）" if once else "镜头", [when(s) for s in scenes]),
        *listed("画面上的字", [when(s) for s in shots if s["drawn"]]),
        *listed("偏好和经验（搜 #编号 读全文与出处）", [note(n) for n in texts]),
        *listed(f"意思相近的镜头（{once and '同样每种做法一处，'}合不合适要自己看）", [when(s) for s in similar]),
        *listed("画面上意思相近的字", [when(s) for s in near if s["drawn"]]),
        *listed("意思相近的偏好和经验", [note(n) for n in akin]),
        *listed("相关反例", [note(n) for n in records if n["number"] in paired]),
    ] or ["没有找到。换个说法，或先看 总片.md 里有哪些片子。"]
    if why := meaning.missing(root):
        text.append(f"只按字面找了，因为{why}。想按意思找，见 {record(PROGRAM / 'creative_library/README.md')}。")
    return "\n".join(text)


def picture(root, db, film, original):
    """The film at a glance. Made once and kept beside the library."""
    path = Path(root) / page.PICTURES / f"{film['id']}.jpg"
    if not path.is_file():
        db.commit()  # this takes a while, and others may want to write
        films.sheet(original, 0, film["seconds"], path, count=24, across=6, width=320)
    return path


def chosen(db, film):
    """A film by its number in the library, or any film or sound of this project by its path: the file, its length, and its row if it has one."""
    if str(film).isdigit():
        row = films.film(db, int(film))
        return films.file(db, row), row["seconds"], row
    path = (PROJECT / film).resolve()
    if not path.is_relative_to(PROJECT):
        raise ValueError(f"Only files inside the project: {film}")
    if not path.is_file():
        raise ValueError(f"{film} is neither the number of a film in the library nor a file of the project")
    return path, films.length(path), None


def part(span, seconds):
    """The two ends of a span that lies inside the film. Without a span, all of it."""
    start, stop = films.span(span) if span else (0, seconds)
    if stop > seconds + 0.05:
        raise ValueError(f"The film ends at {films.clock(seconds)}")
    return start, stop


def view(root, db, film, span=None, count=None):
    """All of a film or any part of it. Returns one picture, and the text that goes with it."""
    path, seconds, row = chosen(db, film)
    if row and not span and not count:
        return whole(root, db, row, path)
    start, stop = part(span, seconds)
    count = count or (12 if span else 24)
    across = min(4, math.ceil(math.sqrt(count)))
    name = row["id"] if row else f"{path.parent.name}_{path.stem}"
    out = PROJECT / ".local/tmp/library" / f"{name}_{start:g}-{stop:g}.jpg"
    times = films.sheet(path, start, stop, out, count, across, WIDE // across)
    return out, f"画面：{out}\n从左到右、从上到下：{'、'.join(map(films.clock, times))}"


def hear(db, film, span=None, piece=30):
    """What can be measured in the sound of a film or of any part of it, a line for each stretch. With them the file and the two ends."""
    from tools import listen  # it needs NumPy, and nothing else here does

    path, seconds, _ = chosen(db, film)
    start, stop = part(span, seconds)
    return [listen.facts(*one) for one in listen.pieces(listen.sound(path, start, stop), start, piece)], path, start, stop


def whole(root, db, film, original):
    """A film of the library: the picture of all of it, and what can be seen when."""
    path, words = picture(root, db, film, original), len(films.shots(db, film["id"], drawn=True))
    shots = [f"{films.clock(s['start'])}–{films.clock(s['stop'])}　{s['what']}" + (f"〔{s['device']}〕" if s["device"] else "") for s in films.shots(db, film["id"])]
    return path, "\n".join([
        page.line(film)[2:].replace("**", ""),
        f"出处：{film['origin']}",
        f"原片：{record(original)}",
        f"画面：{path}",
        "先看这张图。下面只写哪一段有什么，好在哪里要自己看，给出起止时间就能看任意一段。",
        *listed("镜头", shots, len(shots)),
        *([f"画面上还有 {words} 句字，用 search 查。"] if words else []),
    ])
