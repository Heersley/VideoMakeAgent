"""Writes 总片.md, the list an agent reads first, and 创作库.html, the same collection to look at. Both only repeat what is stored."""

from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import quote

from creative_library import films, notes

LIST, PAGE, PICTURES = "总片.md", "创作库.html", "封面"
SHELVES = (("我们的片子", 1), ("外部参考", 0))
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
    return f"<div class='note'><span class='soft'>{n['number']}{escape(where)} · {n['date']}</span>\n{escape(n['text'])}</div>"


def refresh(root, db):
    """Called after every change, so neither can fall behind."""
    root, everything, records = Path(root), films.films(db), notes.read(root)
    shelves = [(name, [f for f in everything if f["ours"] == ours]) for name, ours in SHELVES]
    text = "# 总片\n\n自动生成，不要手改。打开一部看镜头和画面：`python -m creative_library open 编号`\n"
    text += "".join(f"\n## {name}\n\n" + ("\n".join(map(line, shelf)) or "还没有。") + "\n" for name, shelf in shelves)
    (root / LIST).write_text(text, encoding="utf-8", newline="\n")
    subjects = list(dict.fromkeys(n["subject"] for n in records if n["kind"] not in notes.LEVELS))
    body = "".join(f"<h2>{name}，{len(shelf)} 部</h2><div class='films'>{''.join(map(card, shelf))}</div>" for name, shelf in shelves if shelf)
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
