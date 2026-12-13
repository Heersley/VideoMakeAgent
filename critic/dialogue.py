"""Post-review conversation. Each invocation runs in the independent Critic process."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing, redirect_stdout
from pathlib import Path

from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    messages_from_dict,
    messages_to_dict,
)

from critic.harness import ROLE, run_turn
from critic.screening import Film, media_tools
from experiments.critic_005.cli_model import CliModel
from tools.render_text import make_screen_lookup
from tools.text_review import sha256

DIALOGUE = ROLE + (
    "首次独立评审已经封存。现在与 Director 讨论，后续 human 消息来自 Director。"
    "可以直接回答或向 Director 提问，也可以保留异议或修正判断。作品 A 仍是首评原片。"
)


class DialogueModel(CliModel):
    def protocol(self, remaining):
        return (
            "禁止调用宿主工具、访问文件或委派。只返回一行 JSON。"
            '回复 {"final":"回复内容"}，向 Director 提问 {"question":"问题"}，'
            '或调用 {"action":"动作名","args":{参数名:参数值}}。'
            f"本轮剩余动作上限 {remaining}。\n"
        )

    def parse_answer(self, answer, schemas):
        if set(answer) == {"question"}:
            question = answer["question"]
            if isinstance(question, str) and question.strip():
                return AIMessage(content=question, additional_kwargs={"question": True})
            raise ValueError("Empty question")
        return super().parse_answer(answer, schemas)


def _materials(trial, video, drawn):
    files = [trial / name for name in ("messages.json", "raw.md", "result.json")]
    return {str(p.resolve()): sha256(p) for p in [*files, video, drawn]}


def _load_review(trial):
    messages = messages_from_dict(json.loads((trial / "messages.json").read_bytes()))
    result = json.loads((trial / "result.json").read_bytes())
    raw = (trial / "raw.md").read_bytes().decode("utf8")
    calls = [call for m in messages for call in getattr(m, "tool_calls", [])]
    if not (
        messages
        and messages[0].type == "human"
        and all(m.type in ("ai", "tool") for m in messages[1:])
        and messages[-1].type == "ai"
        and not messages[-1].tool_calls
        and raw.strip()
        and raw == messages[-1].content == result["final"]
        and calls == result["actions"]
        and [c["id"] for c in calls] == [m.tool_call_id for m in messages if m.type == "tool"]
    ):
        raise ValueError("Incomplete or inconsistent independent review")
    return messages


def seal(folder, trial, video, drawn):
    """Bind a completed screening once. Nothing is written inside the trial."""
    trial, video, drawn = (Path(p).resolve() for p in (trial, video, drawn))
    hashes = _materials(trial, video, drawn)
    _load_review(trial)
    make_screen_lookup(drawn, video=video)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    with closing(sqlite3.connect(folder / "dialogue.sqlite")) as db, db:
        db.execute("CREATE TABLE review(trial TEXT, video TEXT, drawn TEXT, hashes TEXT)")
        db.execute(
            "INSERT INTO review VALUES (?,?,?,?)",
            (str(trial), str(video), str(drawn), json.dumps(hashes)),
        )
        db.execute("""CREATE TABLE turns (
            id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
            director TEXT, kind TEXT, critic TEXT, messages TEXT)""")


def _connect(folder):
    path = (Path(folder) / "dialogue.sqlite").resolve()
    if not path.is_file():
        raise ValueError("No sealed independent review")
    return sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=1)


def history(folder):
    """Only the exchange, without image payloads, file paths or model internals."""
    with closing(_connect(folder)) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(r)
            for r in db.execute("SELECT id,created,director,kind,critic FROM turns ORDER BY id")
        ]


def discuss(folder, message, *, model=None, limit=5):
    """One Director turn, ending with a Critic reply or a question for the next turn."""
    if not message.strip():
        raise ValueError("Empty Director message")
    with closing(_connect(folder)) as db, db:
        # Serialize writers, including inference. A failed run commits no partial turn.
        db.execute("BEGIN IMMEDIATE")
        t, v, d, hashes = db.execute("SELECT * FROM review").fetchone()
        trial, video, drawn = map(Path, (t, v, d))
        if _materials(trial, video, drawn) != json.loads(hashes):
            raise ValueError("Review or media changed")
        prior = _load_review(trial)
        for (saved,) in db.execute("SELECT messages FROM turns ORDER BY id"):
            prior.extend(messages_from_dict(json.loads(saved)))
        film = Film(video, make_screen_lookup(drawn, video=video))
        if model is None:
            model = DialogueModel(work=Path(folder).resolve() / "calls", action_budget=limit)
        state = run_turn(
            model,
            [*prior, HumanMessage(content=message)],
            media_tools({"A": film}),
            limit=limit,
            role=DIALOGUE,
        )
        if _materials(trial, video, drawn) != json.loads(hashes):
            raise ValueError("Review or media changed during discussion")
        turn = state[len(prior) :]
        if not turn:
            raise ValueError("Missing discussion turn")
        last = turn[-1]
        if (
            turn[0].type != "human"
            or last.type != "ai"
            or last.tool_calls
            or not isinstance(last.content, str)
            or not last.content.strip()
        ):
            raise ValueError("Incomplete discussion turn")
        kind = "question" if last.additional_kwargs.get("question") else "reply"
        row = db.execute(
            "INSERT INTO turns(director,kind,critic,messages) VALUES (?,?,?,?)",
            (message, kind, last.content, json.dumps(messages_to_dict(turn), ensure_ascii=False)),
        )
        return {"id": row.lastrowid, "kind": kind, "critic": last.content}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--say")
    choice.add_argument("--history", action="store_true")
    args = parser.parse_args()
    # CLI adapter progress belongs on stderr. Keep stdout parseable by the Director.
    with redirect_stdout(sys.stderr):
        result = history(args.folder) if args.history else discuss(args.folder, args.say)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
