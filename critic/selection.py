"""Who reviews. The Director is the Agent the user talks to. The Critic is its own maker's model, unless the user says otherwise.

One notation everywhere, a service and, where one is meant, a model of it:

    auto                                      the Director's own service
    claude   codex   antigravity              a subscription. claude:opus names a model
    deepseek                                  the user's own key for DeepSeek, which stands in .env
    api                                       any other vision model of the user's. Its address, name and key stand in .env
    langchain:google_genai:gemini-4-carbon    any provider that LangChain knows. Its key stands in .env as well
    off                                       no independent review for now

The boundary is who gets to see the films. A service other than the Director's own does so only after the user has agreed, once for
each folder of works. A key that they have put into its .env says the same. Within that, who reviews what is for the user and the Director
to decide. Nothing here starts a program, signs in or spends anything, and when a choice fails, nothing else is tried in its place.
"""

import json
import os
import re
import sys
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from critic import antigravity_isolated, claude_isolated, codex_isolated
from critic.codex_isolated import NoAnswer
from tools.locate import PROJECT, command

PROGRAMS = {"claude": claude_isolated, "codex": codex_isolated, "antigravity": antigravity_isolated}  # subscriptions, each through its own
KEYED = {"deepseek": ("https://api.deepseek.com/chat/completions", "deepseek-flash", "DEEPSEEK_API_KEY")}  # only the key is missing
# What a host sets for every command that the Director runs. DeepSeek Harness has no other service than the user's key.
MARKS = {"claude": "CLAUDECODE", "codex": "CODEX_THREAD_ID", "antigravity": "ANTIGRAVITY_AGENT", "deepseek": "DSH_SESSION_ID"}
API = ("VMA_CRITIC_URL", "VMA_CRITIC_MODEL", "VMA_CRITIC_API_KEY")
KEPT = ".local/models.json"
MODELS = command("models", "studio models")


class SelectionError(RuntimeError):
    """The user has something to decide first. Nothing was sent to anybody."""


class Undecided(SelectionError):
    """Nobody can review as things stand. The user picks somebody, see choices()."""


def env(name):
    return os.getenv(name, "").strip()


def written(folder=PROJECT):
    """The user's own settings and keys, from .env in the folder of works."""
    path = folder / ".env"
    if not path.is_file():
        return {}
    try:
        from dotenv import dotenv_values
    except ImportError:  # a Python from before this was needed
        raise SelectionError(f"读 .env 要用 python-dotenv，这个 Python 里还没有。先运行 {sys.executable} -m pip install python-dotenv") from None
    try:
        values = dotenv_values(path, interpolate=False, encoding="utf-8-sig")  # Notepad may put a mark in front
    except UnicodeDecodeError:  # PowerShell's > writes UTF-16
        raise SelectionError(f"{path} 要存成 UTF-8，现在的编码读不了。") from None
    return {name: value.strip() for name, value in values.items() if value and value.strip()}


def load_env(folder=PROJECT):
    """What the user has written there, for this process. What the environment has already counts more."""
    values = written(folder)
    # These belong together: a key must never go to another address. DeepSeek Harness reads the same file and hands on all but the key.
    if env(API[0]) not in ("", values.get(API[0])):
        values = {name: value for name, value in values.items() if name not in API}
    here = {key for *_, key in KEYED.values()}  # such a key may also lie around for other things. The one of this folder comes first
    for name, value in values.items():
        os.environ[name] = value if name in here else os.environ.get(name) or value


def kept(folder=PROJECT):
    """What the user has chosen for this folder, and which services they have agreed to."""
    path = folder / KEPT
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if not isinstance(data.get("critic", ""), str) or not isinstance(data.get("allowed", []), list):
            raise ValueError
    except (OSError, ValueError, AttributeError):
        raise SelectionError(f"读不懂 {path}，先停在这里。改好它，或者删掉它，就回到默认。") from None
    return data


def director():
    """The Director's own service, in the same notation. Empty when its host does not say, or when one host runs inside another."""
    if name := env("VMA_DIRECTOR"):
        return name
    marks = [name for name, mark in MARKS.items() if env(mark)]
    return marks[0] if len(marks) == 1 else ""


@dataclass(frozen=True)
class Choice:
    backend: str
    model: str = ""
    url: str = ""
    key: str = field(default="", repr=False)

    @property
    def name(self):
        return next((name for name, (url, *_) in KEYED.items() if url == self.url), self.backend.removesuffix("_isolated"))

    @property
    def spec(self):
        """As the user would write it."""
        return f"{self.name}:{self.model}" if self.model else self.name

    @property
    def service(self):
        """Who receives the films. This is what the user agrees to."""
        if self.name == "api":
            return f"api@{self.url}"
        return ":".join(self.spec.split(":")[:2 if self.name == "langchain" else 1])

    def record(self, actual=None):
        """For our own files. The Critic is never told who it is."""
        return {"asked": self.spec, "service": self.service, "model": actual or self.model or None}


