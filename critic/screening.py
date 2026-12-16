"""Media tools for an open review. File paths and indexes stay on the host."""
import base64
import io
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2

from critic.harness import _register_media, frame_blocks
from experiments.critic_001.visual import samples, sheets
from tools.text_review import sha256


@dataclass(frozen=True)
class Film:
    video: Path
    lookup: Callable[[str], dict]
    expected: str | None = None

    def checked_video(self):
        if self.expected is not None and sha256(self.video) != self.expected:
            raise RuntimeError("Reference media changed")
        return self.video


def _timing(video):
    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not math.isfinite(fps) or fps <= 0 or count <= 0:
            raise ValueError("Video timing unavailable")
        return count, fps
    finally:
        cap.release()


def duration(video):
    count, fps = _timing(video)
    return count / fps


def _overview(video, film, start, end, pages, count, fps):
    first = math.ceil(start * fps)
    stop = min(count, math.ceil(end * fps))
    if stop <= first:
        raise ValueError("Empty interval")
    indices = [first + index for index in samples(stop - first, pages)]
    images, _ = sheets(video, film, indices=indices)
    blocks = []
    for page, image in enumerate(images):
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=94, subsampling=0)
        url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        times = [n / fps for n in indices[12 * page:12 * (page + 1)]]
        blocks.append({"type": "image_url", "image_url": {"url": url, "sample_seconds": times}})
    return blocks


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


def media_tools(films: dict[str, Film], *, playback=None, image_limit=60):
    def inspect_frame(film: str, second: float) -> list:
        """按作品编号和秒数查看一帧。"""
        try:
            return frame_blocks(films[film].checked_video(), second)
        except (ValueError, KeyError):
            return [{"type": "text", "text": "作品编号或秒数不可用。"}]

    def inspect_clip(film: str, start: float, end: float, pages: int = 0) -> list:
        """按编号和起止秒数查看区间，不含终点。默认均匀抽六帧。pages 设为 1 至 6 可改看带时间的概览拼图，每页抽十二帧。"""
        if type(pages) is not int or not 0 <= pages <= 6:
            return [{"type": "text", "text": "pages 可用 0（六帧）或 1 至 6（概览页数）。"}]
        if film not in films or not (math.isfinite(end) and 0 <= start < end):
            return [{"type": "text", "text": "作品编号或区间不可用。"}]
        video = films[film].checked_video()
        blocks = []
        try:
            count, fps = _timing(video)
            if end > count / fps:
                return [{"type": "text", "text": "无法读取该区间。"}]
            if pages:
                return _overview(video, film, start, end, pages, count, fps)
            for i in range(6):
                second = start + (end-start) * i / 6
                blocks.extend(frame_blocks(video, second, max_edge=768))
        except (ValueError, cv2.error):
            return [{"type": "text", "text": "无法读取该区间。"}]
        return blocks

    def find_screen_text(film: str, query: str) -> dict:
        """按作品编号和字面关键词查画面文字索引，最多返回前二十项及时间。"""
        if film not in films or not query.strip():
            return {"error": "作品编号或关键词不可用。"}
        return films[film].lookup(query)

    if playback is not None:
        from critic.playback import clip_tool
        inspect_clip = clip_tool(films, inspect_clip, playback, image_limit)
    return _register_media(inspect_frame, inspect_clip, find_screen_text)
