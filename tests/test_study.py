from collections import Counter
from pathlib import Path
import sys
import unittest
import os
import json
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/critic_002_004"))
import study
import windows
import audit_trials


class TrialDesign(unittest.TestCase):
    def test_balance(self):
        for seed in (42, 43):
            trials = list(study.schedule(seed))
            self.assertEqual(trials, list(study.schedule(seed)))
            self.assertEqual(len(trials), 40)
            for t in study.CONDITIONS:
                self.assertEqual(Counter((x["rep"], x["reverse"]) for x in trials if x["key"] == t),
                                 Counter((r, b) for r in (1, 2) for b in (True, False)))

    def test_wording(self):
        baseline = study.prompt("A")
        self.assertEqual(baseline.replace("抖音", ""), study.prompt("3B"))
        for key, question in study.QUESTIONS.items():
            self.assertEqual(study.prompt(key), baseline.replace(study.QUESTIONS["A"], question))
        for key in ("4B", "4C", "4D"):
            self.assertEqual(study.prompt(key), baseline)
        for label in ("并列", "各有优劣", "证据不足"):
            self.assertIn(label, baseline)

    def test_no_prior_feedback(self):
        for key in study.CONDITIONS:
            for clue in ("第一版", "第二版", "重做", "认可", "生长的尺度", "MakeVideo"):
                self.assertNotIn(clue, study.prompt(key))

    def test_sampling(self):
        for reverse in (True, False):
            b = windows.selection(reverse, True)
            c = windows.selection(reverse, False)
            self.assertEqual(sorted(map(len, b.values())), [23, 56])
            for label, frames in b.items():
                self.assertTrue(all(y-x == 90 for x, y in zip(frames, frames[1:])))
                self.assertEqual(len(c[label]), 24)
        self.assertEqual(windows.selection(True, False)["C2"], windows.selection(False, False)["C1"])

    def test_bounded_requests(self):
        self.assertEqual(windows.request("C1 -\nC2 -", False), {})
        self.assertEqual(windows.request("C1 164\nC2 64", True)["C1"][-1], 5030)
        for text in ("C1 -1 C2 5", "C1 65 C2 0", "C1 0 C2 165", "C1 1 C2 4 read.txt"):
            with self.assertRaises(ValueError):
                windows.request(text, False)

    @unittest.skipUnless(os.getenv("VMA_STUDY"), "set VMA_STUDY to verify a completed batch")
    def test_local_batch(self):
        batch = Path(os.environ["VMA_STUDY"]).resolve()
        rows = audit_trials.audit(batch)
        self.assertEqual(len(rows), 40)
        self.assertEqual(sum("selection" in row for row in rows), 4)
        if batch.name == "dec130020004":
            snapshot = json.loads((study.HERE / "results.json").read_bytes())
            self.assertEqual(rows, snapshot)

    def test_bad_order_rejected(self):
        study.DATA.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=study.DATA) as tmp:
            root = Path(tmp).resolve()
            packet = root / "packet"
            packet.mkdir()
            pages = []
            for name in ("one.jpg", "two.jpg"):
                path = packet / name
                path.write_text(name)
                pages.append(dict(name=name, sha=study.digest(path)))
            study.save(root / "attachments.json", pages)
            with self.assertRaisesRegex(ValueError, "inspect"):
                audit_trials.check_call(root, [p["sha"] for p in reversed(pages)], "", set())
