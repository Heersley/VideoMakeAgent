"""The shelf of other people's films. It is the same for every review: the Critic may look or not, and nobody picks for it.

Our own films, the user's words and the Director's notes are kept in the same library and never come here.
Nor do the names that the Director gives to the devices in these films: neither shown, nor in what is found and in which order.
"""

from pathlib import Path

from creative_library import films as library
from critic.harness import _register_media
from critic.screening import Film, media_tools, overview

LISTED = 60  # films named at the start; a larger shelf is only searched


def _none(_):
    return {"error": "参考片没有画面文字记录。"}


def _on_the_shelf(root):
    """The films by other people whose file is there. `root` is the library, or None. A missing file must not stop a review."""
    if root is None or not (Path(root) / library.NAME).is_file():
        return []
    there = []
    with library.library(root) as db:
        for row in library.films(db, external=True):
            try:
                there.append((row, library.file(db, row)))
            except FileNotFoundError:
                continue
    return there


def shelf(root):
    """What the Critic is told about each film: a number, a title, one sentence and the length."""
    return [f"R{f['id']} {f['title']}：{f['about']}，{library.clock(round(f['seconds']))}" for f, _ in _on_the_shelf(root)]


def opening(lines):
    if not lines:
        return []
    listed = "\n".join(lines) if len(lines) <= LISTED else "数量较多，用 search_reference 查。"
    return [f"另有 {len(lines)} 部外部参考片，每场评审都一样，不是为这部作品挑的。看不看由你决定，次数另计。\n{listed}"]


def screening_tools(film, root=None, *, playback=None, image_limit=60):
    """The viewing tools for the film under review, and for the shelf when there is one."""
    films = {"A": film, **{f"R{row['id']}": Film(video, _none) for row, video in _on_the_shelf(root)}}
    if len(films) == 1:
        return media_tools(films, playback=playback, image_limit=image_limit)

    def search_reference(query: str) -> dict:
        """在外部参考片里查镜头，多个词用空格分开。shots 里有这些字，中得多的排在前面。similar 里字不一样，意思可能相近，越靠前越近。返回编号和起止秒数，画面要用 open_reference 或 inspect_clip 自己看。"""
        with library.library(root) as db:
            found, shots, near = library.search(root, db, query.split(), external=True)
        found, shots, near = [f for f in found if f"R{f['id']}" in films], *([s for s in some if f"R{s['film']}" in films] for some in (shots, near))
        told = lambda s: {"film": f"R{s['film']}", "start": s["start"], "end": s["stop"], "what": s["what"]}
        return {
            "films": [f"R{f['id']} {f['title']}" for f in found[:10]],
            "shots": [told(s) for s in shots[:20]],
            "total": len(shots),
            "similar": [told(s) for s in near],
        }

    def open_reference(film: str) -> list:
        """打开一部外部参考片：全片概览图，以及各段有什么。要细看就用 inspect_clip，编号照旧。"""
        if film == "A" or film not in films:
            return [{"type": "text", "text": "没有这部参考片。"}]
        number = int(film[1:])
        with library.library(root) as db:
            row, shots = library.film(db, number, external=True), library.shots(db, number)
        told = "\n".join(f"{s['start']:g}–{s['stop']:g} 秒 {s['what']}" for s in shots)
        return [
            {"type": "text", "text": f"{film} {row['title']}：{row['about']}。全长 {row['seconds']:.1f} 秒。\n{told}"},
            *overview(films[film].video, film, 0, row["seconds"], 2),
        ]

    return [*media_tools(films, playback=playback, image_limit=image_limit), *_register_media(search_reference, open_reference)]


def looked_at(actions):
    """Which films of the shelf were really seen, and which were only read about."""
    seen, read = {}, set()
    for call in actions:
        film = str(call["args"].get("film", ""))
        if film.startswith("R"):
            seen.setdefault(film, []).append("全片概览" if call["name"] == "open_reference" else
                                             f"{call['args'].get('start', call['args'].get('second', 0)):g}–{call['args'].get('end', call['args'].get('second', 0)):g} 秒")
        elif call["name"] == "search_reference":
            read.add(call["args"]["query"])
    return {"seen": seen, "searched": sorted(read)}
