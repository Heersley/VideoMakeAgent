"""The Director's library: films to learn from, the user's wishes, and what earlier work taught.

    python -m creative_library rules                     # explicit user constraints and their scope
    python -m creative_library search 水面 倒影          # films, shots, words on the screen, wishes and experience, by word and by meaning
    python -m creative_library open 3                    # one film: a picture of all of it, and what can be seen when
    python -m creative_library view 3 1:41-1:52 --clip   # any span of it, as a picture and as a moving clip with sound
    python -m creative_library view Film/a.mp4 0:10-0:15 # the same for any film of this project, also one that was just rendered
    python -m creative_library listen Film/a.mp4         # how loud it is when, and where it is silent
    python -m creative_library add FILE --title 片名 --about 一句话 --origin "作者，链接，授权"
    python -m creative_library describe 3 "1:41-1:52 高尔顿板，落珠〔随机累积成形〕"   # what is there, and the device it uses
    python -m creative_library note 底线 "……" --source "用户原话，日期"

Agents search, view and listen through tools/mcp_server.py, which returns the pictures themselves. People, scripts and Agents whose
host has no such tools do it here, and open the picture that is named.
`note` puts words into the user's mouth or into the record, so the agent's host asks the user before it runs.
Needs only Python and FFmpeg.
"""

import argparse
import sys
from contextlib import nullcontext
from pathlib import Path

from creative_library import films, look, notes, page
from tools.history import keep
from tools.locate import record


def search(root, db, args):
    print(look.search(root, db, args.words, film=args.film))


def show(root, db, args):
    print(look.view(root, db, args.film)[1])


def view(root, db, args):
    picture, text = look.view(root, db, args.film, args.span, args.frames)
    print(text)
    if args.clip:
        path, seconds, _ = look.chosen(db, args.film)
        films.clip(path, *look.part(args.span, seconds), picture.with_suffix(".mp4"))
        print(f"片段（有声音）：{picture.with_suffix('.mp4')}")


def listen(root, db, args):
    print("\n".join(look.hear(db, args.film, args.span, args.piece)[0]))


def add(root, db, args):
    number = films.add(db, args.file, args.title, args.about, args.origin)
    film = films.film(db, number)
    print(f"编号 {number}　{film['title']}　{films.clock(film['seconds'])}\n画面：{look.picture(root, db, film, films.file(db, film))}")
    print(f"接着看片，用 describe {number} \"起-止 这一段有什么〔做法〕\" 写镜头，可以一次写很多条。做法是它用的招，和以前同一招就用同一个名字，已有的在 {page.LIST}。")
    return f"加入 {film['title']}"


def describe(root, db, args):
    known = films.devices(db)
    films.describe(db, args.film, args.lines or sys.stdin.read().splitlines())
    title = films.film(db, args.film)["title"]
    print(f"{title}：{len(films.shots(db, args.film))} 个镜头")
    if new := "、".join(name for name in films.devices(db) if name not in known):
        print(f"第一次出现的做法：{new}。如果只是换了叫法，改用 {page.LIST} 里原来的名字。")
    return f"写镜头 {title}"


def note(root, db, args):
    number = notes.write(root, args.kind, args.text, args.source, args.film, counter_to=args.counter_to,
                         **{field: getattr(args, field) for field in notes.FIELDS})
    print(f"第 {number} 条已写入 {notes.KINDS[args.kind]}")
    return f"第 {number} 条 {args.kind}：{' '.join(args.text.split())[:60]}"


def parser():
    command = argparse.ArgumentParser(prog="creative_library", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    command.add_argument("--root", type=Path, default=films.ROOT, help=argparse.SUPPRESS)
    sub = command.add_subparsers(dest="action", required=True)
    sub.add_parser("rules", help="show only the user's explicit constraints and their scope")
    find = sub.add_parser("search")
    find.add_argument("words", nargs="+")
    find.add_argument("--film", type=int, help="only this film, in relevance order")
    one = sub.add_parser("open")
    one.add_argument("film", type=int)
    part, sound = sub.add_parser("view"), sub.add_parser("listen")
    for one in (part, sound):
        one.add_argument("film", help="its number in the library, or the path of a file of this project")
        one.add_argument("span", nargs="?", help="1:41-1:52, or seconds: 101-112. Without it, all of it")
    part.add_argument("--clip", action="store_true")
    part.add_argument("--frames", type=int, choices=range(1, 49), metavar="1-48")
    sound.add_argument("--piece", type=float, default=30, help="seconds for one line")
    new = sub.add_parser("add")
    new.add_argument("file", type=Path)
    for name, text in (("--title", None), ("--about", "one sentence: what it is, not how good it is"), ("--origin", "author, link and licence, or how it was made")):
        new.add_argument(name, required=True, help=text)
    more = sub.add_parser("describe")
    more.add_argument("film", type=int)
    more.add_argument("lines", nargs="*", help="'1:41-1:52 what is there〔device〕'; without any, they are read from standard input")
    write = sub.add_parser("note")
    write.add_argument("kind", choices=notes.KINDS)
    write.add_argument("text")
    write.add_argument("--source", required=True)
    write.add_argument("--film", help="film for a 反馈, 评语, 经验 or 推测; for a wish, where it holds if not everywhere")
    for field, label in notes.FIELDS.items():
        write.add_argument("--" + field, help=label)
    write.add_argument("--counter-to", type=int, help="反例对应的旧记录编号")
    return command


ACTIONS = {"search": search, "open": show, "view": view, "listen": listen, "add": add, "describe": describe, "note": note}


def main(argv=None):
    args = parser().parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if args.action == "rules":
        wishes = notes.read(args.root, wishes_only=True)
        for n in wishes:
            if n["kind"] == "底线":
                print(f"#{n['number']} · {n['subject']}\n{n['summary']}")
        if others := sum(n["kind"] != "底线" for n in wishes):
            print(f"创作库另有用户明确表达的方向与建议 {others} 条，可按需查阅：{record(args.root / notes.WISHES)}")
        return
    texts = [args.root / notes.WISHES, args.root / notes.STORY]
    if args.action == "note":
        keep("手工修改", *texts, home=args.root.parent)  # what was edited by hand is a version of its own
    by_path = args.action in ("view", "listen") and not args.film.isdigit()  # that needs no library
    try:
        with nullcontext() if by_path else films.library(args.root, new=args.action in ("add", "note")) as db:
            changed = ACTIONS[args.action](args.root, db, args)
            if changed:
                page.refresh(args.root, db)
    except (ValueError, FileNotFoundError, RuntimeError) as error:
        raise SystemExit(str(error)) from None
    if changed:
        keep(changed, *texts, args.root / page.LIST, args.root / films.NAME, home=args.root.parent)


if __name__ == "__main__":
    main()
