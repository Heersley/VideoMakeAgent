"""What keeps a Codex session to itself: an empty home, no tools, no project files. Used by app_server.py."""

import json
import os
import re
import shutil
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from tools.locate import PROGRAM, PROJECT

REPO = PROGRAM
OURS = {PROGRAM, PROJECT}  # neither the program nor the works may lie around the Critic or be named to it
CONFIG = """\
approval_policy = "never"
web_search = "disabled"
project_doc_max_bytes = 0
cli_auth_credentials_store = "file"
forced_login_method = "chatgpt"
history.persistence = "none"
windows.sandbox = "mxc"
agents.enabled = false
suppress_unstable_features_warning = true

[mcp_servers]

[features]
skip_host_skill_discovery = true
skill_mcp_dependency_install = false
memories = false
hooks = false
plugins = false
apps = false
mcp_connection_sharing = false
shell_tool = false
shell_snapshot = false
unified_exec = false
multi_agent_v2 = false
view_image = false
image_generation = false
in_app_browser = false
browser_use = false
computer_use = false
code_mode_host = false
goals = false
"""

# CLI 0.177.4 and 0.178.0-alpha.5 differ by exactly one severity field.
CODE_MODE_DISABLED = {
    "type": "item.completed",
    "item": {
        "id": "item_0",
        "type": "error",
        "message": "Code Mode is unavailable because code-mode host is disabled. "
        "Code mode will fail closed; enable `features.code_mode_host` "
        "and install `codex-code-mode-host`.",
    },
}


class NoAnswer(RuntimeError):
    """The service did not answer: no sign-in, no quota, no connection. It is for the user to say what happens next."""


class IsolationViolation(RuntimeError):
    """The CLI produced an event outside the single-text-turn protocol."""


def settings():
    exe = shutil.which("codex")
    if not exe or (os.name == "nt" and Path(exe).suffix.lower() != ".exe"):
        raise RuntimeError("没有找到 Codex 的命令行程序 codex" + ("（要原生的 codex.exe）" if os.name == "nt" else ""))
    home = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
    auth = home / "auth.json"
    if not auth.is_file():
        raise RuntimeError("Codex 装了，还没有用 ChatGPT 账号登录过，缺少登录文件 auth.json")
    return str(Path(exe).absolute()), auth


@contextmanager
def _temporary_root():
    parent = Path(tempfile.gettempdir()).resolve()
    if any(parent.is_relative_to(folder) for folder in OURS):
        raise RuntimeError("codex_isolated requires a system temp directory outside the repo")
    root = Path(tempfile.mkdtemp(prefix="vma-", dir=parent))
    try:
        yield root
    finally:
        # Windows scanners can retain a handle briefly after the CLI exits.
        for attempt in range(6):
            try:
                shutil.rmtree(root)
                break
            except OSError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * 2**attempt)


def _environment(root, auth):
    home = root / "codex"
    profile = root / "profile"
    home.mkdir()
    profile.mkdir()
    try:
        data = json.loads(auth.read_bytes())
        if (
            data.get("auth_mode") != "chatgpt"
            or not data.get("tokens")
            or data.get("OPENAI_API_KEY")
        ):
            raise ValueError
    except (OSError, ValueError, AttributeError):
        raise RuntimeError("codex_isolated requires a readable ChatGPT auth.json") from None
    (home / "auth.json").write_text(json.dumps(data), encoding="utf-8")
    (home / "config.toml").write_text(CONFIG, encoding="utf-8")
    # Do not inherit API keys, tool configuration, tracing, or parent thread identity.
    keep = (
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
    )
    env = {k: os.environ[k] for k in keep if k in os.environ}
    if os.name == "nt" and not (env.get("SYSTEMDRIVE") and env.get("SYSTEMROOT")):
        raise RuntimeError("Windows MXC sandbox requires SystemDrive and SystemRoot")
    env["PATH"] = str(Path(env["SYSTEMROOT"]) / "System32") if os.name == "nt" else os.defpath
    env["CODEX_HOME"] = str(home)
    for name in (
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "XDG_CONFIG_HOME",
        "TMP",
        "TEMP",
        "TMPDIR",
    ):
        env[name] = str(profile)
    return env


def _check_prompt(prompt):
    def normalized(text):
        return re.sub(r"[\\/]+", "/", text).casefold()

    roots = [normalized(folder.as_posix()) for folder in OURS]
    while True:
        text = normalized(prompt)
        if any(root in text for root in roots):
            raise IsolationViolation("Repository path in Critic input")
        if r"\u" not in prompt:
            return
        # A tool result can itself contain JSON. Unwrap backslashes and Unicode escapes
        # one layer at a time, keeping surrogate pairs together and Windows names like \temp intact.
        prompt, count = re.subn(r'(?:\\(?:\\|u[0-9a-fA-F]{4}))+', lambda m: json.loads(f'"{m[0]}"'), prompt)
        if not count:
            return


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return fields
