"""Bind an optional host-prepared snapshot. No catalog or Director calls during review."""

from creative_library.access import load_snapshot
from creative_library.catalog import rank
from critic.harness import _register_media
from critic.screening import Film, media_tools


def screening_tools(film, trial, target, snapshot, *, playback=None, image_limit=60):
    references = load_snapshot(trial, target, snapshot)
    films = {"A": film}
    if not references:
        return media_tools(films, playback=playback, image_limit=image_limit)

    def unavailable(_):
        return {"error": "参考片段没有画面文字索引。"}

    rows = []
    for public, digest in references:
        name = public["film"]
        films[name] = Film(trial / "references" / f"{name}.mp4", unavailable, digest)
        rows.append(public)

    def search_reference(query: str, offset: int = 0) -> dict:
        """按中文关键词检索匿名外部参考片段，* 浏览全部。每页五项，offset 是跳过的项数。可用返回的 film 编号调用 inspect_frame 或 inspect_clip，片段从第 0 秒开始，duration 为秒数。"""
        if type(offset) is not int or offset < 0 or not 0 < len(query.strip()) <= 256:
            return {"error": "请给出关键词和非负的起始项。"}
        hits = rank(query, rows, {"tags": 1}, limit=6, offset=offset)
        return {"matches": hits[:5], "more": len(hits) > 5}

    return [
        *media_tools(films, playback=playback, image_limit=image_limit),
        *_register_media(search_reference),
    ]
