"""Exercise the actual review and post-review graphs with offline models."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from langchain_core.language_models.fake_chat_models import (
        FakeMessagesListChatModel,
    )
    from langchain_core.messages import AIMessage
    from PIL import ImageFont
    from pydantic import Field

    from critic.dialogue import (
        DIALOGUE,
        discuss,
        history,
        read_review,
        seal,
    )
    from critic.harness import ROLE
    from experiments.critic_005.run import render
    from experiments.critic_007.run import TASK, screen
    from tools.text_review import sha256

    class Observer(FakeMessagesListChatModel):
        seen: list = Field(default_factory=list)

        def bind_tools(self, tools, **kwargs):
            assert {t.name for t in tools} == {"inspect_clip", "inspect_frame", "find_screen_text"}
            return self

        def _generate(self, messages, **kwargs):
            self.seen.append(messages)
            return super()._generate(messages, **kwargs)


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class DialogueTest(unittest.TestCase):
    def setUp(self):
        local = Path(".local")
        local.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=local)
        self.addCleanup(tmp.cleanup)
        self.batch = Path(tmp.name)
        self.session = self.batch / "discussion"
        self.trial = self.batch / "trial"
        self.video = self.batch / "media/clip.mp4"
        self.drawn = self.video.with_name("drawn.json")
        render(self.video.parent, False, ImageFont.load_default(size=32))

    def first_review(self):
        model = Observer(responses=[AIMessage(content='{"final":"independent finding"}')])
        screen(self.batch, self.video, self.drawn, model=model)
        self.assertEqual([m.type for m in model.seen[0]], ["system", "human"])
        self.assertTrue(model.seen[0][0].content.startswith(ROLE))
        packet = json.loads(model.seen[0][1].content[0]["text"])
        self.assertEqual(packet["history"][-1]["content"], [TASK, "作品编号 A，时长 3.0 秒。"])
        self.assertEqual(len(model.seen), 1)
        self.assertFalse((self.trial / "overview.json").exists())
        self.assertEqual(history(self.session), [])

    def test_gate_and_tamper(self):
        with self.assertRaises(ValueError):
            read_review(self.session)
        with self.assertRaises(ValueError):
            discuss(self.session, "before")
        self.assertFalse(self.session.exists())
        self.first_review()
        with self.assertRaises(FileExistsError):
            seal(self.session, self.trial, self.video, self.drawn)
        for path in [
            self.video,
            self.drawn,
            self.trial / "raw.md",
            self.trial / "messages.json",
            self.trial / "result.json",
        ]:
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            with self.assertRaisesRegex(ValueError, "changed"):
                read_review(self.session)
            with self.assertRaisesRegex(ValueError, "changed"):
                discuss(self.session, "after", model=Observer(responses=[]))
            path.write_bytes(original)
        self.assertEqual(history(self.session), [])

    def test_question_answer_and_new_budget(self):
        self.first_review()
        before = {p: sha256(p) for p in self.trial.rglob("*") if p.is_file()}
        model = Observer(
            responses=[
                AIMessage(content='{"action":"inspect_frame","args":{"film":"A","second":1}}'),
                AIMessage(content='{"question":"which audience?"}'),
            ]
        )
        result = discuss(self.session, "explain", model=model, limit=1)
        self.assertEqual(result["kind"], "question")
        self.assertTrue(model.seen[0][0].content.startswith(DIALOGUE))
        messages = json.loads(model.seen[0][-1].content[0]["text"])["history"]
        self.assertEqual(messages[-2]["content"], ["independent finding"])
        other = Observer(
            responses=[
                AIMessage(content='{"action":"find_screen_text","args":{"film":"A","query":"%"}}'),
                AIMessage(content='{"final":"answer"}'),
            ]
        )
        result = discuss(self.session, "beginners", model=other, limit=1)
        self.assertEqual(result, {"id": 2, "kind": "reply", "critic": "answer"})
        self.assertEqual(other.seen[0][-1].content[-1]["type"], "image_url")
        request = json.loads(other.seen[0][-1].content[0]["text"])
        self.assertEqual(request["history"][-2]["content"], ["which audience?"])
        self.assertEqual(request["history"][-1]["content"], ["beginners"])
        output = json.loads(other.seen[-1][-1].content[0]["text"])["history"][-1]
        self.assertEqual(json.loads(output["content"][0])["total"], 1)
        self.assertEqual([m["director"] for m in history(self.session)], ["explain", "beginners"])
        self.assertEqual(before, {p: sha256(p) for p in self.trial.rglob("*") if p.is_file()})

    def test_failed_turn_rolls_back(self):
        self.first_review()
        with self.assertRaises(ValueError):
            discuss(self.session, " ", model=Observer(responses=[]))
        with self.assertRaises(ValueError):
            discuss(self.session, "failed", model=Observer(responses=[AIMessage(content="")]))
        self.assertEqual(history(self.session), [])
        model = Observer(responses=[AIMessage(content='{"final":"ok"}')])
        self.assertEqual(discuss(self.session, "retry", model=model)["id"], 1)
        self.assertNotIn("failed", str(model.seen[0]))

    def test_reject_inconsistent_verdict(self):
        self.first_review()
        (self.trial / "raw.md").write_text("different")
        with self.assertRaises(ValueError):
            seal(self.batch / "other", self.trial, self.video, self.drawn)
        self.assertFalse((self.batch / "other").exists())
