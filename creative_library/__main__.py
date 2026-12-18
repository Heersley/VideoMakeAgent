"""Director's local video and memory tools. Outputs are private unless reviewed."""

import argparse
import json
import sqlite3
from pathlib import Path

from creative_library.access import TAGS, approve, revoke
from creative_library.catalog import (
    DEFAULT_ROOT,
    ingest,
    library,
    read_json,
    search,
    shot,
)
from creative_library.media import contact_sheet, excerpt, interval, timing
from creative_library.memory import KINDS, recall, remember, withdraw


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
        "--confirmed", action="store_true", help="user explicitly confirmed this preference"
    )
    add_note.add_argument("--supersedes", type=int)
    drop = sub.add_parser("withdraw", help="retire a note and keep its history")
    drop.add_argument("id", type=int)
    drop.add_argument("--source", required=True)
    notes = sub.add_parser("recall", help="retrieve notes, optionally including earlier revisions")
    notes.add_argument("--kind", choices=KINDS)
    notes.add_argument("--scope")
    notes.add_argument("--history", action="store_true")
    for p in (find, notes):
        p.add_argument("query", nargs="?", default="*")
        p.add_argument("--limit", type=int, help="default 10; preferences are listed in full")
        p.add_argument("--offset", type=int, default=0)
    return command


def run(args):
    if args.action == "tags":
        return sorted(TAGS)
    if args.action in ("search", "recall") and args.limit is None:
        # A preference is a requirement: none may drop off the end of the list unnoticed.
        args.limit = 100 if getattr(args, "kind", None) == "preference" else 10
    folder = args.root / "previews"
    if args.action == "survey":
        fps, count = timing(args.video)
        first, stop = interval(
            args.start, args.end if args.end is not None else count / fps, fps, count
        )
        page = contact_sheet(args.video, first, stop, args.samples)
        folder.mkdir(parents=True, exist_ok=True)
        output = folder / f"survey-{args.video.stem}-{first}-{stop}.jpg"
        page.save(output, quality=94)
        return {"duration": count / fps, "frames": count, "fps": fps, "sheet": str(output)}
    with library(
        args.root,
        create=args.action in ("import", "remember"),
        readonly=args.action in ("search", "view", "recall"),
    ) as db:
        match args.action:
            case "approve":
                approve(db, args.shot, args.tags, args.evidence)
                return {"approved": args.shot}
            case "revoke":
                revoke(db, args.shot)
                return {"revoked": args.shot}
            case "import":
                return ingest(db, args.video, read_json(args.manifest), replace=args.replace)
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
            case "remember":
                return {
                    "id": remember(
                        db,
                        args.kind,
                        args.scope,
                        args.body,
                        args.source,
                        confirmed=args.confirmed,
                        supersedes=args.supersedes,
                    )
                }
            case "withdraw":
                return {"id": withdraw(db, args.id, args.source)}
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
