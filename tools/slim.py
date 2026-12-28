"""Slim a finished work: its final film stays as it is, the big films of its other versions become 1080p copies.

    python -m tools.slim title v4            # says what would happen, changes nothing
    python -m tools.slim title v4 --apply

A copy keeps every frame, the frame rate and the sound track of its original, at about a fifth of the size.
An original is deleted only after it matched its registered SHA-256 and its whole copy was compared with it.
That cannot be undone, so run this when the work is finished. Copies are for looking back: a review, or a
discussion with the Critic, still needs the original.
"""

import argparse
import json
import re
import shutil
import subprocess
import tempfile
from datetime import date
from pathlib import Path

from tools.locate import PROJECT, media_tool
from tools.text_review import sha256

WORTH = 100 * 2**20  # a smaller film stays, there is little to gain
ALIKE = 0.90         # SSIM a true copy clears easily, even of grain and water


def _run(tool, *args):
    exe = media_tool(tool)
    done = subprocess.run([exe, *map(str, args)], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8")
    if done.returncode:
        raise RuntimeError(f"{tool} failed: {done.stderr.strip()[-400:]}")
    return done.stdout + done.stderr


def _facts(film):
    """What a copy must share with its original: frames, rate and the exact sound track. Then its size."""
    data = json.loads(_run("ffprobe", "-v", "error", "-count_packets", "-show_entries",
                           "stream=codec_type,nb_read_packets,r_frame_rate,width,height", "-of", "json", film))["streams"]
    (video,) = [s for s in data if s["codec_type"] == "video"]
    sound = any(s["codec_type"] == "audio" for s in data)
    track = _run("ffmpeg", "-v", "error", "-i", film, "-map", "0:a", "-c", "copy", "-f", "md5", "-") if sound else None
    return (video["nb_read_packets"], video["r_frame_rate"], track), (video["width"], video["height"])


def encode(original, copy):
    _run("ffmpeg", "-v", "error", "-xerror", "-i", original, "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "-1",
         "-vf", "scale=w='min(1920,iw)':h='min(1920,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos",
         "-c:v", "libx265", "-preset", "fast", "-crf", "25", "-pix_fmt", "yuv420p", "-tag:v", "hvc1",
         "-x265-params", "log-level=error", "-c:a", "copy", "-movflags", "+faststart", copy)


def compare(original, copy):
    """Both are decoded from start to end. Returns their SSIM."""
    content, (width, height) = _facts(copy)
    if _facts(original)[0] != content:
        raise ValueError(f"The copy has other frames or sound than {original}")
    text = _run("ffmpeg", "-hide_banner", "-xerror", "-i", copy, "-i", original, "-lavfi",
                f"[1:v]scale={width}:{height}:flags=lanczos[r];[0:v][r]ssim", "-f", "null", "-")
    score = float(re.findall(r"SSIM .*All:([\d.]+)", text)[-1])
    if score < ALIKE:
        raise ValueError(f"The copy does not look like {original}: SSIM {score}")
    return score


def _versions(manifest):
    return {k: v for k, v in manifest.items() if isinstance(v, dict) and "folder" in v}


def candidates(manifest, final, *, project=PROJECT, worth=WORTH):
    """The big films of every version but the final one."""
    versions = _versions(manifest)
    if final not in versions:
        raise ValueError(f"Unknown version {final!r}. Known: {', '.join(versions)}")
    for key, version in versions.items():
        folder = project / version["folder"]
        for name, digest in version["sha256"].items():
            film = folder / name
            if key != final and name.lower().endswith(".mp4") and film.exists() and film.stat().st_size >= worth:
                yield key, version, film, digest


def _save(path, manifest):
    part = path.with_suffix(".part")
    part.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    part.replace(path)


def _clear(version, project):
    """Delete what the record says has been replaced, once the copies are proved to be in place."""
    folder, note = project / version["folder"], version["slimmed"]
    for name, digest in note["copies"].items():
        if sha256(folder / name) != digest:
            raise ValueError(f"Copy changed: {folder / name}")
    freed = 0
    for name in note["removed"]:
        path = folder / name
        if path.exists():
            if name in version["sha256"] and sha256(path) != version["sha256"][name]:
                raise ValueError(f"Original changed: {path}")
            freed += path.stat().st_size
            path.unlink()
    return freed


def slim(work, final, *, project=PROJECT, worth=WORTH, say=print):
    path = project / "films" / work / "versions.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    freed = sum(_clear(v, project) for v in _versions(manifest).values() if "slimmed" in v)  # an interrupted run
    for key, version, film, digest in list(candidates(manifest, final, project=project, worth=worth)):
        target = film.with_name(film.stem + "_1080p.mp4")
        if target.exists():
            raise FileExistsError(target)
        with tempfile.TemporaryDirectory() as tmp:
            original, copy = Path(tmp) / "original.mp4", Path(tmp) / "copy.mp4"
            shutil.copyfile(film, original)
            if sha256(original) != digest:
                raise ValueError(f"Original changed: {film}")
            encode(original, copy)
            score, seal = compare(original, copy), sha256(copy)
            before, after = original.stat().st_size, copy.stat().st_size
            shutil.copyfile(copy, target)
        note = version.setdefault("slimmed", {"date": str(date.today()), "copies": {}, "removed": []})
        note["copies"][target.name] = seal
        note["removed"].append(film.name)
        if _facts(target)[0][2]:  # the sound track lives on in the copy
            note["removed"] += [p.name for p in sorted(film.parent.glob("*.wav")) if p.name not in note["removed"]]
        _save(path, manifest)
        freed += _clear(version, project) - after
        say(f"{key}: {film.name} {before / 2**20:.0f} MiB -> {target.name} {after / 2**20:.0f} MiB, SSIM {score:.3f}", flush=True)
    say(f"{work}: {freed / 2**20:.0f} MiB freed")
    return freed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("work", help="folder name under films/")
    ap.add_argument("final", help="the version in versions.json that stays as it is")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    if args.apply:
        slim(args.work, args.final)
        return
    manifest = json.loads((PROJECT / "films" / args.work / "versions.json").read_text(encoding="utf-8"))
    for key, _, film, _ in candidates(manifest, args.final):
        print(f"{key}: {film.name} {film.stat().st_size / 2**20:.0f} MiB would become a 1080p copy")


if __name__ == "__main__":
    main()
