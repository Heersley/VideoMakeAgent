"""Director's local video and memory tools. Outputs are private unless reviewed.

Commands that change the library only leave a draft; the user decides with `confirm`.
"""

import argparse
import json
import sqlite3
from pathlib import Path

from creative_library import consent, page
from creative_library.access import TAGS, approve, revoke
from creative_library.catalog import (
    DEFAULT_ROOT,
    ingest,
    library,
    prepare,
    read_json,
    search,
    shot,
)
from creative_library.media import contact_sheet, excerpt, interval, timing
from creative_library.memory import KINDS, LEVELS, classify, recall, remember, withdraw


def parser():
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    sub = command.add_subparsers(dest="action", required=True)
    survey = sub.add_parser("survey", help="sample a source before describing shots")
    survey.add_argument("video", type=Path)
    survey.add_argument("--start", type=float, default=0)
    survey.add_argument("--end", type=float)
    add = sub.add_parser("import", help="index a source video and JSON manifest in place")
    add.add_argument("video", type=Path)
    add.add_argument("manifest", type=Path)
    add.add_argument(
        "--replace",
        action="store_true",
        help="replace the same file's index and clear its approvals",
    )
    find = sub.add_parser("search", help="find shots by words, use * to browse")
    find.add_argument("--work")
    view = sub.add_parser("view", help="watch a shot as a contact sheet or silent MP4")
    view.add_argument("shot", type=int)
    view.add_argument("--clip", action="store_true")
    sub.add_parser("tags", help="show neutral labels accepted for Critic references")
    allow = sub.add_parser("approve", help="allow a vetted public external shot for Critic use")
    allow.add_argument("shot", type=int)
    allow.add_argument("tags", nargs="+")
    allow.add_argument(
        "--evidence", required=True, help="basis for sharing frames with the selected service"
    )
    deny = sub.add_parser("revoke", help="exclude this shot from future snapshots")
    deny.add_argument("shot", type=int)
    for p in (survey, view):
        p.add_argument("--samples", type=int, default=12)
    add_note = sub.add_parser("remember", help="add a note with evidence")
    add_note.add_argument("kind", choices=KINDS)
    add_note.add_argument("body")
    add_note.add_argument(
        "--scope", required=True, help="work or context, * for general preferences"
    )
    add_note.add_argument("--source", required=True)
    add_note.add_argument(
        "--confirmed", action="store_true", help=argparse.SUPPRESS  # agreeing is the user's part, see consent.py
    )
    add_note.add_argument("--supersedes", type=int)
    add_note.add_argument("--level", choices=LEVELS, help="of a preference: must be kept, an aim, or may be ignored")
    sort = sub.add_parser("classify", help="change how far a preference binds, not its words")
    sort.add_argument("id", type=int)
    sort.add_argument("level", choices=LEVELS)
    sort.add_argument("--source", required=True)
    drop = sub.add_parser("withdraw", help="retire a note and keep its history")
    drop.add_argument("id", type=int)
    drop.add_argument("--source", required=True)
    sub.add_parser("drafts", help="list changes that wait for the user")
    settle = sub.add_parser("confirm", help="write drafts once the user has agreed; the agent's host asks them")
    settle.add_argument("draft", type=int, nargs="*", help="default: all that wait")
    settle.add_argument("--shown", help=argparse.SUPPRESS)  # added by the hook once the user has agreed
    scrap = sub.add_parser("discard", help="throw drafts away unwritten")
    scrap.add_argument("draft", type=int, nargs="+")
    sub.add_parser("page", help="show the whole library to its owner as a local HTML page")
    notes = sub.add_parser("recall", help="retrieve notes, optionally including earlier revisions")
    notes.add_argument("--kind", choices=KINDS)
    notes.add_argument("--scope")
    notes.add_argument("--history", action="store_true")
    find.add_argument("--limit", type=int, default=10)
    notes.add_argument("--limit", type=int, help="default 10; preferences are listed in full")
    for p in (find, notes):
        p.add_argument("query", nargs="?", default="*")
        p.add_argument("--offset", type=int, default=0)
    return command


def change(db, args):
    """Carries out one command that writes. Only reached with the user's consent, or on a copy in memory."""
    match args.action:
        case "approve":
            approve(db, args.shot, args.tags, args.evidence)
            return {"approved": args.shot}
        case "revoke":
            revoke(db, args.shot)
            return {"revoked": args.shot}
        case "import":
            return ingest(db, Path(args.video), read_json(args.manifest), replace=args.replace)
        case "remember":
            sure = args.kind == "preference"
            if args.confirmed and not sure:
                raise ValueError("Only a preference is confirmed by the user")
            note = args.kind, args.scope, args.body, args.source
            return {"id": remember(db, *note, confirmed=sure, supersedes=args.supersedes, level=args.level)}
        case "classify":
            return {"id": classify(db, args.id, args.level, args.source)}
        case "withdraw":
            return {"id": withdraw(db, args.id, args.source)}


