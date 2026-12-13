"""Host-only material preparation. All mutable data stays under .local/."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import secrets
import shutil
import subprocess

import cv2
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1] / ".local"
CANDIDATES = (
    ("natural_e/natural_e.mp4", "49a5b1ad512dfc6e8f6e6d902a4ba999aac08c46da4579c80ffedc75e33c802d"),
    ("natural_e_wide/growth_e.mp4", "eb0904ad9fe95bcbd925eb1c403cba3e42a46da71c1a7f9d5835d827c9192a81"),
)
REFS = ("7690337875291950345", "7690344836800913785", "7697671776544804138",
        "7697527130892111154", "7699826971504610594")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def schedule(seed):
    rng = random.Random(seed)
    order = rng.sample([0, 1], 2)
    runs = [(group, seq) for group in "AB" for seq in (order, order[::-1])]
    rng.shuffle(runs)
    return runs


def tool(name):
    return str(Path(os.environ.get("FFMPEG_BIN", "")) / name)


def probe(path):
    return json.loads(subprocess.check_output([
        tool("ffprobe"), "-v", "error", "-show_streams", "-show_chapters",
        "-show_format", "-of", "json", str(path)]))


def main_streams(info):
    return [next(s for s in info["streams"] if s["codec_type"] == kind
                 and not s["disposition"]["attached_pic"]) for kind in ("video", "audio")]


def verify(before, after):
    if after["chapters"] or [s["codec_type"] for s in after["streams"]] != ["video", "audio"]:
        raise ValueError("unexpected extra streams/chapters")
    for track in [after["format"], *after["streams"]]:
        tags = track.get("tags", {})
        if set(tags) - {"major_brand", "minor_version", "compatible_brands",
                        "language", "handler_name", "vendor_id"}:
            raise ValueError(tags)
        if tags.get("handler_name") not in (None, "VideoHandler", "SoundHandler"):
            raise ValueError(tags)
    for src, dst in zip(main_streams(before), main_streams(after)):
        for key in ("codec_name", "width", "height", "channels", "sample_rate", "nb_frames"):
            if src.get(key) != dst.get(key):
                raise ValueError((key, src.get(key), dst.get(key)))
        if abs(float(src["duration"]) - float(dst["duration"])) > 0.05:
            raise ValueError("duration changed")


def remux(src, dst, expected=None):
    original = digest(src)
    if expected and expected != original:
        raise ValueError(f"SHA-256 mismatch: {src}")
    before = probe(src)
    ff = [tool("ffmpeg"), "-nostdin", "-v", "error", "-xerror"]
    subprocess.run([*ff, "-i", str(src), "-map", "0:V:0", "-map", "0:a:0",
                    "-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
                    "-c", "copy", "-fflags", "+bitexact", str(dst)], check=True)
    after = probe(dst)
    verify(before, after)
    # Decode both tracks, including all candidate frames, outside the reviewer.
    subprocess.run([*ff, "-i", str(dst), "-map", "0:v", "-map", "0:a",
                    "-t", "999" if expected else "2", "-f", "null", "-"], check=True)
    return dict(source=str(src), source_sha256=original, sha256=digest(dst), media=after)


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


def prepare(root):
    seed = secrets.randbits(64)
    batch = DATA / secrets.token_hex(6)
    private = batch / "private"
    private.mkdir(parents=True)
    print(batch, flush=True)
    sources = [(root / "output/evergreen_vibe/2026-12-12" / p, sha) for p, sha in CANDIDATES]
    sources += [(root / "inbox/references/style_study_20261120/videos" / (r+".mp4"), None)
                for r in REFS]
    records, runs = [], {}
    for idx, (src, sha) in enumerate(sources):
        records.append(remux(src, private / f"{idx}.mp4", sha))
        print("verified", idx, flush=True)
    if len({r["source_sha256"] for r in records}) != len(records):
        raise ValueError("duplicate source")
    for group, order in schedule(seed):
        rid = secrets.token_hex(6)
        packet = batch / "packets" / rid
        packet.mkdir(parents=True)
        shutil.copyfile(HERE / "task.txt", packet / "task.txt")
        mapping = dict(zip(("C1", "C2"), order))
        if group == "B":
            mapping.update({f"R{i-1}": i for i in range(2, 7)})
        images, times, movies = [], {}, {}
        for label, idx in mapping.items():
            movie = packet / (secrets.token_hex(8)+".mp4")
            shutil.copyfile(private / f"{idx}.mp4", movie)
            if digest(movie) != records[idx]["sha256"]:
                raise ValueError(movie)
            movies[label] = movie.name
            frames, times[label] = sheets(movie, label, 3 if idx < 2 else 1)
            for page in frames:
                path = packet / (secrets.token_hex(8)+".jpg")
                page.save(path, quality=94, subsampling=0)
                images.append([path.name, digest(path)])
        runs[rid] = dict(group=group, mapping=mapping, movies=movies, images=images,
                         seconds=times, prompt_sha256=digest(packet / "task.txt"))
        print("packet", rid, flush=True)
    save(private / "manifest.json", dict(seed=seed, sources=records, runs=runs,
         user_feedback={"0": "要求重做", "1": "明确认可整体效果"}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path, help="Existing media library")
    prepare(parser.parse_args().root.resolve())
