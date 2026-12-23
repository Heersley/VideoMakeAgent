"""A Git of its own inside .local, for the library, the user's wishes, experience and reviews. It has no remote, so nothing can be pushed."""

import subprocess
import time
from pathlib import Path

LOCAL = Path(__file__).resolve().parents[1] / ".local"


def keep(message, *paths, home=LOCAL):
    """Commits these files as they are now. Earlier versions stay readable: git -C .local log -p"""
    def git(*args):
        for pause in (0.1, 0.3, 1, 3, 6, 0):  # another command may be committing at this moment
            done = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(home), *args], capture_output=True, encoding="utf-8")
            if "lock" not in done.stderr or not pause:
                return done
            time.sleep(pause)

    home = Path(home)
    names = [Path(p).resolve().relative_to(home.resolve()).as_posix() for p in paths if Path(p).is_file()]
    if not names:
        return False
    if not (home / ".git").exists():
        for args in (["init", "-q"], ["config", "user.name", "VideoMakeAgent"], ["config", "user.email", "local"],
                     ["config", "core.autocrlf", "false"], ["config", "core.quotepath", "false"], ["config", "status.showUntrackedFiles", "no"]):
            git(*args)
    added = git("add", "-f", "--", *names)
    if added.returncode:
        raise RuntimeError(f"The local Git did not take {', '.join(names)}: {added.stderr.strip()[-300:]}")
    return git("commit", "-q", "-m", message, "--", *names).returncode == 0  # False when nothing had changed
