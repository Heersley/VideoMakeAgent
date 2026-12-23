"""Offline tests. The fake model exercises the real LangChain loop without network calls."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from PIL import ImageFont

    from critic.harness import ROLE, frame_blocks, review, run_agent
    from critic.screening import Film, legacy_film, media_tools
    from experiments.critic_005.run import render
    from experiments.critic_006.overview import TASK, overview
    from tools.render_text import make_screen_lookup

    class RecordedModel(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            if {t.name for t in tools} != {"find_screen_text", "inspect_frame"}:
                raise AssertionError("unexpected tools")
            return self

    class OpenModel(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            if {t.name for t in tools} != {"find_screen_text", "inspect_frame", "inspect_clip"}:
                raise AssertionError("unexpected tools")
            return self


@unittest.skipUnless(HAS_CHAIN, "install critic/requirements.txt for harness tests")
class HarnessTest(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".local/tmp"
        root.mkdir(parents=True, exist_ok=True)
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

    def test_budget_preserves_evidence_and_allows_verdict(self):
        model = RecordedModel(responses=[
            AIMessage(content="", tool_calls=[dict(name="find_screen_text", args={"query": "%"}, id="1")]),
            AIMessage(content="", tool_calls=[dict(name="inspect_frame", args={"second": 1.5}, id="2")]),
            AIMessage(content="complete")])
        messages = review(model, self.video, self.drawn, "check", [0.1], limit=1)
        self.assertEqual(json.loads(messages[2].content)["total"], 1)
        self.assertEqual(messages[4].tool_call_id, "2")
        self.assertEqual(messages[4].status, "error")
        self.assertIn("limit exceeded", messages[4].content)
        self.assertEqual(messages[-1].content, "complete")

    def test_reviews_do_not_share_history_or_budget(self):
        model = RecordedModel(responses=[
            AIMessage(content="", tool_calls=[dict(name="find_screen_text", args={"query": "%"}, id="1")]),
            AIMessage(content="complete")])
        for task in ("first", "second"):
            messages = review(model, self.video, self.drawn, task, [], limit=1)
            self.assertEqual([m.type for m in messages], ["human", "ai", "tool", "ai"])
            self.assertEqual(messages[0].content[0]["text"], task)
            self.assertEqual(messages[2].status, "success")

    def test_open_review_can_end_immediately(self):
        film = Film(self.video, make_screen_lookup(self.drawn, video=self.video))
        films = {"A": film, "B": film}
        blocks = overview(films)
        self.assertEqual(len(blocks), 7)
        self.assertEqual(blocks[0]["text"], TASK)
        self.assertNotRegex(ROLE + TASK, "利率|补字|遮挡|查询|复看|斜率|树木|第一版|第二版")
        model = OpenModel(responses=[AIMessage(content="complete")])
        messages = run_agent(model, blocks, media_tools(films))
        self.assertEqual([m.type for m in messages], ["human", "ai"])

    def test_clip_tool_and_boundaries(self):
        tools = media_tools({"A": Film(self.video, make_screen_lookup(self.drawn, video=self.video))})
        model = OpenModel(responses=[
            AIMessage(content="", tool_calls=[dict(name="inspect_clip",
                      args={"film": "A", "start": 0, "end": 3}, id="1")]),
            AIMessage(content="complete")])
        messages = run_agent(model, [{"type": "text", "text": TASK}], tools)
        frames = messages[2].content
        self.assertEqual(sum(p["type"] == "image_url" for p in frames), 6)
        self.assertIn("2.5000", frames[-2]["text"])
        frame, clip, search = tools
        for end in (0, 3.01, float("nan"), float("inf")):
            self.assertEqual([b["type"] for b in clip("A", 0, end)], ["text"])
        self.assertEqual(len(frame("../clip.mp4", 1)), 1)
        self.assertIn("error", search("B", "%"))
        self.assertEqual(search("A", "%")["total"], 1)

    def test_legacy_lookup_filters_and_rejects_stale_video(self):
        index = self.folder / "ocr.json"
        data = {"video_sha256": json.loads(self.drawn.read_bytes())["video_sha256"],
                "samples": [{"second": 1.5, "lines": ["速 度", "other"], "notes": "hidden"}]}
        index.write_text(json.dumps(data))
        film = legacy_film(self.video, index)
        search = media_tools({"A": film})[-1]
        self.assertEqual(search("A", "速度")["matches"], [{"second": 1.5, "text": "速 度"}])
        self.assertIn("error", search("A", " "))
        data["video_sha256"] = "wrong"
        index.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            legacy_film(self.video, index)
