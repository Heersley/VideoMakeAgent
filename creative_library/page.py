"""Writes the optional film index 总片.md and the browsable 创作库.html from the same library."""

from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import quote

from creative_library import films, notes
from tools.locate import command

LIST, PAGE, PICTURES = "总片.md", "创作库.html", "封面"
SHELVES = (("我们的片子", 1), ("外部参考", 0))
DEVICES = "镜头说明末尾〔〕里的名字，同一种做法用同一个。没写数的只在一部片里用过，搜名字能看到每一处。"
STYLE = """
:root { color-scheme: light dark; --ink: #1c1b19; --soft: #6d6962; --line: #dcd8cf; --page: #faf8f3; --card: #fff; }
@media (prefers-color-scheme: dark) { :root { --ink: #ece8df; --soft: #a39d92; --line: #3a3733; --page: #191816; --card: #22201d; } }
* { box-sizing: border-box; }
body { margin: 0 auto; max-width: 1120px; padding: 40px 20px 80px; background: var(--page); color: var(--ink); font: 17px/1.75 "Noto Sans CJK SC", "Microsoft YaHei", sans-serif; }
h1 { font-size: 34px; margin: 0; } h2 { font-size: 25px; margin: 56px 0 12px; } h3 { font-size: 19px; margin: 32px 0 8px; }
.soft { color: var(--soft); font-size: 15px; }
.films { display: grid; align-items: start; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 20px; }
.films article, .note { background: var(--card); border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
.films img { display: block; width: 100%; aspect-ratio: 8 / 3; object-fit: cover; object-position: top; } .films div { padding: 12px 16px 16px; } .films p { margin: 4px 0 0; }
.note { padding: 14px 18px; margin: 12px 0; white-space: pre-wrap; } .note b { font-weight: 600; }
a { color: inherit; } details { margin: 10px 0; } summary { cursor: pointer; font-size: 19px; }
"""


def line(film):
    return f"- {film['id']}　**{film['title']}**　{film['about']}　{films.clock(round(film['seconds']))}"


def card(film):
    picture = f"{PICTURES}/{film['id']}.jpg"
    original = quote(f"../../{film['path']}")
    return (f"<article><a href='{picture}'><img src='{picture}' alt='' loading='lazy'></a><div><b><a href='{original}'>{escape(film['title'])}</a></b> <span class='soft'>{film['id']} · {films.clock(round(film['seconds']))}</span>"
            f"<p>{escape(film['about'])}</p><p class='soft'>{escape(film['origin'])}</p></div></article>")


def note(n):
    where = f" · {n['subject']}" if n["kind"] in notes.LEVELS else f" · {n['kind']}"
    links = " ".join(f"<a href='#note-{i}'>反例 #{i}</a>" for i in n["contrasts"])
    body = escape(n["text"])
    for label in n["details"]:
        body = body.replace(f"**{label}**", f"<b>{label}</b>")
    if n["counter"] in n["contrasts"]:
        body = body.replace(f"\n**反例** #{n['counter']}\n", "\n", 1)
    return (f"<div class='note' id='note-{n['number']}'><span class='soft'>{n['number']}{escape(where)} · "
            f"{n['date']}</span> {links}\n{body}</div>")


def repertoire(db):
    """Every device by name, those first that the most films use, with their number."""
    used = sorted(films.devices(db).items(), key=lambda device: (-device[1][1], -device[1][0]))
    return len(used), "、".join(f"{name} {among} 部" if among > 1 else name for name, (_, among) in used)


def refresh(root, db):
    """Called after every change, so neither can fall behind."""
    root, everything, records = Path(root), films.films(db), notes.read(root)
    shelves = [(name, [f for f in everything if f["ours"] == ours]) for name, ours in SHELVES]
    text = f"# 总片\n\n自动生成，不要手改。看一部的镜头和画面用工具 `view_film`，或运行 `{command('library', 'creative_library')} open 编号`\n"
    text += "".join(f"\n## {name}\n\n" + ("\n".join(map(line, shelf)) or "还没有。") + "\n" for name, shelf in shelves)
    count, devices = repertoire(db)
    text += f"\n## 用过的做法\n\n{DEVICES}\n\n{devices}\n" if count else ""
    (root / LIST).write_text(text, encoding="utf-8", newline="\n")
    subjects = list(dict.fromkeys(n["subject"] for n in records if n["kind"] not in notes.LEVELS))
    body = "".join(f"<h2>{name}，{len(shelf)} 部</h2><div class='films'>{''.join(map(card, shelf))}</div>" for name, shelf in shelves if shelf)
    body += f"<h2>用过的做法，{count} 种</h2><p class='soft'>{DEVICES}</p><p>{escape(devices)}</p>" if count else ""
    for level, meaning in notes.LEVELS.items():
        those = [n for n in records if n["kind"] == level]
        body += f"<h2>{level}</h2><p class='soft'>{meaning}</p>{''.join(map(note, those))}" if those else ""
    body += "<h2>做片子时发生的事</h2>" if subjects else ""
    for subject in subjects:
        those = [n for n in records if n["subject"] == subject and n["kind"] not in notes.LEVELS]
        body += f"<details><summary>{escape(subject)}，{len(those)} 条</summary>{''.join(map(note, those))}</details>"
    (root / PAGE).write_text(
        f"<!doctype html><html lang='zh-CN'><meta charset='utf-8'><meta name='viewport' content='width=device-width'><title>创作库</title><style>{STYLE}</style>"
        f"<h1>创作库</h1><p class='soft'>{datetime.now():%Y-%m-%d %H:%M} 生成，只在这台电脑上。偏好和经验可以直接改同一文件夹里的 偏好.md 和 经验.md。</p>{body}</html>\n",
        encoding="utf-8", newline="\n")
