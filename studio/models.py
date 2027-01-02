"""Who directs and who reviews in this folder.

    videomakeagent models                   shows it, and at a terminal lets you pick
    videomakeagent models --json            the same for an Agent to read
    videomakeagent models claude            from now on Claude reviews here. claude:opus names a model
    videomakeagent models auto              whoever belongs to the Director, which is the default
    videomakeagent models off               no independent review for now
    videomakeagent models deepseek          the user's own key for DeepSeek. Prepares .env for it
    videomakeagent models api               any other vision model of the user's. Prepares .env for its address, name and key
    videomakeagent models allow codex       the user agrees that a service sees what is sent for review here. The host asks them
    videomakeagent models deny codex        and takes it back

One review alone: `videomakeagent review --critic claude ...`. The Director is changed in its host, with the model picker there.
"""

import argparse
import json
import shutil
import subprocess
import sys

from critic.selection import API, KEPT, KEYED, MODELS, PROGRAMS, SelectionError, api_url, director, env, kept, load_env, pair, parse, programs, resolve
from tools.locate import PROJECT

# What the user fills in, and how it is asked for. It ends up in a file of theirs that nothing here reads aloud or writes to again.
BLANKS = {
    "api": ("地址、模型名和密钥", """\
# 自己的视觉模型 API，给独立审片用。填好保存就行。这个文件不进 Git，密钥不要发到对话里。
# 地址写完整的 Chat Completions 网址，例如 https://example.com/v1/chat/completions
VMA_CRITIC_URL=
VMA_CRITIC_MODEL=
VMA_CRITIC_API_KEY=
"""),
    "deepseek": (" DeepSeek 的密钥", """\
# DeepSeek 的密钥，在 https://platform.deepseek.com 里新建。填好保存就行。这个文件不进 Git，密钥不要发到对话里。
DEEPSEEK_API_KEY=
"""),
}


def look(folder=PROJECT):
    """What can be known without starting a program, signing in or showing a key."""
    data, own = kept(folder), pair()
    said = {"director": director() or None, "critic": None, "chosen": data.get("critic", "auto"), "problem": None,
            "allowed": list(dict.fromkeys([*([own.service] if own else []), *data.get("allowed", [])])), "programs": programs(),
            "keys": [name for name in KEYED if parse(name).key], "api": None}
    try:
        said["api"] = api_url()
    except SelectionError as exc:
        said["api_problem"] = str(exc)
    if env("VMA_CRITIC_BACKEND"):
        said["chosen"] = "environment"
    try:
        choice = resolve(folder=folder)
        said["critic"] = {"service": choice.service, "model": choice.model or None}
        said["problem"] = said["programs"].get(choice.service)
    except SelectionError as exc:
        said["problem"] = None if said["chosen"] == "off" else str(exc)
    return said


def describe(said):
    print(f"导演　{said['director']}（在宿主里换，例如 /model）" if said["director"] else "导演　正在用的这个 Agent")
    if said["critic"]:
        why = {"auto": "跟着导演", "environment": "环境变量 VMA_CRITIC_BACKEND 指定的，去掉它，这里的选择才生效"}.get(said["chosen"], "用户指定的")
        print(f"审片　{' · '.join(filter(None, said['critic'].values()))}（{why}）")
    else:
        print(f"审片　{'用户关掉了' if said['chosen'] == 'off' else '还没有选'}")
    if said["problem"] and said["problem"] != said.get("api_problem"):
        print(said["problem"])
    print("\n可以换成（由用户选，不会自动换）")
    for name, trouble in said["programs"].items():
        print(f"  {name}　{trouble or '装了，登录和额度没有核实'}{'' if trouble or name in said['allowed'] else '，要用户先同意'}")
    for name in KEYED:
        print(f"  {name}　{'填好了密钥' if name in said['keys'] else f'要用户自己的密钥，还没有填。运行 {MODELS} {name}'}")
    print(f"  api　{said['api'] or said.get('api_problem') or f'用户自己的别的视觉模型，还没有接。运行 {MODELS} api'}")
    print("  off　暂时不做独立审片")


def _keep(folder, **changes):
    path = folder / KEPT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**kept(folder), **changes}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def filled(name):
    """Whether the user has written down what this service needs."""
    return bool(env(API[0]) and env(API[1])) if name == "api" else name not in KEYED or bool(parse(name).key)


