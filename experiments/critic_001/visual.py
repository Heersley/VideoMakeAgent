"""Shared contact sheets and JSON output for anonymous screenings."""
import json

import cv2
from PIL import Image, ImageDraw, ImageFont


def save(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def samples(count, pages):
    return [int((i + 0.5) * count / (12 * pages)) for i in range(12 * pages)]


def sheets(movie, label, pages=None, *, indices=None):
    cap = cv2.VideoCapture(str(movie))
    if not cap.isOpened():
        raise ValueError(movie)
    fps = cap.get(cv2.CAP_PROP_FPS)
    if indices is None:
        indices = samples(int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), pages)
    else:
        pages = (len(indices) + 11) // 12
    wide = cap.get(cv2.CAP_PROP_FRAME_WIDTH) > cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
    w, h, cols = (544, 306, 3) if wide else (306, 544, 4)
    font = ImageFont.load_default(size=21)
    images = []
    try:
        for i, index in enumerate(indices):
            if i % 12 == 0:
                page = Image.new("RGB", (cols*w, (12//cols)*(h+30)), "#181818")
                images.append(page)
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = cap.read()
            if not ok or abs(cap.get(cv2.CAP_PROP_POS_FRAMES) - index - 1) > 0.5:
                raise ValueError((movie, index))
            x, y = (i % cols)*w, (i % 12 // cols)*(h+30)
            frame = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
            page.paste(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)), (x, y))
            ImageDraw.Draw(page).text((x+6, y+h+2), f"{label}   {i//12+1}/{pages}   "
                                      f"{index/fps:.2f}s", font=font, fill="white")
    finally:
        cap.release()
    return images, [round(n/fps, 2) for n in indices]
