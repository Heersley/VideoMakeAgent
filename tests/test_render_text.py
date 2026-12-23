import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from tools.render_text import RenderText, make_lookup, make_screen_lookup
from tools.text_review import report


class RenderTextTest(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".local/tmp"
        root.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(tmp.cleanup)
        self.script = Path(tmp.name) / "script.json"
        self.log = self.script.with_name("drawn.json")
        self.script.write_text(json.dumps([
            dict(start=0, end=1, text="本金 1 元", private="private review"),
            dict(start=0, end=1, kind="narration", text="本金 1 元"),
        ]), encoding="utf8")

    def test_script_only_and_clean_output(self):
        find = make_lookup(self.script)
        self.assertEqual(len(find("本金")["script"]), 2)
        self.assertNotIn("drawn", find("本金"))
        self.assertNotIn("private", str(find("本金")))
        self.assertEqual(find("private"), {"script": []})
        with self.assertRaises(ValueError):
            find("   ")

    def test_tracks_actual_text_and_gaps(self):
        record = RenderText(self.script, 4)
        for frame in range(5):
            active = record.frame(frame)
            self.assertEqual(len(active), int(frame < 4))
            for cue in active:
                record.draw(lambda text: frame != 2, cue["text"], kind=cue["kind"])
            record.draw(lambda text: None, f"读数 {frame}")
        record.save(self.log)
        find = make_lookup(self.script, self.log)
        self.assertEqual([(c["start"], c["end"]) for c in find("本金")["drawn"]],
                         [(0, 0.5), (0.75, 1)])
        self.assertEqual(len(find("读数")["drawn"]), 5)
        self.assertEqual(find("读数")["script"], [])
        self.assertEqual(report(self.log)["scope"], "draw_calls")
        with self.assertRaises(FileExistsError):
            record.save(self.log)

    def test_rejects_mixed_versions(self):
        record = RenderText(self.script, 30)
        record.frame(0)
        video = self.script.with_name("video")
        video.write_bytes(b"first")
        record.save(self.log, video=video)
        self.assertEqual(make_lookup(self.script, self.log, video=video)("本金")["drawn"], [])
        video.write_bytes(b"second")
        with self.assertRaises(ValueError):
            make_lookup(self.script, self.log, video=video)
        with self.assertRaises(ValueError):
            report(self.log, video=video)
        self.script.write_text(self.script.read_text() + " ")
        with self.assertRaises(ValueError):
            make_lookup(self.script, self.log)

    def test_invalid_draw_or_order(self):
        record = RenderText(self.script, 30)
        with self.assertRaises(ValueError):
            record.frame(1)
        with self.assertRaises(ValueError):
            record.draw(print, "bad")
        record.frame(0)
        with self.assertRaises(ValueError):
            record.draw(print, "bad", kind="narration")

    def test_screen_only_without_script(self):
        log = RenderText(fps=30)
        self.assertEqual(log.frame(0), [])
        log.draw(lambda _: None, "利率 100%")
        video = self.script.with_name("clip")
        video.write_bytes(b"one")
        log.save(self.log, video=video)
        data = json.loads(self.log.read_bytes())
        data["cues"][0]["note"] = "private"
        data["cues"].append(dict(kind="narration", start=0, end=1, text="利率旁白"))
        self.log.write_text(json.dumps(data))
        lookup = make_screen_lookup(self.log, video=video)
        result = lookup("利率")
        self.assertEqual(result["total"], 1)
        self.assertEqual(set(result["matches"][0]), {"start", "end", "text", "kind"})
        self.assertEqual(lookup("旁白")["total"], 0)
        video.write_bytes(b"two")
        with self.assertRaises(ValueError):
            make_screen_lookup(self.log, video=video)

    @unittest.skipUnless(importlib.util.find_spec("langchain_core"), "optional LangChain Core")
    def test_tool_only_exposes_query(self):
        from langchain_core.tools import tool
        find = make_lookup(self.script)
        wrapped = tool(find)
        self.assertEqual(list(wrapped.args), ["query"])
        self.assertEqual(wrapped.invoke({"query": "本金"}), find("本金"))
