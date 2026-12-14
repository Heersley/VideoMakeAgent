"""Post-review conversation. Each invocation runs in the independent Critic process."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    messages_from_dict,
    messages_to_dict,
)
from langchain_core.tools import tool
from langchain_core.utils.function_calling import convert_to_openai_tool

from creative_library.access import load_snapshot
from critic.harness import DEFAULT_ACTION_BUDGET, ROLE, run_turn
from critic.inference import InferenceModel
from critic.references import screening_tools
from critic.screening import Film
from tools.render_text import make_screen_lookup
from tools.text_review import sha256

DIALOGUE = ROLE + (
    "首次独立评审已经封存。现在与 Director 讨论，后续 human 消息来自 Director。"
    "可以自主发起话题、回答、提问、保留异议或不发消息。作品 A 仍是首评原片。"
)
INVITATION = "Director 已开放讨论，是否发消息和讨论什么由你决定。"


@tool(return_direct=True)
def message_director(message: str) -> AIMessage:
    """向本次讨论的 Director 发送一条文字消息并结束本轮。可主动补充意见或提问。"""
    if not message.strip():
        raise ValueError("Empty Critic message")
    # Delivery happens only when the sealed materials have been checked again
    # and the caller commits the complete turn. Never invoke a host agent here.
    return AIMessage(content=message, additional_kwargs={"communication": "message_director"})


CONTACT = convert_to_openai_tool(message_director)["function"]


class DialogueModel(InferenceModel):
    def available_actions(self, role, observations):
        if role != DIALOGUE:
            raise ValueError("Communication is unavailable in independent reviews")
        # A terminal choice, independent of the observation budget.
        return [*observations, CONTACT]

    def protocol(self, remaining):
        return (
            "只返回一行 JSON。"
            '调用 {"action":"动作名","args":{参数名:参数值}}。'
            '用 message_director 发消息，或用 {"pass":true} 不发消息结束本轮。'
            f"本轮剩余观察动作上限 {remaining}。\n"
        )

    def parse_answer(self, answer, schemas):
        if isinstance(answer, dict) and set(answer) == {"pass"} and answer["pass"] is True:
            return AIMessage(content="", additional_kwargs={"communication": "pass"})
        if isinstance(answer, dict) and answer.get("action") == "message_director":
            args = answer.get("args")
            if (
                CONTACT not in schemas
                or set(answer) != {"action", "args"}
                or not isinstance(args, dict)
                or set(args) != {"message"}
                or not isinstance(args["message"], str)
            ):
                raise ValueError("Invalid or unavailable message_director")
            return message_director.invoke(args)
        # Legacy clients may still return question or final.
        if isinstance(answer, dict) and set(answer) == {"question"}:
            question = answer["question"]
            if isinstance(question, str) and question.strip():
                return AIMessage(content=question, additional_kwargs={"question": True})
            raise ValueError("Empty question")
        return super().parse_answer(answer, schemas)


def _materials(trial, video, drawn):
    files = [trial / name for name in ("messages.json", "raw.md", "result.json")]
    hashes = {str(p.resolve()): sha256(p) for p in [*files, video, drawn]}
    snapshot = json.loads((trial / "result.json").read_bytes()).get("references_sha256")
    if snapshot is not None:
        hashes["references_sha256"] = snapshot
    load_snapshot(trial, hashes[str(video.resolve())], snapshot)
    return hashes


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


def _connect(folder, *, readonly=False):
    path = (Path(folder) / "dialogue.sqlite").resolve()
    if not path.is_file():
        raise ValueError("No sealed independent review")
    mode = "ro" if readonly else "rw"
    return sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=1)


def history(folder):
    """Only the exchange, without image payloads, file paths or model internals."""
    with closing(_connect(folder, readonly=True)) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(r)
            for r in db.execute("SELECT id,created,director,kind,critic FROM turns ORDER BY id")
        ]


def _verified_review(db):
    t, v, d, saved = db.execute("SELECT * FROM review").fetchone()
    trial, video, drawn = map(Path, (t, v, d))
    hashes = json.loads(saved)
    if _materials(trial, video, drawn) != hashes:
        raise ValueError("Review or media changed")
    return trial, video, drawn, hashes, _load_review(trial)


def read_review(folder):
    """Read the sealed verdict without starting a turn or invoking a model."""
    with closing(_connect(folder, readonly=True)) as db:
        *_, messages = _verified_review(db)
        return messages[-1].content


def message_critic(folder, message, *, model=None, limit=DEFAULT_ACTION_BUDGET):
    """Open one optional exchange with the Critic of this sealed review."""
    if not isinstance(message, str) or not message.strip():
        raise ValueError("Empty Director message")
    with closing(_connect(folder)) as db, db:
        # Serialize writers, including inference. A failed run commits no partial turn.
        db.execute("BEGIN IMMEDIATE")
        trial, video, drawn, hashes, prior = _verified_review(db)
        for (saved,) in db.execute("SELECT messages FROM turns ORDER BY id"):
            prior.extend(messages_from_dict(json.loads(saved)))
        film = Film(video, make_screen_lookup(drawn, video=video))
        if model is None:
            model = DialogueModel(work=Path(folder).resolve() / "calls", action_budget=limit)
        state = run_turn(
            model,
            [*prior, HumanMessage(content=message)],
            screening_tools(film, trial, hashes[str(video)], hashes.get("references_sha256")),
            limit=limit,
            role=DIALOGUE,
        )
        if _materials(trial, video, drawn) != hashes:
            raise ValueError("Review or media changed during discussion")
        turn = state[len(prior) :]
        if not turn:
            raise ValueError("Missing discussion turn")
        last = turn[-1]
        communication = last.additional_kwargs.get("communication")
        if (
            turn[0].type != "human"
            or last.type != "ai"
            or last.tool_calls
            or not isinstance(last.content, str)
            or (communication == "pass" and last.content != "")
            or (communication != "pass" and not last.content.strip())
        ):
            raise ValueError("Incomplete discussion turn")
        kind = "question" if last.additional_kwargs.get("question") else "reply"
        if communication == "message_director":
            kind = "message"
        elif communication == "pass":
            kind = "pass"
        row = db.execute(
            "INSERT INTO turns(director,kind,critic,messages) VALUES (?,?,?,?)",
            (message, kind, last.content, json.dumps(messages_to_dict(turn), ensure_ascii=False)),
        )
        return {"id": row.lastrowid, "kind": kind, "critic": last.content}


discuss = message_critic  # Existing Python callers.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--review", action="store_true", help="read only the sealed first review")
    choice.add_argument(
        "--message-critic", "--say", metavar="TEXT", help="send one Director message"
    )
    choice.add_argument(
        "--invite", action="store_true", help="let the Critic choose a topic or pass"
    )
    choice.add_argument("--history", action="store_true")
    args = parser.parse_args()
    if args.review:
        result = {"review": read_review(args.folder)}
    elif args.history:
        result = history(args.folder)
    else:
        result = message_critic(args.folder, INVITATION if args.invite else args.message_critic)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
