"""Local CFR video access. Store half-open frame ranges, not rounded timestamps."""

import math
from contextlib import contextmanager
from pathlib import Path

import cv2
from PIL import Image, ImageDraw, ImageFont


@contextmanager
def reader(path):
    path = Path(path)
    if not path.is_file() or path.suffix.lower() not in {
        ".mp4",
        ".mov",
        ".mkv",
        ".webm",
        ".avi",
        ".m4v",
    }:
        raise ValueError("Expected a local video file")
    cap = cv2.VideoCapture(str(path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened() or not math.isfinite(fps) or fps <= 0 or count <= 0:
            raise ValueError("Video timing unavailable")
        yield cap, fps, count
    finally:
        cap.release()


def timing(path):
    with reader(path) as (_, fps, count):
        return fps, count


def interval(start, end, fps, count):
    if not all(type(s) in (int, float) and math.isfinite(s) for s in (start, end)):
        raise ValueError("Expected finite seconds")
    if not 0 <= start < end <= count / fps:
        raise ValueError("Interval outside video")
    first, stop = (math.ceil(t * fps - 1e-9) for t in (start, end))
    if not 0 <= first < stop <= count:
        raise ValueError("Interval contains no frame")
    return first, stop


def _read(cap, index):
    ok, frame = cap.read()
    if not ok or abs(cap.get(cv2.CAP_PROP_POS_FRAMES) - index - 1) > 0.5:
        raise ValueError("Cannot verify frame position")
    return frame


def contact_sheet(path, first, stop, samples=12):
    """Sample the middle of each bin. Letterbox instead of stretching the frame."""
    if type(samples) is not int or not 1 <= samples <= 36:
        raise ValueError("Choose 1 to 36 frames")
    with reader(path) as (cap, fps, count):
        if not 0 <= first < stop <= count:
            raise ValueError("Invalid shot")
        n = min(samples, stop - first)
        wide = cap.get(cv2.CAP_PROP_FRAME_WIDTH) >= cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
        w, h, cols = (448, 252, 3) if wide else (230, 410, 5)
        page = Image.new("RGB", (min(n, cols) * w, math.ceil(n / cols) * (h + 24)), "#12141a")
        draw = ImageDraw.Draw(page)
        font = ImageFont.load_default(size=16)
        for i in range(n):
            index = first + int((i + 0.5) * (stop - first) / n)
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            image = Image.fromarray(cv2.cvtColor(_read(cap, index), cv2.COLOR_BGR2RGB))
            image.thumbnail((w, h))
            x, y = i % cols * w, i // cols * (h + 24)
            page.paste(image, (x + (w - image.width) // 2, y + (h - image.height) // 2))
            draw.text((x + 5, y + h + 3), f"{index / fps:.3f}s", fill="white", font=font)
        return page


def excerpt(path, first, stop, output):
    """Re-encode only permitted frames, without sound, file tags or adjacent GOPs."""
    output = Path(output)
    with reader(path) as (cap, fps, count):
        if not 0 <= first < stop <= count or output.suffix != ".mp4":
            raise ValueError("Invalid MP4 excerpt")
        cap.set(cv2.CAP_PROP_POS_FRAMES, first)
        frame = _read(cap, first)
        h, w = frame.shape[:2]
        scale = min(1.0, 1280 / max(h, w))
        size = tuple(max(2, int(edge * scale) // 2 * 2) for edge in (w, h))
        output.touch(exist_ok=False)
        try:
            writer = cv2.VideoWriter(str(output), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
            try:
                if not writer.isOpened():
                    raise ValueError("Cannot create excerpt")
                for i in range(first, stop):
                    if i != first:
                        frame = _read(cap, i)
                    writer.write(cv2.resize(frame, size, interpolation=cv2.INTER_AREA))
            finally:
                writer.release()
            new_fps, length = timing(output)
            if length != stop - first or abs(fps - new_fps) > 0.001:
                raise ValueError("Excerpt timing mismatch")
        except BaseException:
            output.unlink(missing_ok=True)
            raise