def _model(name):
    if name and (name.startswith("sk-") or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._:/+\[\]-]{0,199}", name)):
        raise SelectionError("这不像一个模型名。这里只写模型名，密钥写在 .env 里。")
    return name


def api_url():
    """Validate the configured endpoint before using, displaying or recording it."""
    address = env(API[0])
    if not address:
        return None
    try:
        url = urlsplit(address)
        local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
        if url.hostname and url.port != 0 and (local or url.scheme == "https") and re.fullmatch(r"[\w.:/\[\]~%+-]+", address, re.ASCII):
            return address
    except ValueError:
        pass
    raise SelectionError("VMA_CRITIC_URL 要写完整的 HTTPS 地址，不带账号、问号后面的参数和 #。只有本机地址可以用 HTTP。")


def parse(spec):
    """A choice as it is written. What it leaves open comes from the environment."""
    name, _, model = spec.partition(":")
    if name in PROGRAMS:
        return Choice(f"{name}_isolated", _model(model or env(f"VMA_CRITIC_{name.upper()}_MODEL")))
    if name in KEYED:
        url, usual, key = KEYED[name]
        return Choice("api", _model(model or usual), url, env(key) or (env(API[2]) if env(API[0]) == url else ""))
    if name == "api":
        url, model = api_url(), model or env(API[1])
        if not url or not model:
            raise SelectionError(f"还没有接上自己的 API，缺少 {API[0]} 或 {API[1]}。运行 {MODELS} api，它会备好 .env，请用户填上地址、模型名和密钥。")
        return Choice("api", _model(model), url, env(API[2]))
    if name == "langchain" and ":" in model.strip(":"):
        return Choice("langchain", _model(model))
    raise SelectionError(f"不认识“{spec}”。可以写 auto、off、claude、codex、antigravity、deepseek、api 或 langchain:提供方:模型。前面几家后面可以加 :模型名。")


def pair():
    """The Director's own service as a Critic. None when we know of none."""
    try:
        return parse(director())
    except SelectionError:
        return None


def resolve(spec=None, *, model=None, folder=PROJECT):
    """The one gate. Every review and every turn of a discussion asks here who answers."""
    if model is not None:
        return Choice("injected", type(model).__name__)
    if spec is None and (backend := env("VMA_CRITIC_BACKEND")):  # written into the environment by the user, so agreed to
        named = {**{f"{name}_isolated": name for name in PROGRAMS}, "api": "api", "langchain": f"langchain:{env(API[1])}"}
        if backend not in named:
            raise SelectionError(f"VMA_CRITIC_BACKEND 不能写 {backend}。可以写 {'、'.join(named)}，或者不设。")
        return parse(named[backend])
    data = kept(folder)
    spec = spec or data.get("critic", "auto")
    if spec == "off":
        raise SelectionError(f"这个文件夹现在不做独立审片。要恢复，运行 {MODELS} auto。")
    own = pair()
    choice = own if spec == "auto" else parse(spec)
    if choice is None:
        raise Undecided("这个 Agent 没有自带独立审片，要请用户选一家来审。创作不受影响。")
    if choice.name in KEYED and not choice.key:
        raise Undecided(f"请 {choice.name} 审片要用用户自己的密钥，还没有填。运行 {MODELS} {choice.name}，它会备好 .env，请用户自己填上。")
    by_hand = choice.key and choice.key in (env(API[2]), *written(folder).values())  # a key kept for other things is no consent
    if not by_hand and choice.service not in {own and own.service, *data.get("allowed", [])}:
        raise SelectionError(
            f"用户还没有同意让 {choice.service} 看这个文件夹里的片子，先停在这里。它会收到送审的委托原文、画面、声音、评语和讨论，用的是它那边的额度。\n"
            f"请先告诉用户。同意的话，运行 {MODELS} allow {choice.service.partition('@')[0]}，再重来一次。")
    return choice


def programs():
    """Each subscription, with what keeps it from starting here or None. Whether it is signed in and has quota left shows only in use."""
    state = {}
    for name, program in PROGRAMS.items():
        try:
            program.settings()
        except RuntimeError as exc:
            state[name] = str(exc)
        else:
            state[name] = None
    return state


def explain(error):
    """What the Agent reads when a review or a turn did not come about."""
    return f"{error}\n{choices()}" if isinstance(error, (NoAnswer, Undecided)) else str(error)


def choices():
    """What the user can pick from, for the Agent to pass on. The picking is theirs."""
    here = "、".join(name for name, trouble in programs().items() if not trouble)
    return ("请把这几条告诉用户，由用户选，不会自动换成别家：\n"
            f"- 用已有的订阅：{f'这台电脑上装了 {here}，登录和额度没有核实' if here else '这台电脑上没有找到 claude、codex 或 agy'}\n"
            f"- 用自己的密钥：DeepSeek 运行 {MODELS} deepseek，别的视觉模型运行 {MODELS} api，都会备好 .env，由用户自己填\n"
            f"- 暂时不做独立审片：运行 {MODELS} off")
