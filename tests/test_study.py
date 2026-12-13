from collections import Counter
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/critic_002_004"))
import study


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
