import os
import signal
import subprocess
import sys
import unittest
from unittest.mock import patch

import numpy as np

from tools import listen


class Listen(unittest.TestCase):
    def test_windows_sends_the_decoded_span_and_keeps_its_time(self):
        samples = np.array([0.5, 0, -0.25], dtype=np.float32)
        with patch.object(listen.subprocess, "run") as run:
            run.return_value.returncode = 7
            self.assertEqual(listen.in_wsl(samples, "5-20", 15), 7)
            self.assertEqual(run.call_args.args[0][-4:], ["-", "5-20", "--piece", "15"])
            self.assertEqual(run.call_args.kwargs["cwd"], listen.PROJECT)
            np.testing.assert_array_equal(np.frombuffer(run.call_args.kwargs["input"], "<f4"), samples)

    def test_a_full_card_is_named_before_the_model_starts(self):
        with patch.object(listen.subprocess, "run") as run:
            run.return_value.stdout = "1512\n"
            with self.assertRaises(SystemExit) as stop: listen.room()
            self.assertIn("1512 MiB", str(stop.exception))
            run.return_value.stdout = "6441\n"; listen.room()
            run.side_effect = FileNotFoundError; listen.room()                       # no way to ask: let it try

    @unittest.skipIf(os.name == "nt", "limits are a matter of Linux")
    def test_a_crash_leaves_no_file(self):
        crash = [sys.executable, "-c", "import resource, os; print(resource.getrlimit(resource.RLIMIT_CORE), flush=True); os.abort()"]
        done = subprocess.run(crash, preexec_fn=listen.no_dump, capture_output=True, text=True)
        self.assertEqual((done.stdout.strip(), done.returncode), ("(1, 1)", -signal.SIGABRT))

    def test_a_gap_and_the_loudness_are_measured(self):
        t = np.arange(10 * listen.RATE) / listen.RATE; x = 0.1 * np.sin(2 * np.pi * 440 * t); whole = listen.measured(x)
        x[4 * listen.RATE:6 * listen.RATE] = 0; cut = listen.measured(x, start=30)
        self.assertEqual(whole, {"loudness": -23.0, "peak": -20.0, "gaps": []}); self.assertEqual(cut["gaps"], [(34.0, 36.0)]); self.assertLess(cut["loudness"], whole["loudness"])

    def test_silence_is_one_gap_and_not_an_error(self):
        self.assertEqual(listen.measured(np.zeros(3 * listen.RATE))["gaps"], [(0.0, 3.0)])

    def test_the_sound_is_cut_into_pieces_and_nothing_is_lost(self):
        x = np.arange(65 * listen.RATE); cut = lambda length: [(a, b, len(p)) for a, b, p in listen.pieces(x, 10, length)]
        self.assertEqual(cut(30), [(10, 40, 30 * listen.RATE), (40, 70, 30 * listen.RATE), (70, 75, 5 * listen.RATE)])
        self.assertEqual(cut(32), [(10, 42, 32 * listen.RATE), (42, 75, 33 * listen.RATE)]); self.assertEqual(cut(60)[-1], (70, 75, 5 * listen.RATE)); self.assertEqual(len(cut(70)), 1)

    def test_times(self):
        self.assertEqual([listen.seconds(s) for s in ("1:10", "70", "1:01:10.5")], [70, 70, 3670.5]); self.assertEqual([listen.clock(s) for s in (70, 5.25)], ["1:10", "0:05.2"])


if __name__ == "__main__":
    unittest.main()
