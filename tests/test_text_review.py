import json
from pathlib import Path
import tempfile
import unittest

from tools.text_review import assess, legacy_subtitles, markdown, report, validate


class TextReview(unittest.TestCase):
    def test_literal_subtitles_only(self):
        # Importing or executing this source would fail.
        body = ("raise RuntimeError()\n"
                "text('title', 10, 20)\n"
                "sub(t, [(3, 4, 'later')])\n"
                "sub(t, [(1, 2, 'earlier')])")
        self.assertEqual([c["text"] for c in validate(legacy_subtitles(body))], ["earlier", "later"])
        with self.assertRaises(ValueError):
            legacy_subtitles("sub(t, make_lines())")

    def test_text_match_preserves_numbers_and_symbols(self):
        self.assertEqual(assess("名义年利率是 100%。", ["名义年利率是100％"]), "matched")
        for actual in ([], ["10%"], ["100"], ["-100%"], ["1.00%"]):
            self.assertEqual(assess("100%", actual), "review")
        self.assertEqual(assess("x²", ["x2"]), "review")

    def test_invalid_timing(self):
        for a, b in [(-1, 1), (3, 3), (4, 3), (0, float("inf")), (False, 3)]:
            with self.assertRaises(ValueError):
                validate([dict(start=a, end=b, text="line")])
        with self.assertRaises(ValueError):
            validate([])

    def test_script_alone_does_not_confirm_render(self):
        root = Path(__file__).resolve().parents[1] / ".local/tmp"
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            source = Path(tmp) / "timeline.json"
            source.write_text(json.dumps([dict(start=0, end=3, text="hello", kind="narration")]))
            data = report(source)
            self.assertIsNone(data["video_sha256"])
            self.assertEqual(data["cues"][0]["status"], "unchecked")
            self.assertIn("未核实", markdown(data))
            self.assertIn("旁白稿", markdown(data))
