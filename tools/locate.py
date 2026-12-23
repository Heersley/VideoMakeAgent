"""Find recorded files on this machine. The content hash, not the path spelling, decides.

New records store files inside the project as project-relative POSIX text. Older records
may hold absolute Windows or POSIX paths. They are read as written and never rewritten.

Files outside the project stay indexed where they are. When this machine sees such a
folder under another name, list it in `.local/paths.json`, for example:

    {"D:\\Media": ["/mnt/d/Media", "/srv/shared/Media"]}

Each machine uses only the local folders written in its own path style. A folder of
copies with the same layout works the same way, because the hash still has to match.

Films are sorted into folders under `Film/`, and may be sorted again. One that has left its
recorded place is found there by its name and content.
"""

import json
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

from tools.text_review import sha256

PROJECT = Path(__file__).resolve().parents[1]
MAPPING = PROJECT / ".local" / "paths.json"
NATIVE = PureWindowsPath if os.name == "nt" else PurePosixPath


class PathUnresolved(ValueError):
    """The record and the folder mapping give no location on this machine."""


class SourceUnavailable(FileNotFoundError):
    """The location is known, but nothing there can be read."""


class SourceChanged(ValueError):
    """Something exists where the record points, but it is not the recorded material."""


def parse(text):
    """Read a stored path in the style it was written. Reject paths that climb out."""
    if not isinstance(text, str) or not text or "\0" in text:
        raise ValueError("Invalid recorded path")
    if re.match(r"[A-Za-z]:[\\/]|\\\\[^\\]", text):
        path = PureWindowsPath(text)
    elif not text.startswith("/") and ("\\" in text or re.match(r"[A-Za-z]:", text)):
        raise ValueError(f"Relative paths are stored with forward slashes: {text}")
    else:
        path = PurePosixPath(text)
    if ".." in path.parts or not path.parts:
        raise ValueError(f"Recorded path leaves its folder: {text}")
    return path


def record(path, root=PROJECT):
    """Text to store for a local file: project-relative inside the project, else absolute."""
    path = Path(path).resolve()
    try:
        relative = path.relative_to(Path(root).resolve())
    except ValueError:
        return str(path)
    if not relative.parts:
        raise ValueError("Expected a file or folder inside the project, not the project itself")
    return relative.as_posix()


def mapping(file=None):
    """Recorded folder prefixes and the local folders to try for each, in order."""
    file = Path(file or MAPPING)
    if not file.is_file():
        return []
    data = json.loads(file.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not all(
        isinstance(targets, list) and all(isinstance(t, str) for t in targets)
        for targets in data.values()
    ):
        raise ValueError(f"{file} maps each recorded folder to a list of local folders")
    roots = []
    for prefix, targets in data.items():
        folders = [parse(prefix), *map(parse, targets)]
        if not all(folder.is_absolute() for folder in folders):
            raise ValueError(f"{file} needs absolute folders")
        roots.append((folders[0], folders[1:]))
    return roots


def plan(text, *, root=PROJECT, roots=(), native=NATIVE):
    """Candidate locations in order, without touching the disk.

    Each entry is (candidate, folder it must stay inside or None, inferred). Inferred
    candidates come from treating a tail of an old absolute path as project-relative.
    """
    path = parse(text)
    root = native(root)
    if not path.is_absolute():
        return [(root.joinpath(*path.parts), root, False)]
    found = []
    if isinstance(path, native):
        found.append((path, None, False))
    for prefix, targets in roots:
        if type(prefix) is type(path) and path.is_relative_to(prefix):
            rest = path.relative_to(prefix).parts
            for target in targets:
                if isinstance(target, native):
                    found.append((target.joinpath(*rest), target, False))
    # The project may have been moved or opened from another system.
    for start in range(1, len(path.parts)):
        found.append((root.joinpath(*path.parts[start:]), root, True))
    return found


def _described(film):
    """The digest that the draw record beside a film gives for it. Saves reading every large version."""
    if film.suffix != ".mp4":
        return None
    try:
        return json.loads(film.with_name("drawn.json").read_bytes())["video_sha256"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _filed(name, digest, root):
    for path in sorted((Path(root) / "Film").rglob("*")):
        if path.name == name and (_described(path) or sha256(path)) == digest:
            return path
    return None


def find(text, *, directory=False, digest=None, root=PROJECT, roots=None):
    """Return the first candidate that exists. The caller must verify its content.

    With a digest, a film that was sorted into another folder under Film/ is found as well.
    """
    candidates = plan(text, root=root, roots=mapping() if roots is None else roots)
    problems = []
    for candidate, folder, _ in candidates:
        path = Path(candidate)
        try:
            exists = path.exists()
            if exists and folder is not None:
                inside = path.resolve().is_relative_to(Path(folder).resolve())
        except OSError as error:
            problems.append(f"{path} ({error.strerror or error})")
            continue
        if not exists:
            continue
        if folder is not None and not inside:
            raise ValueError(f"{text} resolves outside {folder}")
        if path.is_dir() != directory:
            raise SourceChanged(f"{text} changed: {path} is not the recorded kind of entry")
        return path
    filed = _filed(parse(text).name, digest, root) if digest else None
    if filed:
        return filed
    known = [str(Path(c)) for c, _, inferred in candidates if not inferred]
    if known or problems:
        raise SourceUnavailable(
            f"{text} is not accessible here. Tried {', '.join(problems or known)}"
        )
    raise PathUnresolved(
        f"Cannot place {text} on this machine. It was written on another system, "
        "no folder mapping covers it and this project has no file at its relative path. "
        f"For a folder outside the project, map it to a local folder in {MAPPING}"
    )


def locate(text, digest, *, root=PROJECT, roots=None):
    """Return the recorded file only if its SHA-256 still matches."""
    path = find(text, digest=digest, root=root, roots=roots)
    if sha256(path) != digest:
        raise SourceChanged(f"{text} changed: {path} does not match the recorded SHA-256")
    return path
