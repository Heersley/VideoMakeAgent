import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/critic_001"))
import prepare
import review
import audit


class CriticTest(unittest.TestCase):
    def test_counterbalance(self):
        for seed in range(32):
            runs = prepare.schedule(seed)
            self.assertEqual(runs, prepare.schedule(seed))
            self.assertCountEqual(runs, [(g, o) for g in "AB" for o in ([0, 1], [1, 0])])

    def test_observation_budget(self):
        for frames in (2040, 5040):
            indices = prepare.samples(frames, 3)
            self.assertEqual(len(set(indices)), 36)
            self.assertEqual(indices, sorted(indices))
            self.assertLessEqual(abs(indices[0] - (frames-1-indices[-1])), 1)

    def test_remux_guard(self):
        streams = [dict(codec_type=t, duration=10, disposition={"attached_pic": 0})
                   for t in ("video", "audio")]
        info = dict(chapters=[], format={}, streams=streams)
        prepare.verify(info, info)
        for corrupted in (dict(info, chapters=[1]), dict(info, streams=streams[:1]),
                          dict(info, format={"tags": {"title": "leak"}}),
                          dict(info, streams=[streams[0], dict(streams[1], duration=11)])):
            with self.assertRaises(ValueError):
                prepare.verify(info, corrupted)

    def test_input_allowlist(self):
        prepare.DATA.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=prepare.DATA) as tmp:
            packet = Path(tmp).resolve()
            task = packet / "task.txt"
            task.write_bytes((prepare.HERE / task.name).read_bytes())
            images = []
            for i in range(6):
                path = packet / f"{i:016x}.jpg"
                path.write_bytes(b"test")
                images.append([path.name, prepare.digest(path)])
            run = dict(prompt_sha256=prepare.digest(task), group="A", movies={}, images=images)
            self.assertEqual(len(review.inputs(packet, run)[0]), 6)
            (packet / "answer.txt").touch()
            with self.assertRaises(ValueError):
                review.inputs(packet, run)
            (packet / "answer.txt").unlink()
            path.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                review.inputs(packet, run)

    def test_isolation_flags(self):
        args = review.command(Path("packet"), [Path("anon.jpg")])
        for flag in ("memories", "view_image", "shell_tool", "unified_exec"):
            self.assertEqual(args[args.index(flag)-1], "--disable")
        self.assertIn("--ephemeral", args)
        self.assertIn("--ignore-user-config", args)
        self.assertIn('permissions.review.filesystem={":root"="none",":project_roots"="read"}', args)

    def test_no_review_without_probe(self):
        with self.assertRaisesRegex(ValueError, "probe"):
            review.review(prepare.DATA / "missing")

    def test_completed_reviews_if_supplied(self):
        import os
        if not os.getenv("VMA_BATCH") or not (Path(os.environ["VMA_BATCH"]) / "results").exists():
            self.skipTest("no completed experiment supplied")
        rows = audit.audit(Path(os.environ["VMA_BATCH"]).resolve())
        self.assertEqual(len(rows), 4)
        self.assertEqual(len({r["raw_sha256"] for r in rows}), 4)

    def test_real_batch_if_supplied(self):
        import os
        if not os.getenv("VMA_BATCH"):
            self.skipTest("set VMA_BATCH to audit local media")
        batch = Path(os.environ["VMA_BATCH"]).resolve()
        data = json.loads((batch / "private/manifest.json").read_bytes())
        self.assertEqual(len(data["runs"]), 4)
        for rid, run in data["runs"].items():
            packet = batch / "packets" / rid
            review.inputs(packet, run)
            for label, filename in run["movies"].items():
                media = packet / filename
                src = data["sources"][run["mapping"][label]]
                self.assertEqual(prepare.digest(media), src["sha256"])
                prepare.verify(prepare.probe(src["source"]), prepare.probe(media))
