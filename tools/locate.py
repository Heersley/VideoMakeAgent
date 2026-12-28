"""Where the works are, and where a film is now.

The program can lie anywhere. The films, the library and the reviews lie in a folder of works, and every part asks here which one that is.

A record keeps a film's path and the SHA-256 of the original, taken once. A film that was moved, or sorted into another folder, is found
by that hash. Nothing has to be copied or rewritten.
"""

import json
import os
import subprocess
from functools import cache
from pathlib import Path, PureWindowsPath

from tools.text_review import sha256

PROGRAM = Path(__file__).resolve().parents[1]
MARK = ".videomakeagent.json"  # lies in a folder of works: its settings, and what `videomakeagent init` put there


def works():
    """The nearest folder with the mark, from here upwards. Where the program is developed, that folder holds works itself.
    None: nobody has prepared a folder here."""
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        if (folder / MARK).is_file():
            return folder
    return PROGRAM if (PROGRAM / "AGENTS.md").is_file() else None


PROJECT = works() or Path.cwd().resolve()
SETTINGS = json.loads((PROJECT / MARK).read_text(encoding="utf-8")) if (PROJECT / MARK).is_file() else {}
HOMES = ("Film", ".local/creative/media")  # the folders in which films live
VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}


@cache
def _windows_ffmpeg():
    """A different application's old FFmpeg can come before the full installation on PATH."""
    for entry in os.get_exec_path():
        folder = Path(entry.strip('"'))
        if not folder.is_absolute() or not all((folder / f"{name}.exe").is_file() for name in ("ffmpeg", "ffprobe")):
            continue
        try:
            filters = subprocess.run([folder / "ffmpeg.exe", "-hide_banner", "-filters"], capture_output=True,
                                     stdin=subprocess.DEVNULL, timeout=5, check=True).stdout.split()
        except (OSError, subprocess.SubprocessError):
            continue
        if b"tile" in filters and b"drawtext" in filters:
            return folder
    return None


def media_tool(name):
    if folder := os.getenv("FFMPEG_BIN"):
        return str(Path(folder) / name)
    if os.name == "nt" and (folder := _windows_ffmpeg()):
        return str(folder / f"{name}.exe")
    return name


def command(part, module):
    """How a part of the program is called from this folder."""
    return f"python -m {module}" if PROJECT == PROGRAM else f"videomakeagent {part}"


def record(path):
    """The path to write down: relative to the project for anything inside it."""
    path = Path(path).resolve()
    return path.relative_to(PROJECT).as_posix() if path.is_relative_to(PROJECT) else str(path)


def _written(film):
    """The hash the render wrote down beside a film. A smaller copy made later is another file."""
    if film.stem.endswith("_1080p"):
        return None
    try:
        return json.loads(film.with_name("drawn.json").read_bytes())["video_sha256"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def digest(film):
    film = Path(film)
    return _written(film) or sha256(film)


def find(path, known=None):
    """The film where it was recorded, or wherever the file with the hash `known` is now."""
    here = PROJECT / path
    if here.is_file():
        return here
    name = PureWindowsPath(path).name  # the last part of either kind of path
    for home in HOMES if known else ():
        for film in sorted((PROJECT / home).rglob("*")):
            if film.suffix.lower() not in VIDEO:
                continue
            written = _written(film)
            if written == known or (written is None and film.name == name and sha256(film) == known):
                return film
    raise FileNotFoundError(f"{path} is gone, and no film in {' or '.join(HOMES)} is the same one")
