"""VideoMakeAgent in a folder of your own.

    videomakeagent init [FOLDER]      prepare a folder for films: the guide, the skills and the tools, for any agent host
    videomakeagent remove [FOLDER]    take these files out again. Films, library and reviews stay
    videomakeagent library ...        films to learn from, the user's wishes, experience
    videomakeagent models ...         who directs, who reviews, and how to change it
    videomakeagent review ...         the independent first review of a film
    videomakeagent discuss ...        the talk after it
    videomakeagent python ...         runs a film's code, with the renderer and the usual drawing packages at hand
    videomakeagent slim ...           smaller copies of a finished film's older versions
    videomakeagent fonts ...          fonts with a dot in their 0
    videomakeagent mcp                the Director's three tools, started by the host

The program is installed once and lies apart from the works. `init` writes the files below and remembers their text in
.videomakeagent.json, which also marks the folder. So an update or `remove` knows a file that is still as it was written from one
that the user has changed or had before. Those are left alone and named.
"""

import json
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

from tools.locate import MARK, PROGRAM, media_tool, works

PARTS = {"library": "creative_library", "models": "studio.models", "review": "experiments.critic_007.run", "discuss": "critic.dialogue",
         "slim": "tools.slim", "fonts": "tools.fonts", "mcp": "tools.mcp_server"}
FILES = {
    "AGENTS.md": "studio/files/director.md",
    "CLAUDE.md": "studio/files/claude-code.md",
    "docs/PRINCIPLES.md": "docs/PRINCIPLES.md",
    ".gitignore": "studio/files/gitignore.txt",
    ".mcp.json": "studio/files/mcp.json",
    ".claude/settings.json": "studio/files/claude-settings.json",
    ".claude/skills/render-film/SKILL.md": "studio/files/render-film.md",
    ".claude/skills/models/SKILL.md": "studio/files/models.md",
    ".codex/config.toml": "studio/files/codex-config.toml",
    ".codex/rules/library.rules": "studio/files/codex-library.rules",
    ".agents/skills/render-film/SKILL.md": "studio/files/render-film.md",
    ".agents/skills/models/SKILL.md": "studio/files/models.md",
    ".agents/hooks.json": "studio/files/antigravity-hooks.json",
    ".agents/mcp_config.json": "studio/files/mcp.json",
}


# Every host has places of its own for these things, and the Agent that installs this knows its host best. So it is told what there is.
CONNECT = """\
给正在安装它的 Agent：
- 导演的指引在 AGENTS.md，两个 Skill 在 .agents/skills/，工具服务用 `videomakeagent mcp` 启动，写法见 .mcp.json。
- 你的宿主会自己读这几处，就不用管。不会的话，照它的规矩接过去，例如放一个指向 AGENTS.md 的指引文件。改动文件夹以外的设置，先问用户。
- 没有工具服务、没有 Skill 也能用：命令有同样的本事，Skill 就是可以直接读的文件。
- 接好以后告诉用户：在这个文件夹里新开一个对话，说想拍什么就行。谁来审片，随时说一声就换。"""


def _read(path):
    return path.read_text(encoding="utf-8") if path.is_file() else None


def _remembered(folder):
    return json.loads(_read(folder / MARK) or "{}")


