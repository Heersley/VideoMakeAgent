"""Puts waiting drafts in front of the user, in whichever agent is at work. Called by that agent's own hook:

    python3 creative_library/gate.py claude | antigravity | codex

Settings: .claude/settings.json; .agents/hooks.json; .codex/hooks.json with its config.toml and rules/library.rules.
When an agent runs `confirm`, the user is shown the drafts word for word and is asked. Editing the database
around the library's own commands is refused. A host without such a hook cannot write either: see consent.py.
Standard library only.
"""

import json
import re
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from creative_library import consent  # noqa: E402

ROOT = re.compile(r"-m\s+creative_library\s+--root[=\s]\s*(\S+)")
CONFIRM = re.compile(r"-m\s+creative_library(?:\s+--root[=\s]\s*\S+)?\s+confirm\b((?:\s+[^\s|;&<>\d]\S*|\s+\d+(?![\d>]))*)")
STORE = r"\.local[/\\]creative[/\\][^|;&\s]*(?:\.sqlite|drafts)"
SQL = re.compile(r"\b(?:insert\s+(?:or\s+\w+\s+)?into|replace\s+into|update\s+\w+\s+set|delete\s+from|drop\s+table|alter\s+table)\b", re.I)
AROUND = re.compile(
    r"(?:\b(?:rm|mv|tee|truncate|dd|del|Remove-Item|Move-Item|Set-Content)\b|>)[^|;&\n]*" + STORE
    + r"|\b(?:cp|rsync|install|copy|Copy-Item)\b[^|;&\n]*\s\S*" + STORE + r"\S*\s*(?:$|[|;&\n])"
)
INSIDE = re.compile(r"(?:from|import)\s+creative_library(?:.|\n)*\b(?:remember|classify|withdraw|ingest|approve|revoke)\(")
TEXT = re.compile(r"^([^\n]*?)<<-?\s*(['\"]?)(\w+)\2([^\n]*)\n.*?^\s*\3\s*$", re.S | re.M)  # a here-document
HOSTS = {"claude": "Bash", "codex": "Bash", "antigravity": "run_command"}


def executed(command, *programs):
    """The command, with the text of here-documents only where one of these programs runs it."""
    runs = lambda m: re.search(r"(?:^|[|;&\s/])(?:" + "|".join(programs) + r")[\d.]*\b", m[1] + m[4])
    return TEXT.sub(lambda m: m[0] if runs(m) else m[1] + m[4], command)


def library_of(command):
    named = ROOT.search(command)
    return PROJECT / (named[1].strip("'\"") if named else ".local/creative")


def judge(command):
    """None, or (deny, reason, None), or (ask, what the user must see, the digest of what they see)."""
    shell = executed(command, "bash", "sh", "zsh")
    if found := list(CONFIRM.finditer(shell)):
        words = found[0][1].split()
        if "--help" in words or "-h" in words:
            return None
        if len(found) > 1 or any(not w.isdigit() for w in words):
            return "deny", "一条命令只写一次 confirm，后面只跟草稿编号。用户要在弹窗里看到草稿原文。", None
        try:
            drafts = consent.waiting(library_of(shell), [int(w) for w in words])
        except (OSError, ValueError):
            drafts = []  # the library itself says what is wrong, and writes nothing without the user
        if not drafts:
            return None
        return "ask", "以下内容将写入 Creative Library，同意才会写：\n\n" + "\n\n".join(map(consent.describe, drafts)), consent.digest(drafts)
    code = executed(command, "bash", "sh", "zsh", "python", "sqlite3")
    if "catalog.sqlite" in code and SQL.search(code) or AROUND.search(code) or INSIDE.search(code):
        return "deny", "不要绕过 creative_library 的命令直接改片库。先用 remember 等命令存成草稿，再由用户确认。", None


def proved(command, shown):
    """The command as it runs once the user has agreed."""
    call = CONFIRM.search(command)[0]
    return command.replace(call, f"{call} --shown {shown}", 1)


def reply(host, call):
    """What this host's hook has to print, or None to stay out of the way."""
    if host == "antigravity":
        tool = call.get("toolCall", {})
        given = tool.get("args", {})
        command = given.get("CommandLine", "")
        verdict = judge(command) if tool.get("name") == HOSTS[host] else None
        if verdict is None:
            return {}
        decision, reason, shown = verdict
        if decision == "deny":
            return {"decision": "deny", "reason": reason}
        return {"decision": "force_ask", "reason": reason, "overwrite": {"CommandLine": proved(command, shown)}}
    given, event = call.get("tool_input", {}), call.get("hook_event_name", "PreToolUse")
    command = given.get("command", "")
    if host == "codex" and event == "PreToolUse":
        consent.take_proof(library_of(command))  # whatever is still there belongs to a request the user turned down
    if call.get("tool_name") != HOSTS[host]:
        path = str(given.get("file_path", ""))
        verdict = ("deny", "不要直接改片库的文件。", None) if re.search(STORE, path) else None
    else:
        verdict = judge(command)
    if verdict is None:
        return None
    decision, reason, shown = verdict
    if host == "codex":
        if decision == "ask":  # a rule makes Codex ask; only then does this event come, and only then is there proof
            if event != "PermissionRequest":
                return None
            consent.leave_proof(library_of(command), shown)
            return {"systemMessage": reason}
        if event == "PermissionRequest":
            return {"hookSpecificOutput": {"hookEventName": event, "decision": {"behavior": "deny", "message": reason}}}
    said = {"hookEventName": event, "permissionDecision": decision, "permissionDecisionReason": reason}
    if shown:
        said["updatedInput"] = given | {"command": proved(command, shown)}
    return {"hookSpecificOutput": said}


def main():
    host = sys.argv[1]
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    said = reply(host, json.loads(sys.stdin.read()))
    if said is not None:
        print(json.dumps(said, ensure_ascii=False))


if __name__ == "__main__":
    main()
