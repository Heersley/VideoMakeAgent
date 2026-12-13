"""Offline tests. The fake model exercises the real LangChain loop without network calls."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from langchain.agents.middleware.tool_call_limit import ToolCallLimitExceededError
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from PIL import ImageFont

    from critic.harness import frame_blocks, review
    from experiments.critic_005.run import render

    class RecordedModel(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            if {t.name for t in tools} != {"find_screen_text", "inspect_frame"}:
                raise AssertionError("unexpected tools")
            return self


@unittest.skipUnless(HAS_CHAIN, "install critic/requirements.txt for harness tests")
class HarnessTest(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".local"
        root.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.video = self.folder / "a/clip.mp4"
        self.drawn = self.folder / "a/drawn.json"
        render(self.video.parent, False, ImageFont.load_default(size=32))

    def test_calls_and_image_return(self):
        model = RecordedModel(responses=[
            AIMessage(content="", tool_calls=[dict(name="find_screen_text", args={"query": "%"}, id="1")]),
            AIMessage(content="", tool_calls=[dict(name="inspect_frame", args={"second": 1.5}, id="2")]),
            AIMessage(content="complete")])
        messages = review(model, self.video, self.drawn, "check", [0.1, 2.9])
        self.assertEqual([m.type for m in messages], ["human", "ai", "tool", "ai", "tool", "ai"])
        self.assertEqual(json.loads(messages[2].content)["matches"][0]["start"], 0.5)
        self.assertEqual(messages[4].content[-1]["type"], "image_url")
        self.assertEqual(messages[-1].content, "complete")

    def test_same_draws_different_visibility(self):
        b = self.folder / "b"
        render(b, True, ImageFont.load_default(size=32))
        self.assertEqual(json.loads(self.drawn.read_bytes())["cues"],
                         json.loads((b / "drawn.json").read_bytes())["cues"])
        for t in (0.1, 2.9):
            self.assertEqual(frame_blocks(self.video, t), frame_blocks(b / "clip.mp4", t))
        self.assertNotEqual(frame_blocks(self.video, 1.5), frame_blocks(b / "clip.mp4", 1.5))

    def test_out_of_bounds(self):
        for t in (-1, 3, float("nan")):
            with self.assertRaises(ValueError):
                frame_blocks(self.video, t)

    def test_budget(self):
        model = RecordedModel(responses=[
            AIMessage(content="", tool_calls=[dict(name="find_screen_text", args={"query": "%"}, id=i)])
            for i in ("1", "2")])
        with self.assertRaises(ToolCallLimitExceededError):
            review(model, self.video, self.drawn, "check", [0.1], limit=1)
