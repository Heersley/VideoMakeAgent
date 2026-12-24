"""The Director's library: films to learn from, the user's wishes, and what earlier work taught.

    python -m creative_library search 水面 倒影          # films, shots, words on the screen, wishes and experience, by word and by meaning
    python -m creative_library open 3                    # one film: a picture of all of it, and what can be seen when
    python -m creative_library view 3 1:41-1:52 --clip   # any span of it, as a picture and as a moving clip with sound
    python -m creative_library add FILE --title 片名 --about 一句话 --origin "作者，链接，授权"
    python -m creative_library describe 3 "1:41-1:52 高尔顿板，落珠"
    python -m creative_library note 底线 "……" --source "用户原话，日期"

`note` puts words into the user's mouth or into the record, so the agent's host asks the user before it runs.
Needs only Python and FFmpeg.
"""

import argparse
import sys
from pathlib import Path

from creative_library import films, meaning, notes, page
from tools.history import keep
from tools.locate import PROJECT, record

SHOWN = 20  # of each sort; more words narrow it down


def shorten(text, words, width=120):
    """The part of a text around the first word that was looked for."""
    text = " ".join(text.split())
    at = min((i for w in words if (i := text.lower().find(w.lower())) >= 0), default=0)
    left = max(0, at - width // 3)
    return ("…" if left else "") + text[left : left + width] + ("…" if left + width < len(text) else "")


def listed(title, lines):
    if lines:
        more = f"\n  还有 {len(lines) - SHOWN} 条，多给几个词可以缩小范围" if len(lines) > SHOWN else ""
        print(f"{title}\n" + "\n".join(f"  {line}" for line in lines[:SHOWN]) + more)


def picture(root, db, film):
    """The film at a glance. Made once and kept beside the library."""
    path = Path(root) / page.PICTURES / f"{film['id']}.jpg"
    if not path.is_file():
        db.commit()  # this takes a while, and others may want to write
        films.sheet(films.file(db, film), 0, film["seconds"], path, count=24, across=6, width=320)
    return path


def search(root, db, args):
    found, shots, near = films.search(root, db, args.words)
    texts, akin = notes.search(root, args.words)
    when = lambda s: f"{s['film']}　{s['title']}　{films.clock(s['start'])}–{films.clock(s['stop'])}　{s['what']}"
    listed("影片", [page.line(f)[2:].replace("**", "") for f in found])
    listed("镜头", [when(s) for s in shots if not s["drawn"]])
    listed("画面上的字", [when(s) for s in shots if s["drawn"]])
    record = lambda n: f"{n['number']}　{n['kind']}　{n['subject']}　{shorten(n['text'], args.words)}"
    listed("偏好和经验（全文在 偏好.md、经验.md，按编号找）", [record(n) for n in texts])
    listed("意思相近的镜头（没有这些字，越靠前越近，合不合适要自己看）", [when(s) for s in near if not s["drawn"]])
    listed("画面上意思相近的字", [when(s) for s in near if s["drawn"]])
    listed("意思相近的偏好和经验", [record(n) for n in akin])
    if not (found or shots or texts or near or akin):
        print("没有找到。换个说法，或先看 总片.md 里有哪些片子。")
    if why := meaning.missing(root):
        print(f"只按字面找了，因为{why}。想按意思找，见 creative_library/README.md。")


def show(root, db, args):
    film = films.film(db, args.film)
    print(f"{page.line(film)[2:].replace('**', '')}\n出处：{film['origin']}\n原片：{record(films.file(db, film))}")
    print(f"画面：{picture(root, db, film)}\n先看这张图。下面只写哪一段有什么，好在哪里要自己看：view {film['id']} 起-止")
    listed("镜头", [f"{films.clock(s['start'])}–{films.clock(s['stop'])}　{s['what']}" for s in films.shots(db, args.film)])
    words = len(films.shots(db, args.film, drawn=True))
    print(f"画面上还有 {words} 句字，用 search 查。" if words else "", end="\n" if words else "")


def view(root, db, args):
    film = films.film(db, args.film)
    start, stop = films.span(args.span)
    if stop > film["seconds"] + 0.05:
        raise ValueError(f"The film ends at {films.clock(film['seconds'])}")
    path, name = films.file(db, film), f"{film['id']}_{start:g}-{stop:g}"
    out = PROJECT / ".local/tmp/library" / f"{name}.jpg"
    times = films.sheet(path, start, stop, out, count=args.frames)
    print(f"画面：{out}\n从左到右、从上到下：{'、'.join(map(films.clock, times))}")
    if args.clip:
        films.clip(path, start, stop, out.with_suffix(".mp4"))
        print(f"片段（有声音）：{out.with_suffix('.mp4')}")


def add(root, db, args):
    number = films.add(db, args.file, args.title, args.about, args.origin)
    film = films.film(db, number)
    print(f"编号 {number}　{film['title']}　{films.clock(film['seconds'])}\n画面：{picture(root, db, film)}")
    print(f"接着看片，用 describe {number} \"起-止 这一段有什么\" 写镜头，可以一次写很多条。")
    return f"加入 {film['title']}"


def describe(root, db, args):
    films.describe(db, args.film, args.lines or sys.stdin.read().splitlines())
    title = films.film(db, args.film)["title"]
    print(f"{title}：{len(films.shots(db, args.film))} 个镜头")
    return f"写镜头 {title}"


def note(root, db, args):
    number = notes.write(root, args.kind, args.text, args.source, args.film)
    print(f"第 {number} 条已写入 {notes.KINDS[args.kind]}")
    return f"第 {number} 条 {args.kind}：{' '.join(args.text.split())[:60]}"


def parser():
    command = argparse.ArgumentParser(prog="creative_library", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    command.add_argument("--root", type=Path, default=films.ROOT, help=argparse.SUPPRESS)
    sub = command.add_subparsers(dest="action", required=True)
    find = sub.add_parser("search")
    find.add_argument("words", nargs="+")
    one = sub.add_parser("open")
    one.add_argument("film", type=int)
    look = sub.add_parser("view")
    look.add_argument("film", type=int)
    look.add_argument("span", help="1:41-1:52, or seconds: 101-112")
    look.add_argument("--clip", action="store_true")
    look.add_argument("--frames", type=int, default=12, choices=range(1, 49), metavar="1-48")
    new = sub.add_parser("add")
    new.add_argument("file", type=Path)
    for name, text in (("--title", None), ("--about", "one sentence: what it is, not how good it is"), ("--origin", "author, link and licence, or how it was made")):
        new.add_argument(name, required=True, help=text)
    more = sub.add_parser("describe")
    more.add_argument("film", type=int)
    more.add_argument("lines", nargs="*", help="'1:41-1:52 what is there'; without any, they are read from standard input")
    write = sub.add_parser("note")
    write.add_argument("kind", choices=notes.KINDS)
    write.add_argument("text")
    write.add_argument("--source", required=True)
    write.add_argument("--film", help="which film a 反馈, 经验 or 推测 is about; for a wish, where it holds if not everywhere")
    return command


ACTIONS = {"search": search, "open": show, "view": view, "add": add, "describe": describe, "note": note}


def main(argv=None):
    args = parser().parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    texts = [args.root / notes.WISHES, args.root / notes.STORY]
    if args.action == "note":
        keep("手工修改", *texts, home=args.root.parent)  # what was edited by hand is a version of its own
    try:
        with films.library(args.root) as db:
            changed = ACTIONS[args.action](args.root, db, args)
            if changed:
                page.refresh(args.root, db)
    except (ValueError, FileNotFoundError, RuntimeError) as error:
        raise SystemExit(str(error)) from None
    if changed:
        keep(changed, *texts, args.root / page.LIST, args.root / films.NAME, home=args.root.parent)


if __name__ == "__main__":
    main()
