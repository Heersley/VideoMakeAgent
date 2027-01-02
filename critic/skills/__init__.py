"""Two core methods and a short menu of questions the Critic can explore."""

from pathlib import Path
from typing import Literal, get_args

import yaml


def _load(name):
    path = Path(__file__).parent / name / "SKILL.md"
    _, header, body = path.read_text(encoding="utf-8").split("---", 2)
    meta = yaml.safe_load(header)
    if meta["name"] != name or not body.strip():
        raise ValueError(f"Invalid Critic skill: {name}")
    return meta["description"], body.strip()


CORE = {name: _load(name)[1] for name in ("review-film", "review-concept")}
WithoutAudio = Literal["review-story", "review-explanation", "review-visual", "review-rhythm"]
WithAudio = Literal[WithoutAudio, "review-sound"]
SPECIALTIES = {name: _load(name) for name in get_args(WithAudio)}


def skill_tool(playback):
    names = WithAudio if playback and playback.audio else WithoutAudio

    def read_skill(name: names) -> str:
        return SPECIALTIES[name][1]

    read_skill.__doc__ = "按需展开审片方法，本场保留全文。\n" + "\n".join(
        f"{name}  {SPECIALTIES[name][0]}" for name in get_args(names)
    )
    return read_skill
