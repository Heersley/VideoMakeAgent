"""Media tools for an open review. File paths and indexes stay on the host."""
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from critic.harness import frame_blocks
from tools.text_review import sha256


@dataclass(frozen=True)
class Film:
    video: Path
    lookup: Callable[[str], dict]


def legacy_film(video, index):
    """Fallback for older videos without render-time text records."""
    data = json.loads(index.read_bytes())
    if sha256(video) != data["video_sha256"]:
        raise ValueError("OCR index belongs to another cut")

    def lookup(query):
        needle = "".join(query.split())
        hits = [{"second": row["second"], "text": line}
                for row in data["samples"] for line in row["lines"]
                if needle in "".join(line.split())]
        return {"source": "OCR 每秒一次，可能漏字或误读", "matches": hits[:20], "total": len(hits)}

    return Film(video, lookup)


def media_tools(films: dict[str, Film]):
    def inspect_frame(film: str, second: float) -> list:
        """按作品编号和秒数查看一帧。"""
        try:
            return frame_blocks(films[film].video, second)
        except (ValueError, KeyError):
            return [{"type": "text", "text": "作品编号或秒数不可用。"}]

    def inspect_clip(film: str, start: float, end: float) -> list:
        """按作品编号和起止秒数查看区间内均匀抽取的六帧，包含起点，不含终点。"""
        if film not in films or not (math.isfinite(end) and 0 <= start < end):
            return [{"type": "text", "text": "作品编号或区间不可用。"}]
        video = films[film].video
        blocks = []
        try:
            for i in range(6):
                second = start + (end-start) * i / 6
                blocks.extend(frame_blocks(video, second, max_edge=768, end=end))
        except ValueError:
            return [{"type": "text", "text": "无法读取该区间。"}]
        return blocks

    def find_screen_text(film: str, query: str) -> dict:
        """按作品编号和字面关键词查画面文字索引，最多返回前二十项及时间。"""
        if film not in films or not query.strip():
            return {"error": "作品编号或关键词不可用。"}
        return films[film].lookup(query)

    return [inspect_frame, inspect_clip, find_screen_text]