def init(folder):
    """Writes what is missing or still as an earlier `init` left it. Returns the names of files that are somebody else's."""
    folder.mkdir(parents=True, exist_ok=True)
    mark = _remembered(folder)
    before, now, theirs = mark.get("files", {}), {}, []
    for name, source in FILES.items():
        path, text = folder / name, (PROGRAM / source).read_text(encoding="utf-8")
        if _read(path) not in (None, text, before.get(name)):
            theirs.append(name)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        now[name] = text
    kept = {name: text for name, text in before.items() if name in theirs}  # changed by the user after we wrote it
    (folder / MARK).write_text(json.dumps({**mark, "files": {**kept, **now}}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return theirs


def remove(folder):
    """Deletes the files that are still as `init` wrote them, and the folders that this leaves empty. Returns those that were changed."""
    changed = []
    for name, text in _remembered(folder).get("files", {}).items():
        path = folder / name
        if _read(path) == text:
            path.unlink()
            for parent in path.relative_to(folder).parents:
                if parent.parts and not any((folder / parent).iterdir()):
                    (folder / parent).rmdir()
        elif path.is_file():
            changed.append(name)
    (folder / MARK).unlink(missing_ok=True)
    return changed


def lacking():
    """What this computer still needs, and for what."""
    here = lambda *names: any(shutil.which(name) for name in names)
    return [text for text, there in {
        "FFmpeg：渲染、看片和听声音都要用。": here(media_tool("ffmpeg")) and here(media_tool("ffprobe")),
        "Git：保存偏好、经验和评语的历史。": here("git"),
    }.items() if not there]


def _not_the_program(folder):
    if (folder / "studio/__main__.py").is_file():
        raise SystemExit(f"{folder} 是程序自己的仓库，本来就能用，什么都没有动。请换一个放作品的文件夹。")


def _tell_init(folder):
    from critic.selection import SelectionError, load_env
    from studio.models import describe, look

    _not_the_program(folder)
    theirs = init(folder)
    print(f"作品文件夹：{folder}")
    if theirs:
        print("这几个文件你已经有了，内容不一样，没有动。请对照后面的原文，把需要的部分并进去：")
        print("\n".join(f"  {name}　原文：{PROGRAM / FILES[name]}" for name in theirs))
    if missing := lacking():
        print("还缺：\n" + "\n".join(f"  {text}" for text in missing))
    try:
        load_env(folder)
        describe(look(folder))
    except SelectionError as exc:
        print(exc)
    print("\n" + CONNECT)


def _tell_remove(folder):
    _not_the_program(folder)
    if not (folder / MARK).is_file():
        raise SystemExit(f"{folder} 不是 videomakeagent init 准备的文件夹，什么都没有动。")
    changed = remove(folder)
    print(f"已从 {folder} 拿走指引和宿主设置。影片、画法、创作库和评审记录都留着。")
    if changed:
        print("这几个文件你改过，也留着：" + "、".join(changed))
    print("程序本身用 uv tool uninstall videomakeagent 卸载。")


def ask():
    """Antigravity's hook: the user confirms what is written into the library and who may see their films. The command says all of it."""
    sys.stdin.reconfigure(encoding="utf-8")
    line = json.load(sys.stdin).get("toolCall", {}).get("args", {}).get("CommandLine", "")
    asks = any(words in line for words in ("videomakeagent library note", "creative_library note", "videomakeagent models allow", "studio models allow"))
    print(json.dumps({"decision": "force_ask", "reason": line} if asks else {}, ensure_ascii=False))


def python(args):
    """In the place of this process where the system can do that, so that stopping the command stops the film's code."""
    if os.name != "nt":
        os.execv(sys.executable, [sys.executable, *args])
    raise SystemExit(subprocess.run([sys.executable, *args]).returncode)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    name, *args = sys.argv[1:] or ["--help"]
    if name in ("init", "remove") and len(args) < 2 and not any(a.startswith("-") for a in args):
        return {"init": _tell_init, "remove": _tell_remove}[name](Path(*args).resolve())
    if name == "ask":
        return ask()
    if name not in PARTS and name != "python":
        raise SystemExit(__doc__ if name in ("-h", "--help") else f"没有这个用法：videomakeagent {' '.join([name, *args])}\n\n{__doc__}")
    if works() is None:
        raise SystemExit("这里不是作品文件夹。先到放作品的文件夹里运行 videomakeagent init。")
    if name == "python":
        python(args)
    sys.argv[1:] = args
    runpy.run_module(PARTS[name], run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
