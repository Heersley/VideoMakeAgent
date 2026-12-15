"""Shared Codex isolation and strict verification of legacy exec archives."""

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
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

CODE_MODE_WARNING = {
    **CODE_MODE_DISABLED,
    "item": {**CODE_MODE_DISABLED["item"], "severity": "warning"},
}


class IsolationViolation(RuntimeError):
    """The CLI produced an event outside the single-text-turn protocol."""


def settings():
    exe = shutil.which("codex")
    if not exe or (os.name == "nt" and Path(exe).suffix.lower() != ".exe"):
        raise RuntimeError("codex_isolated requires the native Codex CLI on PATH")
    home = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
    auth = home / "auth.json"
    if not auth.is_file():
        raise RuntimeError("codex_isolated requires ChatGPT login in CODEX_HOME/auth.json")
    return str(Path(exe).absolute()), auth


@contextmanager
def _temporary_root():
    parent = Path(tempfile.gettempdir()).resolve()
    if parent.is_relative_to(REPO):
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
    # Tool results can themselves be JSON encoded within a history string.
    normalized = re.sub(r"[\\/]+", "/", prompt).casefold()
    if REPO.as_posix().casefold() in normalized:
        raise IsolationViolation("Repository path in Critic input")


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return fields


def _audit(stream, log):
    expected = ("thread.started", "turn.started", "item.completed", "turn.completed")
    answer = usage = None
    count = 0
    notice_seen = False
    for line in stream:
        try:
            event = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_fields)
        except ValueError:
            raise IsolationViolation("Malformed Codex JSONL event") from None
        if not isinstance(event, dict):
            raise IsolationViolation("Invalid Codex event")
        kind = event.get("type")
        if count == 1 and not notice_seen and event in (CODE_MODE_DISABLED, CODE_MODE_WARNING):
            log.write(line)
            notice_seen = True
            continue
        if kind in ("error", "turn.failed"):
            raise RuntimeError(
                "Codex inference failed. Check ChatGPT login, quota and connectivity"
            )
        if count >= len(expected) or kind != expected[count]:
            raise IsolationViolation("Unexpected Codex event or native tool invocation")
        count += 1
        if kind == "thread.started":
            if set(event) != {"type", "thread_id"} or not isinstance(event["thread_id"], str):
                raise IsolationViolation("Invalid Codex thread")
        elif kind == "turn.started":
            if set(event) != {"type"}:
                raise IsolationViolation("Unexpected Codex turn data")
        elif kind == "item.completed":
            item = event.get("item")
            if (
                set(event) != {"type", "item"}
                or not isinstance(item, dict)
                or set(item) - {"id", "type", "text", "phase"}
                or not isinstance(item.get("id"), str)
                or item.get("type") != "agent_message"
                or item.get("phase", "final_answer") != "final_answer"
                or not isinstance(item.get("text"), str)
            ):
                raise IsolationViolation("Codex native tool or non-final message blocked")
            answer = item["text"]
        else:
            usage = event.get("usage")
            if (
                set(event) != {"type", "usage"}
                or not isinstance(usage, dict)
                or any(type(n) is not int for n in usage.values())
            ):
                raise IsolationViolation("Unexpected Codex completion data")
        log.write(line)
    if not count:
        raise RuntimeError(
            "codex exec emitted no events. Check CLI version, config and sandbox support"
        )
    if count != len(expected):
        raise IsolationViolation("Incomplete Codex event stream")
    return answer, usage


def _run(cmd, cwd, env, prompt, log):
    # A file for stdin avoids blocking the audit reader on a large prompt.
    with tempfile.TemporaryFile(dir=env["TEMP"]) as source:
        source.write(prompt.encode("utf-8"))
        source.seek(0)
        with subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=source,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as proc:
            timer = threading.Timer(600, proc.kill)
            timer.start()
            try:
                answer, usage = _audit(proc.stdout, log)
                if proc.wait() != 0:
                    raise RuntimeError("codex exec failed after emitting a response")
                return answer, usage
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                timer.join()


def infer(exe, auth, prompt, images, result):
    _check_prompt(prompt)
    result.mkdir()
    (result / "prompt.txt").write_bytes(prompt.encode("utf-8"))
    start = time.monotonic()
    info = {"transport": "codex_isolated", "started": datetime.now(UTC).isoformat(), "exit_code": 1}
    try:
        with _temporary_root() as root:
            cwd = root / "work"
            cwd.mkdir()
            env = _environment(root, auth)
            cmd = [
                exe,
                "exec",
                "--sandbox",
                "read-only",
                "--json",
                "--skip-git-repo-check",
                "--ephemeral",
                "--ignore-rules",
                "--strict-config",
            ]
            for index, url in enumerate(images, 1):
                prefix, encoded = url.split(",", 1)
                if prefix != "data:image/jpeg;base64":
                    raise ValueError("Expected embedded JPEG")
                name = f"frame_{index:03d}.jpg"
                (cwd / name).write_bytes(base64.b64decode(encoded, validate=True))
                cmd.extend(["-i", name])
            with (result / "events.jsonl").open("xb") as log:
                raw, usage = _run([*cmd, "--", "-"], cwd, env, prompt, log)
        answer = json.loads(raw, object_pairs_hook=_unique_fields)
        (result / "raw.md").write_bytes(raw.encode("utf-8"))
        info.update(exit_code=0, inspect=[], usage=usage)
        return answer
    except IsolationViolation as error:
        info["inspect"] = [str(error)]
        raise
    finally:
        info["seconds"] = round(time.monotonic() - start, 2)
        (result / "run.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
