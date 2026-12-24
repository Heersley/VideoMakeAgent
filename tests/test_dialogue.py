"""The talk after a first review, with models that only say what they are given to say."""

import contextlib
import importlib.util
import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import patch

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from langchain_core.language_models.fake_chat_models import (
        FakeMessagesListChatModel,
    )
    from langchain_core.messages import AIMessage
    from PIL import ImageFont
    from pydantic import Field

    from critic import dialogue, worker
    from critic.dialogue import DIALOGUE, discuss, history, open_discussion, read_review
    from critic.harness import ROLE
    from experiments.critic_005.run import render
    from experiments.critic_007.run import TASK, screen
    from tools import locate
    from tools.text_review import sha256

    class Observer(FakeMessagesListChatModel):
        seen: list = Field(default_factory=list)

        def bind_tools(self, tools, **kwargs):
            raise AssertionError("Native provider tools must stay unbound")

        def _generate(self, messages, **kwargs):
            self.seen.append(messages)
            return super()._generate(messages, **kwargs)


def rows(messages):
    return [json.loads(b["text"]) for b in messages[-1].content[:-1] if b["type"] == "text"]


def says(*texts):
    return Observer(responses=[AIMessage(content=text) for text in texts])


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class DialogueTest(unittest.TestCase):
    def setUp(self):
        local = Path(".local/tmp")
        local.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=local)
        self.addCleanup(tmp.cleanup)
        self.batch = Path(tmp.name).resolve()
        self.session = self.batch / "discussion"
        self.trial = self.batch / "trial"
        self.video = self.batch / "media/clip.mp4"
        self.drawn = self.video.with_name("drawn.json")
        render(self.video.parent, False, ImageFont.load_default(size=32))

    def first_review(self):
        model = says('{"final":"independent finding"}')
        screen(self.batch, self.video, self.drawn, model=model)
        self.assertEqual([m.type for m in model.seen[0]], ["system", "human"])
        self.assertTrue(model.seen[0][0].content.startswith(ROLE))
        packet = rows(model.seen[0])
        self.assertEqual(packet[-1]["content"], [TASK, "作品编号 A，时长 3.0 秒。"])
        self.assertEqual(len(model.seen), 1)
        self.assertEqual(history(self.session), [])

    def test_the_critic_is_told_whom_the_film_is_for_only_if_the_user_said_so(self):
        model = says('{"final":"finding"}')
        screen(self.batch, self.video, self.drawn, model=model, audience="信息学竞赛选手")
        packet = rows(model.seen[0])
        self.assertEqual(
            packet[-1]["content"], [TASK, "用户说明，作品面向信息学竞赛选手。", "作品编号 A，时长 3.0 秒。"]
        )

    def test_nobody_answers_before_the_first_review_is_complete(self):
        with self.assertRaises(ValueError):
            read_review(self.session)
        with self.assertRaises(ValueError):
            discuss(self.session, "before")
        self.assertFalse(self.session.exists())
        self.first_review()
        with self.assertRaises(FileExistsError):
            open_discussion(self.session, self.video, self.drawn)

    def test_question_answer_and_new_budget(self):
        self.first_review()
        before = {p: sha256(p) for p in self.trial.rglob("*") if p.is_file()}
        model = says('{"action":"inspect_frame","args":{"film":"A","second":1}}', '{"question":"which audience?"}')
        result = discuss(self.session, "explain", model=model, limit=1)
        self.assertEqual(result["kind"], "question")
        self.assertTrue(model.seen[0][0].content.startswith(DIALOGUE))
        messages = rows(model.seen[0])
        self.assertEqual(messages[-2]["content"], ["independent finding"])
        other = says('{"action":"find_screen_text","args":{"film":"A","query":"%"}}', '{"final":"answer"}')
        result = discuss(self.session, "beginners", model=other, limit=1)
        self.assertEqual(result, {"id": 2, "kind": "reply", "critic": "answer"})
        self.assertEqual(sum(b["type"] == "image_url" for b in other.seen[0][-1].content), 1)
        request = rows(other.seen[0])
        self.assertEqual(request[-2]["content"], ["which audience?"])
        self.assertEqual(request[-1]["content"], ["beginners"])
        output = rows(other.seen[-1])[-1]
        self.assertEqual(json.loads(output["content"][0])["total"], 1)
        self.assertEqual([m["director"] for m in history(self.session)], ["explain", "beginners"])
        self.assertEqual(before, {p: sha256(p) for p in self.trial.rglob("*") if p.is_file()})
        discuss(self.session, "anything else?", model=says('{"pass":true}'))
        self.assertEqual(
            (self.session / "讨论.md").read_text(encoding="utf-8"),
            "# 首评后的讨论\n\n"
            "## 第 1 轮\n\n**Director**：explain\n\n**Critic**：which audience?\n\n"
            "## 第 2 轮\n\n**Director**：beginners\n\n**Critic**：answer\n\n"
            "## 第 3 轮\n\n**Director**：anything else?\n\n**Critic**：（没有发消息）\n",
        )

    def test_a_failed_turn_is_not_written_down(self):
        self.first_review()
        with self.assertRaises(ValueError):
            discuss(self.session, " ", model=says())
        with self.assertRaises(ValueError):
            discuss(self.session, "failed", model=says(""))
        self.assertEqual(history(self.session), [])
        model = says('{"final":"ok"}')
        self.assertEqual(discuss(self.session, "retry", model=model)["id"], 1)
        self.assertNotIn("failed", str(model.seen[0]))

    def test_the_film_and_the_review_can_be_moved(self):
        self.first_review()
        home = self.batch / "Film/12.24/title"
        home.parent.mkdir(parents=True)
        self.video.parent.rename(home)
        review = self.batch / "12.24/title"
        review.mkdir(parents=True)
        self.trial.rename(review / "trial")
        self.session.rename(review / "discussion")
        self.assertEqual(read_review(review / "discussion"), "independent finding")
        with patch.object(locate, "PROJECT", self.batch), patch.object(dialogue, "PROJECT", self.batch):
            self.assertEqual(discuss(review / "discussion", "next", model=says('{"final":"still here"}'))["critic"], "still here")

    def test_reviews_of_earlier_versions_and_other_machines_stay_readable(self):
        """They kept absolute paths, one more column, hashes under other names and, at first, no settings."""
        self.first_review()
        home = self.batch / "Film/12.14/title"
        home.parent.mkdir(parents=True)
        self.video.parent.rename(home)
        with closing(sqlite3.connect(self.session / "dialogue.sqlite")) as db:
            mark = json.loads(db.execute("SELECT hashes FROM review").fetchone()[0])["video"]
        result = json.loads((self.trial / "result.json").read_bytes())
        (self.trial / "result.json").write_text(json.dumps({k: result[k] for k in ("actions", "final")}), encoding="utf-8")
        for n, old in enumerate((PureWindowsPath("E:/old/v1"), PurePosixPath("/home/me/old/v1"))):
            video, drawn = str(old / "clip.mp4"), str(old / "drawn.json")
            for m, hashes in enumerate(({"video": mark, "raw.md": "x"}, {video: mark, drawn: "x"})):
                with self.subTest(video=video, hashes=list(hashes)):
                    folder = self.batch / f"old{n}{m}" / "discussion"
                    shutil.copytree(self.session, folder)
                    shutil.copytree(self.trial, folder.parent / "trial")
                    with closing(sqlite3.connect(folder / "dialogue.sqlite")) as db, db:
                        db.execute("DROP TABLE review")
                        db.execute("CREATE TABLE review(trial TEXT, video TEXT, drawn TEXT, hashes TEXT)")
                        db.execute("INSERT INTO review VALUES (?,?,?,?)", ("gone", video, drawn, json.dumps(hashes)))
                    self.assertEqual(read_review(folder), "independent finding")
                    with patch.object(locate, "PROJECT", self.batch), patch.object(dialogue, "PROJECT", self.batch):
                        self.assertEqual(discuss(folder, "next", model=says('{"final":"yes"}'))["critic"], "yes")

    def test_the_verdict_outlives_its_film(self):
        self.first_review()
        self.video.unlink()
        self.assertEqual(read_review(self.session), "independent finding")
        with self.assertRaises(FileNotFoundError):
            discuss(self.session, "after", model=says())
        self.assertEqual(history(self.session), [])

    def test_the_director_reads_the_verdict_and_what_it_was_compared_with(self):
        self.first_review()
        result = json.loads((self.trial / "result.json").read_bytes())
        result["actions"] = [
            {"name": "search_reference", "args": {"query": "水面"}},
            {"name": "inspect_clip", "args": {"film": "R3", "start": 1, "end": 2.5}},
            {"name": "inspect_clip", "args": {"film": "A", "start": 0, "end": 1}},
        ]
        (self.trial / "result.json").write_text(json.dumps(result), encoding="utf-8")
        with patch("sys.argv", ["dialogue", str(self.session), "--review"]), contextlib.redirect_stdout(io.StringIO()) as out:
            dialogue.main()
        self.assertEqual(
            json.loads(out.getvalue()),
            {"review": "independent finding", "references": {"seen": {"R3": ["1–2.5 秒"]}, "searched": ["水面"]}},
        )

    def test_a_turn_written_down_before_a_crash_is_not_lost(self):
        self.first_review()

        def dies(writes):
            def spawn(folder, generation):
                if writes:
                    discuss(folder, "question", model=says('{"final":"answer"}'))
                return SimpleNamespace(poll=lambda: 1)

            return patch.object(worker, "_spawn", spawn)

        with patch.object(worker, "signature", return_value="one"):
            with dies(True):
                self.assertEqual(worker.exchange(self.session, "question", 1), {"id": 1, "kind": "reply", "critic": "answer"})
            with dies(False), self.assertRaisesRegex(RuntimeError, "send it again"):
                worker.exchange(self.session, "question", 1)
        self.assertEqual(len(history(self.session)), 1)