def prepare_env(folder, name):
    """Empty lines at the end of .env, unless they are there already."""
    path, (what, blank) = folder / ".env", BLANKS[name]
    text = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    if blank.splitlines()[-1] not in text:
        path.write_text(text + ("\n" if text else "") + blank, encoding="utf-8", newline="\n")
    loose = shutil.which("git") and subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=folder, capture_output=True).returncode == 1
    raise SelectionError(f"请用户本人打开 {path}，填好{what}，保存后再运行一次。" + ("\n先把 .env 写进 .gitignore，它现在会被 Git 收进去。" if loose else ""))


def choose(folder, spec):
    name = spec.partition(":")[0]
    if not filled(name):
        prepare_env(folder, name)
    if spec not in ("auto", "off"):
        resolve(spec, folder=folder)  # known, and agreed to
    _keep(folder, critic=spec)


def allow(folder, name):
    service = name if name.startswith("langchain:") and name.count(":") == 1 else parse(name).service
    _keep(folder, allowed=sorted({*kept(folder).get("allowed", []), service}))
    return service


def deny(folder, name):
    """By the name it was allowed with. An API is taken back at every address."""
    if (own := pair()) and own.service == name:
        raise SelectionError(f"{name} 是导演自己这一家，导演本来就看得到片子。不要独立审片，就运行 {MODELS} off。")
    if name == "api" and env(API[2]) or name in KEYED and parse(name).key:
        raise SelectionError("密钥还在 .env 里。请用户把它删掉，就收回了。")
    data = kept(folder)
    critic = data.get("critic", "auto")
    _keep(folder, allowed=[service for service in data.get("allowed", []) if service.partition("@")[0] != name],
          critic="auto" if critic == name or critic.startswith(name + ":") else critic)


def menu(folder):
    """For a person at a terminal. What they pick they have agreed to."""
    describe(look(folder))
    picks = ["auto", *PROGRAMS, *KEYED, "api", "off"]
    print("\n换谁审片？")
    for number, name in enumerate(picks, 1):
        print(f"  {number}　{name}　{ {'auto': '跟着导演', 'deepseek': '自己的密钥', 'api': '自己的视觉模型', 'off': '暂时不做独立审片'}.get(name, '订阅')}")
    answer = input("写序号，或者直接写，例如 claude:opus。回车不改：").strip()
    if not answer:
        return
    spec = picks[int(answer) - 1] if answer.isdecimal() and 0 < int(answer) <= len(picks) else answer
    if not filled(name := spec.partition(":")[0]):
        prepare_env(folder, name)
    if spec not in ("auto", "off"):
        allow(folder, spec)
    choose(folder, spec)
    print()
    describe(look(folder))


def main():
    parser = argparse.ArgumentParser(prog=MODELS, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", nargs="?", metavar="WHO", help="auto, off, claude, codex, antigravity, deepseek, api, langchain:provider:model, or allow and deny")
    parser.add_argument("service", nargs="?", help="with allow and deny")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if (args.what in ("allow", "deny")) != bool(args.service):
        parser.error("allow 和 deny 后面写是哪一家，例如 allow codex。其他用法只写一个词")
    try:
        load_env()
        if args.what == "allow":
            service = allow(PROJECT, args.service)
            who = f"{service}:模型名" if args.service == service and ":" in service else args.service  # LangChain needs one
            print(f"记下了：用户同意让 {service} 看这个文件夹里送审的委托原文、片子、评语和讨论。\n"
                  f"以后都让它审，运行 {MODELS} {who}。只这一次，在首评或讨论的命令里加 --critic {who}。")
            return
        if args.what == "deny":
            deny(PROJECT, args.service)
            print(f"记下了：不再让 {args.service} 看这个文件夹里的片子。")
            return
        if args.what:
            choose(PROJECT, args.what)
        elif not args.json and sys.stdin.isatty() and not director():
            return menu(PROJECT)
        said = look()
        print(json.dumps(said, ensure_ascii=False, indent=1)) if args.json else describe(said)
    except (SelectionError, EOFError, KeyboardInterrupt) as exc:
        raise SystemExit(str(exc) or "没有改动。") from None


if __name__ == "__main__":
    main()
