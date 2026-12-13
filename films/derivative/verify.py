"""Check the local masters against the sealed review copy and recorded digests."""

import hashlib
import json
import os
import subprocess
from pathlib import Path

from tools.render_text import make_screen_lookup

root = Path(".local/derivative")
project = Path("films/derivative")


def sha(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def hashes(folder):
    return {s: sha(folder / s) for s in ["derivative.mp4", "drawn.json", "lake.wav"]}


def frame_sets(d):
    frames = [set() for _ in range(d["frames"])]
    for cue in d["cues"]:
        assert 0 <= cue["start_frame"] < cue["end_frame"] <= d["frames"]
        for i in range(cue["start_frame"], cue["end_frame"]):
            frames[i].add((cue["kind"], cue["text"]))
    return frames


def main():
    assert hashes(root / "v1") == json.loads((project / "v1.json").read_bytes())["sha256"]
    original = frame_sets(json.loads((root / "v1/drawn.json").read_bytes()))
    data = {}
    for ver, seconds in [("v1", 88), ("v2", 83)]:
        folder = root / "masters" / ver
        video = folder / "derivative.mp4"
        meta = json.loads(
            subprocess.check_output(
                [
                    str(Path(os.getenv("FFMPEG_BIN", "")) / "ffprobe"),
                    "-v",
                    "error",
                    "-show_streams",
                    "-of",
                    "json",
                    video,
                ]
            )
        )
        v, a = meta["streams"]
        assert v["codec_name"] == "h264" and (v["width"], v["height"]) == (2560, 1440)
        assert v["avg_frame_rate"] == v["r_frame_rate"] == "60/1"
        assert v["nb_frames"] == str(seconds * 60)
        assert a["codec_name"] == "aac" and (a["channels"], a["sample_rate"]) == (2, "48000")
        assert float(v["duration"]) == float(a["duration"]) == seconds
        draw = folder / "drawn.json"
        trace = json.loads(draw.read_bytes())
        assert trace["fps"] == 60 and trace["frames"] == seconds * 60
        lookup = make_screen_lookup(draw, video=video)
        assert lookup("导数")["total"] and lookup("Δt → 0")["total"]
        current = frame_sets(trace)
        if ver == "v1":
            assert current[::2] == original
            assert sha(folder / "lake.wav") == sha(root / "v1/lake.wav")
        else:
            for t, left, right in [(37, 12.50, 7.50), (40, 10.50, 9.50), (43, 10.05, 9.95)]:
                assert {("label", f"{speed:.2f}") for speed in (left, right)} <= current[t * 60]
            assert ("label", "Δt → 0") in current[50 * 60]
            assert ("label", "10 米/秒") in current[47 * 60]
            assert ("label", "−10.00 米/秒") in current[70 * 60]
        data[ver] = {
            "width": 2560,
            "height": 1440,
            "fps": 60,
            "frames": len(current),
            "seconds": seconds,
            "text_intervals": len(trace["cues"]),
            "sha256": hashes(folder),
        }
        print(ver, data[ver], flush=True)

    assert data == json.loads((project / "masters.json").read_bytes())


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O so that assertions are enabled")
    main()
