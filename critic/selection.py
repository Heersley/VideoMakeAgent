"""Who reviews. The Director is the Agent the user talks to. The Critic is its own maker's model, unless the user says otherwise.

One notation everywhere, a service and, where one is meant, a model of it:

    auto                                      the Director's own service
    claude   codex   antigravity              a subscription. claude:opus names a model
    api                                       the user's own vision model. Its address, name and key stand in .env
    langchain:google_genai:gemini-4-carbon    any provider that LangChain knows. Its key stands in .env as well
    off                                       no independent review for now

The boundary is who gets to see the films. A service other than the Director's own does so only after the user has agreed, once for
each folder of works. A key that they have put into .env says the same. Within that, who reviews what is for the user and the Director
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

# A subscription: the backend that uses it, and what its host sets for every command that the Director runs.
HOSTS = {
    "claude": (claude_isolated, "CLAUDECODE"),
    "codex": (codex_isolated, "CODEX_THREAD_ID"),
    "antigravity": (antigravity_isolated, "ANTIGRAVITY_AGENT"),
}
API = ("VMA_CRITIC_URL", "VMA_CRITIC_MODEL", "VMA_CRITIC_API_KEY")
KEPT = ".local/models.json"
MODELS = command("models", "studio models")


class SelectionError(RuntimeError):
    """The user has something to decide first. Nothing was sent to anybody."""


def env(name):
    return os.getenv(name, "").strip()


def load_env(folder=PROJECT):
    """The user's own settings and keys, from .env in the folder of works. What the environment has already counts more."""
    path = folder / ".env"
    if not path.is_file():
        return
    try:
        from dotenv import dotenv_values
    except ImportError:  # a Python from before this was needed
        raise SelectionError(f"读 .env 要用 python-dotenv，这个 Python 里还没有。先运行 {sys.executable} -m pip install python-dotenv") from None
    try:
        values = dotenv_values(path, interpolate=False, encoding="utf-8-sig")  # Notepad may put a mark in front
    except UnicodeDecodeError:  # PowerShell's > writes UTF-16
        raise SelectionError(f"{path} 要存成 UTF-8，现在的编码读不了。") from None
    if env(API[0]):  # these belong together: a key must never go to another address
        values = {name: value for name, value in values.items() if name not in API}
    for name, value in values.items():
        if value:
            os.environ.setdefault(name, value)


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
    marks = [name for name, (_, mark) in HOSTS.items() if env(mark)]
    return marks[0] if len(marks) == 1 else ""


@dataclass(frozen=True)
class Choice:
    backend: str
    model: str = ""
    url: str = ""
    key: str = field(default="", repr=False)

    @property
    def spec(self):
        """As the user would write it."""
        name = self.backend.removesuffix("_isolated")
        return f"{name}:{self.model}" if self.model else name

    @property
    def service(self):
        """Who receives the films. This is what the user agrees to."""
        if self.backend == "api":
            return f"api@{self.url}"
        return ":".join(self.spec.split(":")[:2 if self.backend == "langchain" else 1])

    def record(self, actual=None):
        """For our own files. The Critic is never told who it is."""
        return {"asked": self.spec, "service": self.service, "model": actual or self.model or None}


def _model(name):
    if name and (name.startswith("sk-") or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._:/+\[\]-]{0,199}", name)):
        raise SelectionError("这不像一个模型名。这里只写模型名，密钥写在 .env 里。")
    return name


def _url(address):
    """It is shown to the user and recorded, so nothing secret may be part of it."""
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
    if name in HOSTS:
        return Choice(f"{name}_isolated", _model(model or env(f"VMA_CRITIC_{name.upper()}_MODEL")))
    if name == "api":
        url, model = env(API[0]), model or env(API[1])
        if not url or not model:
            raise SelectionError(f"还没有接上自己的 API，缺少 {API[0]} 或 {API[1]}。运行 {MODELS} api，它会备好 .env，请用户填上地址、模型名和密钥。")
        return Choice("api", _model(model), _url(url), env(API[2]))
    if name == "langchain" and ":" in model.strip(":"):
        return Choice("langchain", _model(model))
    raise SelectionError(f"不认识“{spec}”。可以写 auto、off、claude、codex、antigravity、api 或 langchain:提供方:模型。前面几家后面可以加 :模型名。")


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
        named = {**{f"{name}_isolated": name for name in HOSTS}, "api": "api", "langchain": f"langchain:{env(API[1])}"}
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
        raise SelectionError(f"没有认出这个 Agent 自带的独立审片。创作不受影响，要审片就得另选一家。\n{choices()}")
    if not choice.key and choice.service not in {own and own.service, *data.get("allowed", [])}:
        raise SelectionError(
            f"用户还没有同意让 {choice.service} 看这个文件夹里的片子，先停在这里。它会收到送审的画面和声音、评语和讨论，用的是它那边的额度。\n"
            f"请先告诉用户。同意的话，运行 {MODELS} allow {choice.service.partition('@')[0]}，再重来一次。")
    return choice


def programs():
    """Each subscription, with what keeps it from starting here or None. Whether it is signed in and has quota left shows only in use."""
    state = {}
    for name, (backend, _) in HOSTS.items():
        try:
            backend.settings()
        except RuntimeError as exc:
            state[name] = str(exc)
        else:
            state[name] = None
    return state


def explain(error):
    """What the Agent reads when a review or a turn did not come about."""
    return f"{error}\n{choices()}" if isinstance(error, NoAnswer) else str(error)


def choices():
    """What the user can pick from, for the Agent to pass on. The picking is theirs."""
    here = "、".join(name for name, trouble in programs().items() if not trouble)
    return ("请把这几条告诉用户，由用户选，不会自动换成别家：\n"
            f"- 用已有的订阅：{f'这台电脑上装了 {here}，登录和额度没有核实' if here else '这台电脑上没有找到 claude、codex 或 agy'}\n"
            f"- 用自己的视觉模型 API：运行 {MODELS} api，它会备好 .env，地址和密钥由用户自己填\n"
            f"- 暂时不做独立审片：运行 {MODELS} off")
