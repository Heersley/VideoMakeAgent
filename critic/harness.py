"""The LangChain loop belongs to the independent Critic only."""

import base64
import math
from contextlib import nullcontext
from pathlib import Path
from weakref import WeakKeyDictionary

import cv2
from langchain.agents import create_agent
from langchain.agents.middleware import ToolCallLimitMiddleware
from langchain_core.messages import HumanMessage

from critic.protocol import DEFAULT_ACTION_BUDGET, OBSERVATIONS, ROLE
from critic.skills import SPECIALTIES, skill_tool
from tools.render_text import make_screen_lookup

_media = WeakKeyDictionary()


def _register_media(*functions):
    """Register only internal factory outputs, never caller-supplied tool names."""
    for fn in functions:
        if fn.__name__ not in OBSERVATIONS:
            raise ValueError("Unknown observation tool")
        _media[fn] = fn.__name__
    return list(functions)


def frame_blocks(video, second, *, max_edge=1280):
    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened() or fps <= 0 or count <= 0:
            raise ValueError("Video unavailable")
        if not math.isfinite(second) or not 0 <= second < count / fps:
            raise ValueError("Time outside video")
        index = min(count - 1, int(second * fps))
        cap.set(cv2.CAP_PROP_POS_FRAMES, index)
        ok, image = cap.read()
        if not ok or abs(cap.get(cv2.CAP_PROP_POS_FRAMES) - index - 1) > 0.5:
            raise ValueError("Frame unavailable")
        if max(image.shape[:2]) > max_edge:
            scale = max_edge / max(image.shape[:2])
            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        ok, jpg = cv2.imencode(".jpg", image)
        if not ok:
            raise ValueError("Frame encoding failed")
        url = "data:image/jpeg;base64," + base64.b64encode(jpg).decode("ascii")
        return [
            {"type": "text", "text": f"{index / fps:.4f} 秒，全长 {count / fps:.4f} 秒"},
            {"type": "image_url", "image_url": {"url": url, "sample_seconds": [index / fps]}},
        ]
    finally:
        cap.release()


def review(model, video, drawn, task, overview, *, limit=DEFAULT_ACTION_BUDGET, role=ROLE):
    """Use fresh in-memory graph state per review. No production files in messages."""
    video = Path(video)
    find_screen_text = make_screen_lookup(drawn)

    def inspect_frame(second: float) -> list:
        """查看本片指定秒数的一张解码画面。传入非负秒数，须小于片长。"""
        try:
            return frame_blocks(video, second)
        except ValueError:
            return [{"type": "text", "text": "无法读取该帧，请核对秒数。"}]

    content = [{"type": "text", "text": task}]
    for second in overview:
        content.extend(frame_blocks(video, second))
    tools = _register_media(find_screen_text, inspect_frame)
    return run_agent(model, content, tools, limit=limit, role=role)


def run_agent(model, content, tools, *, limit=DEFAULT_ACTION_BUDGET, role=ROLE):
    """Start a clean review. The model can return a verdict immediately."""
    return run_turn(model, [HumanMessage(content=content)], tools, limit=limit, role=role)


def run_turn(model, messages, tools, *, limit, role):
    """Run one graph invocation with a new tool budget and explicit message history."""
    tools = list(tools)
    names = set()
    for fn in tools:
        name = getattr(fn, "__name__", None)
        if name not in OBSERVATIONS or name in names or _media.get(fn) != name:
            raise ValueError("Unregistered or duplicate Critic tool")
        names.add(name)
    from critic.inference import InferenceModel

    # Restoring counts as an observation. Bookkeeping and looking at references
    # have their own finite quotas and take nothing away from the film.
    ceiling = limit
    if isinstance(model, InferenceModel) and model.context is not None:
        if model.action_budget != limit:
            raise ValueError("Mismatched observation budget")
        tools = [model.context.archive.capture(model.context.counted(tool)) for tool in tools]
        tools.extend((model.context.tool(), skill_tool(model.context.playback)))
        ceiling += limit + model.references + len(SPECIALTIES)
    graph = create_agent(
        model,
        tools=tools,
        system_prompt=role,
        middleware=[ToolCallLimitMiddleware(run_limit=ceiling, exit_behavior="continue")],
    )
    config = {"recursion_limit": 10 * ceiling + 12}
    # A graph run borrows its transport for the whole observation loop. The
    # discussion runtime may already own a longer-lived transport.
    from langsmith import tracing_context

    with (
        tracing_context(enabled=False),
        model.session() if isinstance(model, InferenceModel) else nullcontext(),
    ):
        return graph.invoke({"messages": messages}, config=config)["messages"]
