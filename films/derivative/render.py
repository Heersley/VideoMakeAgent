"""Render one immutable take or export individual design frames."""

import argparse
import os
import subprocess
from pathlib import Path

from tools.render_text import RenderText, make_screen_lookup

from .film import DURATION, FPS, Film
from .lake import H, W, sk


def render(folder, still, preview=False, version="v1"):
    folder.mkdir(parents=True, exist_ok=bool(still))
    width, height, fps = (W, H, FPS) if preview else (2560, 1440, 60)
    trace = RenderText(fps=fps)
    duration = DURATION
    cls = Film
    if version == "v2":
        from .revision import CUT, Revision

        cls = Revision
        duration -= CUT
    film = cls(trace, width)
    if still:
        for n, t in enumerate(still):
            trace.frame(n)
            film.render(t)
            film.surface.makeImageSnapshot().resize(
                960, 540, sk.SamplingOptions(sk.FilterMode.kLinear)
            ).save(str(folder / f"{t:g}.png"), sk.kPNG)
        return
    from .music import compose

    sound = folder / "lake.wav"
    compose(sound, duration, cut=DURATION - duration)
    video = folder / "derivative.mp4"
    exe = Path(os.getenv("FFMPEG_BIN", "")) / "ffmpeg"
    cmd = [
        str(exe),
        "-v",
        "error",
        "-n",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgra",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-i",
        str(sound),
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "16",
        "-g",
        str(fps * 2),
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-vf",
        "scale=out_color_matrix=bt709",
        "-c:a",
        "aac",
        "-b:a",
        "256k",
        "-movflags",
        "+faststart",
        str(video),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        for n in range(fps * duration):
            trace.frame(n)
            film.render(n / fps)
            proc.stdin.write(film.pixels)
            if n % (fps * 5) == 0:
                print(n / fps, flush=True)
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("encoding failed")
    trace.save(folder / "drawn.json", video=video)
    print(make_screen_lookup(folder / "drawn.json", video=video)("导数"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--still", type=float, nargs="+")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--version", choices=["v1", "v2"], default="v1")
    args = parser.parse_args()
    render(args.out, args.still, args.preview, args.version)
