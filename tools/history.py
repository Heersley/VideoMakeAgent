"""A Git of its own inside .local, for the library, the user's wishes, experience and reviews. It has no remote, so nothing can be pushed."""

import subprocess
import time
from pathlib import Path

from tools.locate import PROJECT

LOCAL = PROJECT / ".local"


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
    for _ in range(5):
        done = git("add", "-f", "--", *names)
        if done.returncode:
            break
        done = git("commit", "-q", "-m", message, "--", *names)
        if done.returncode == 0:
            return True
        if not git("status", "--porcelain", "--ignored", "-uall", "--", *names).stdout:
            return False  # nothing had changed
        # Other commits were in the way, or one that began before this add wrote its own list of files over it. Once more.
    raise RuntimeError(f"The local Git did not take {', '.join(names)}: {done.stderr.strip()[-300:]}")
