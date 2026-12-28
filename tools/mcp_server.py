# /// script
# requires-python = ">=3.12"
# dependencies = ["mcp>=2.4,<3", "numpy", "onnxruntime"]
# ///
"""The Director's senses as tools, for every agent host that speaks MCP: search the library, look at a film, listen to one.

    uv run --script tools/mcp_server.py

Claude Code starts it from .mcp.json and Codex from .codex/config.toml, with that same command. uv reads the lines at the top, fetches
the packages once and keeps them apart, so nothing is added to the Critic's Python or to anyone else's.

The work is done by creative_library and tools/listen.py. The descriptions below are what the model reads, so how to use a tool is said
there and not in AGENTS.md. A new ability goes into one of these tools if it fits there; each tool costs room in every conversation.

- They only read. What the user has to agree to, `creative_library note`, stays a command, because the host's window hangs on it.
- They see files of this project and nothing else.
- The independent Critic does not get them: it is started outside the project, with settings of its own.
- listen_audio measures first. The optional captioner runs separately through gpu_run or Windows with WSL2.
"""

import json
import os
import shutil
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Annotated

if __name__ == "__main__":
    sys.path[0] = str(Path(__file__).resolve().parents[1])  # the project, where the imports below start, instead of tools/

from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from creative_library import films, look
from tools.locate import PROJECT, command, record

server = MCPServer("videomakeagent", instructions=(
    "视频导演（Director）的三样感知工具，都只读：search_library 查以前的片子、镜头、用户的偏好和经验，view_film 看任意一段画面，"
    "listen_audio 听声音。要不要用、何时用、结果怎么用，都由你决定。往创作库里写用命令 "
    f"`{command('library', 'creative_library')}`，其中 note 要用户本人同意。"))
READS = ToolAnnotations(read_only_hint=True, open_world_hint=False)
Film = Annotated[int | str, Field(description="创作库里的片号，例如 12；或项目里文件的路径，例如 Film/12.23/样片_V1/sample.mp4")]
Span = Annotated[str | None, Field(description="起-止，例如 1:41-1:52，也可以写秒数 101-112。不给就是从头到尾")]


@contextmanager
def library(film=None):
    """What went wrong is told to the model, so that it can call again and get it right. A film given by its path needs no library."""
    try:
        with nullcontext() if film and not str(film).isdigit() else films.library() as db:
            yield db
    except (ValueError, OSError, RuntimeError) as error:
        raise ToolError(str(error)) from None


@server.tool(annotations=READS, structured_output=False)
def search_library(
    query: Annotated[str, Field(description="描述想找的内容，几个词用空格隔开。也可以用 #编号 读记录的全文，一次可以给几个")],
    film: Annotated[int | None, Field(ge=1, description="只研究某部片时给片号，省略则跨作品查找")] = None,
) -> str:
    """在创作库里找：我们的片子和外部参考里有哪些镜头、画面上出现过什么字，用户说过哪些偏好和反馈，以前做片子学到了什么。

    先列字面命中，再列意思相近的。跨片查时每种做法只列一处，〔〕里是它的名字，后面是用过几处、几部片，搜这个名字就列出全部。
    每部片的第一个镜头标着“开场”，最后一个标着“结尾”，搜这两个词就能看全各片怎么开头、怎么收尾。指定片号时只看这一部，按相关性排。
    反例按记录编号互查。返回片号、片名、起止时间和说明，看画面用 view_film。
    意思相近的不一定合适，说明里也只写有什么、不写好不好，好在哪里要自己看。
    """
    if not (words := query.split()):
        raise ToolError("Say what to look for")
    with library() as db:
        return look.search(films.ROOT, db, words, film=film)


@server.tool(annotations=READS)
def view_film(
    film: Film, span: Span = None,
    frames: Annotated[int | None, Field(ge=1, le=48, description="取几帧，默认 12。越少每帧越大：1 是一张大图，适合看构图和细节；多取几帧看动作和节奏")] = None,
) -> list:
    """看一部影片，或其中任意一段，直接返回画面。创作库里的片子和项目里的任何影片文件都能看，包括刚渲好的样片。

    给 span，就从这一段里均匀取若干帧拼成一张图，标着时刻。不给，就看全片，创作库里的片子还会列出哪一段有什么。
    """
    with library(film) as db:
        picture, text = look.view(films.ROOT, db, film, span, frames)
    return [text, Image(path=picture)]


@server.tool(annotations=READS, structured_output=False)
def listen_audio(
    film: Film, span: Span = None,
    piece: Annotated[float, Field(ge=3, le=60, description="每几秒说一次")] = 30,
) -> str:
    """听影片、样片或音频文件里的声音。你自己听不到，用它替你听。

    马上返回每一小段的响度、峰值和断音。想知道乐器、情绪、起伏和杂音，返回里有接着请显卡上的小模型听的参数。
    模型只说听到了什么，不评好坏，会漏掉音乐后面的鸟声、水声，也说不出快慢。
    """
    from tools import listen  # Keep NumPy off the MCP startup path.

    with library(film) as db:
        path, seconds, _ = look.chosen(db, film)
        start, stop = look.part(span, seconds)
        measured = [listen.facts(*one[:2], one[2]) for one in listen.pieces(listen.sound(path, start, stop), start, piece)]
    if not (PROJECT / "tools/listen.py").is_file():  # the captioner runs in a container that sees this folder only
        return "\n".join([*measured, "这里只有量到的，没有听感。"])
    args = ["tools/listen.py", record(path), *([f"{start:g}-{stop:g}"] if span else []), "--piece", f"{piece:g}"]
    if os.name == "nt" and (listen.KIT / "bin/llama-server").is_file() and shutil.which("wsl.exe"):
        argv = json.dumps(["uv", "run", "--with", "numpy", "python", *args], ensure_ascii=False)
        return "\n".join([*measured, "要描述听感，可在项目根目录按以下参数启动本机显卡听音（需要 WSL2）：", argv])
    call = json.dumps({"runner": "python", "args": args, "wait_seconds": 50, "timeout_seconds": 1200}, ensure_ascii=False)
    return "\n".join([*measured, "", f"要知道听起来像什么，用 gpu_run 接着跑，没跑完就用 gpu_job 等：\n{call}\n没有 gpu_run 这个工具时，这里只有上面量到的。"])


if __name__ == "__main__":
    server.run()