def touched(db, args):
    """What the change is about, quoted for the user."""
    match args.action:
        case "import":
            manifest = read_json(args.manifest)
            return f"{manifest.get('title')}，{len(manifest.get('shots') or [1])} 段"
        case "approve" | "revoke":
            r = db.execute("SELECT * FROM shots JOIN videos USING(digest) WHERE id=?", (args.shot,)).fetchone()
            return f"{r['title']}，{r['first'] / r['fps']:.1f}–{r['stop'] / r['fps']:.1f} 秒，{r['description']}"
        case "remember" | "classify" | "withdraw":
            old = args.supersedes if args.action == "remember" else args.id
            row = db.execute("SELECT body FROM memories WHERE id=?", (old,)).fetchone()
            return row and row["body"]


def draft(args):
    """Tries the change on a copy in memory, so that a draft the user sees can also be carried out."""
    if args.action == "import":
        about = touched(None, args)
        timing(args.video)
    else:
        copy = sqlite3.connect(":memory:")
        copy.row_factory = sqlite3.Row
        if args.action != "remember" or (args.root / "catalog.sqlite").is_file():
            with library(args.root, readonly=True) as db:
                db.backup(copy)
        prepare(copy)
        change(copy, args)
        about = touched(copy, args)
        copy.close()
    words = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items() if k not in ("root", "action")}
    kept = consent.propose(args.root, args.action, words, about)
    return {
        "draft": kept["id"],
        "written": False,
        "shown_to_user": consent.describe(kept),
        "next": f"The user decides: python -m creative_library confirm {kept['id']}",
    }


def settle(args):
    done = []
    for kept in consent.accepted(args.root, consent.waiting(args.root, args.draft), args.shown):
        what = argparse.Namespace(root=args.root, action=kept["action"], **kept["args"])
        with library(args.root, create=what.action in ("import", "remember")) as db:
            done.append({"draft": kept["id"], "written": True, **change(db, what)})
        consent.drop(args.root, kept)
    return done


def run(args):
    if args.action in consent.WRITES:
        return draft(args)
    if args.action == "confirm":
        return settle(args)
    if args.action == "drafts":
        return [consent.describe(d) for d in consent.waiting(args.root)]
    if args.action == "discard":
        for kept in consent.waiting(args.root, args.draft):
            consent.drop(args.root, kept)
        return {"discarded": args.draft}
    if args.action == "tags":
        return sorted(TAGS)
    folder = args.root / "previews"
    if args.action == "survey":
        fps, count = timing(args.video)
        first, stop = interval(
            args.start, args.end if args.end is not None else count / fps, fps, count
        )
        sheet = contact_sheet(args.video, first, stop, args.samples)
        folder.mkdir(parents=True, exist_ok=True)
        output = folder / f"survey-{args.video.stem}-{first}-{stop}.jpg"
        sheet.save(output, quality=94)
        return {"duration": count / fps, "frames": count, "fps": fps, "sheet": str(output)}
    with library(args.root, readonly=True) as db:
        match args.action:
            case "search":
                return search(db, args.query, work=args.work, limit=args.limit, offset=args.offset)
            case "view":
                row = shot(db, args.shot)
                folder.mkdir(parents=True, exist_ok=True)
                span = row["path"], row["first"], row["stop"]
                output = folder / f"shot-{row['id']}-{row['digest'][:12]}.jpg"
                contact_sheet(*span, args.samples).save(output, quality=94)
                result = {
                    "source": row["source"],
                    "title": row["title"],
                    "shot": args.shot,
                    "start": row["first"] / row["fps"],
                    "end": row["stop"] / row["fps"],
                    "sheet": str(output),
                }
                if args.clip:
                    clip = output.with_suffix(".mp4")
                    if not clip.exists():
                        excerpt(*span, clip)
                    result["silent_clip"] = str(clip)
                return result
            case "page":
                return {"page": str(page.write(args.root, db))}
            case "recall":
                return recall(
                    db,
                    args.query,
                    kind=args.kind,
                    scope=args.scope,
                    history=args.history,
                    limit=args.limit,
                    offset=args.offset,
                )


def main():
    cli = parser()
    try:
        print(json.dumps(run(cli.parse_args()), ensure_ascii=False, indent=2))
    except (OSError, ValueError, sqlite3.Error) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
