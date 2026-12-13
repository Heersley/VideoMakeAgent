"""Render one immutable take or export individual design frames."""

import argparse
import os
from pathlib import Path
import subprocess
from tools.render_text import RenderText, make_screen_lookup
from .film import Film, FPS, DURATION
from .lake import W, H, sk


def render(folder, still):
    folder.mkdir(parents=True, exist_ok=bool(still))
    trace = RenderText(fps=FPS)
    film = Film(trace)
    if still:
        for n, t in enumerate(still):
            trace.frame(n)
            film.render(t)
            film.surface.makeImageSnapshot().resize(960, 540).save(
                str(folder / f"{t:g}.png"), sk.kPNG
            )
        return
    from .music import compose

    sound = folder / "lake.wav"
    compose(sound, DURATION)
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
        f"{W}x{H}",
        "-r",
        str(FPS),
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
        "60",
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
        for n in range(FPS * DURATION):
            trace.frame(n)
            film.render(n / FPS)
            proc.stdin.write(film.pixels)
            if n % (FPS * 5) == 0:
                print(n / FPS, flush=True)
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("encoding failed")
    trace.save(folder / "drawn.json", video=video)
    print(make_screen_lookup(folder / "drawn.json", video=video)("导数"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--still", type=float, nargs="+")
    args = parser.parse_args()
    render(args.out, args.still)
