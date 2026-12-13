"""Timed source (optional), draw records and separate production and screen lookups."""
import hashlib
import json
import math
from pathlib import Path

from .text_review import sha256, validate


def load_script(path):
    raw = Path(path).read_bytes()
    return validate(json.loads(raw.decode("utf-8-sig"))), hashlib.sha256(raw).hexdigest()


class RenderText:
    """One instance per render. Feed every frame in order, starting at zero."""

    def __init__(self, script=None, fps=30):
        if type(fps) not in (float, int) or not math.isfinite(fps) or fps <= 0:
            raise ValueError("Invalid frame rate")
        self.script, self.script_hash = load_script(script) if script is not None else ([], None)
        self.fps = fps
        self.index = -1
        self._spans = []
        self._active = {}

    def frame(self, index):
        if type(index) is not int or index != self.index + 1:
            raise ValueError("Expected the next frame")
        self.index = index
        self._active = {k: v for k, v in self._active.items() if v["end_frame"] == index}
        t = index / self.fps
        return [c.copy() for c in self.script if c["kind"] != "narration" and c["start"] <= t < c["end"]]

    def draw(self, paint, text, *, kind="label"):
        """Pass the final string to paint. Return False from paint to signal a skipped draw."""
        if self.index < 0 or kind not in ("subtitle", "label") or not isinstance(text, str):
            raise ValueError("Expected a frame and visual text")
        if not text.strip() or paint(text) is False:
            return
        key = (kind, text)
        if key not in self._active:
            span = dict(kind=kind, text=text, start_frame=self.index)
            self._spans.append(span)
            self._active[key] = span
        self._active[key]["end_frame"] = self.index + 1

    def save(self, path, *, video=None):
        if self.index < 0:
            raise ValueError("No frames submitted")
        frames = self.index + 1
        cues = [dict(s, start=s["start_frame"]/self.fps, end=s["end_frame"]/self.fps)
                for s in self._spans]
        data = dict(script_sha256=self.script_hash, video_sha256=sha256(video) if video else None,
                    fps=self.fps, frames=frames, cues=cues)
        with Path(path).open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def make_lookup(script, drawn=None, *, video=None):
    """Bind files at setup time. The agent supplies only a substring."""
    planned, expected = load_script(script)
    sources = {"script": planned}
    if drawn is not None:
        record = json.loads(Path(drawn).read_bytes())
        if record["script_sha256"] != expected:
            raise ValueError("Script changed after rendering")
        if video is not None and record["video_sha256"] != sha256(video):
            raise ValueError("Video does not match this record")
        sources["drawn"] = validate(record["cues"]) if record["cues"] else []
    elif video is not None:
        raise ValueError("Checking a video requires a draw record")

    def find_text(query: str) -> dict:
        """按关键词查当前作品的剧本和绘制记录。时间单位为秒。未命中不能证明缺失，旁白稿不代表已录音。"""
        needle = "".join(query.split())
        if not needle:
            raise ValueError("Enter a nonempty keyword")
        return {source: [c.copy() for c in cues if needle in "".join(c["text"].split())]
                for source, cues in sources.items()}

    return find_text


def make_screen_lookup(drawn, *, video):
    """Bind one render's visual text without opening any authoring files."""
    record = json.loads(Path(drawn).read_bytes())
    if record.get("video_sha256") != sha256(Path(video)):
        raise ValueError("Video does not match this record")
    cues = record["cues"]
    if not isinstance(cues, list):
        raise ValueError("Invalid draw record")
    visual = [c for c in (validate(cues) if cues else []) if c["kind"] in ("subtitle", "label")]

    def find_screen_text(query: str) -> dict:
        """按关键词查询本片画面文字绘制记录，返回起止秒数。未命中不能证明缺失，命中也可能被遮挡。"""
        needle = "".join(query.split())
        if not needle:
            raise ValueError("Enter a nonempty keyword")
        hits = [c for c in visual if needle in "".join(c["text"].split())]
        return {"matches": [c.copy() for c in hits[:20]], "total": len(hits)}

    return find_screen_text
