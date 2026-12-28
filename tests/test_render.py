"""Rendering in parallel chunks, on tiny made-up films. No real film is touched."""

import argparse
import json
import multiprocessing
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from tools import render as chunked
from tools.locate import media_tool
from tools.text_review import sha256

FFMPEG = media_tool("ffmpeg")
FFPROBE = media_tool("ffprobe")
FPS, WIDTH, HEIGHT = 10, 64, 36


class Bars:
    """Three seconds whose colour follows the frame; a word shows during the second second."""

    def __init__(self, trace, width):
        self.trace, self.pixels = trace, width * (width * 9 // 16)

    def render(self, t):
        n = round(t * FPS)
        if 1.0 <= t < 2.0:
            self.trace.draw(lambda text: None, "第二秒", kind="label")
        return bytes((n * 7 % 256, 255 - n * 7 % 256, n * 3 % 256, 255)) * self.pixels


class Slow(Bars):
    def render(self, t):
        time.sleep(0.1)
        return super().render(t)


class Broken(Bars):
    def render(self, t):
        if t >= 1.5:
            raise ValueError("cannot draw 1.5 s")
        return super().render(t)


class Short(Bars):
    def render(self, t):
        return b"\0" * 10


def quiet(*args):
    pass


def streams(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-count_packets", "-show_entries", "stream=codec_type,nb_read_packets",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    return {s["codec_type"]: s for s in json.loads(out)["streams"]}


def frames_md5(path):
    return subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v", "-f", "framemd5", "-"],
                          capture_output=True, text=True, check=True).stdout


class PlanningTest(unittest.TestCase):
    def test_a_path_starts_only_if_the_reserve_stays_free(self):
        gb = chunked.GB
        self.assertTrue(chunked.room_for_another(4 * gb, 1 * gb, [1 * gb], 1 * gb))
        # the running path may still grow by 0.8 GB, so a new one would eat into the reserve
        self.assertFalse(chunked.room_for_another(2.5 * gb, 1 * gb, [0.2 * gb], 1 * gb))

    def test_paths_follow_cores_and_memory(self):
        gb = chunked.GB
        self.assertEqual(chunked.paths_for_cores(10, 2.8), 3)
        self.assertEqual(chunked.paths_for_cores(10, 1.3), 7)
        self.assertEqual(chunked.paths_for_cores(2, 4.0), 1)
        self.assertEqual(chunked.paths_for_cores(10, None), 10)
        self.assertEqual(chunked.paths_for_memory(4.2 * gb, 0.75 * gb, 1.06 * gb), 3)
        self.assertEqual(chunked.paths_for_memory(0.5 * gb, 0.75 * gb, 1 * gb), 1)

    def test_chunks_lie_on_one_grid(self):
        self.assertEqual(chunked.chunk_spans(0, 1000, 240), [(0, 240), (240, 480), (480, 720), (720, 960), (960, 1000)])
        self.assertEqual(chunked.chunk_spans(7080, 7320, 240), [(7080, 7200), (7200, 7320)])
        self.assertEqual(chunked.chunk_spans(480, 960, 240), [(480, 720), (720, 960)])

    @unittest.skipUnless(sys.platform.startswith("linux") or os.name == "nt", "needs /proc or Windows process counters")
    def test_memory_and_cpu_are_read_here(self):
        free, total = chunked.memory()
        self.assertGreater(free, 0)
        self.assertGreaterEqual(total, free)
        self.assertGreater(chunked.footprint(os.getpid()), 0)
        self.assertGreater(chunked.cpu_seconds(os.getpid()), 0)
        self.assertEqual(chunked.footprint(0), 0)


@unittest.skipUnless(shutil.which(FFMPEG) and shutil.which(FFPROBE), "requires FFmpeg")
class RenderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "work"
        warm = patch.multiple(chunked, WARM_FRAMES=1, WARM_SECONDS=0.0)
        warm.start()
        self.addCleanup(warm.stop)

    def render(self, film=Bars, folder="v1", **options):
        options.setdefault("work", self.work)
        options.setdefault("chunk_seconds", 1.0)
        options.setdefault("say", quiet)
        return chunked.render(film, self.root / folder, duration=3.0, width=WIDTH, height=HEIGHT, fps=FPS, name="bars",
                              **options)

    def test_chunks_join_into_one_film_with_its_sound_and_text(self):
        sound = self.root / "sound.wav"
        with wave.open(str(sound), "wb") as track:
            track.setnchannels(2)
            track.setsampwidth(2)
            track.setframerate(48000)
            track.writeframes(b"\0" * 4 * 48000 * 3)
        result = self.render(sound=sound)
        video = self.root / "v1/bars.mp4"
        found = streams(video)
        self.assertEqual(found["video"]["nb_read_packets"], "30")
        self.assertIn("audio", found)
        cues = json.loads((self.root / "v1/drawn.json").read_text(encoding="utf-8"))["cues"]
        self.assertEqual([(c["text"], c["start_frame"], c["end_frame"]) for c in cues], [("第二秒", 10, 20)])
        record = json.loads((self.root / "v1/render.json").read_text(encoding="utf-8"))
        self.assertEqual((record["frames"], record["chunks"]["count"], record["chunks"]["drawn"]), (30, 3, 3))
        self.assertEqual(record["sha256"], {"bars.mp4": sha256(video)})
        ready = json.loads((self.work / "status.json").read_text(encoding="utf-8"))["ready"]
        self.assertEqual([r["file"] for r in ready], ["000000-000010.mp4", "000010-000020.mp4", "000020-000030.mp4"])
        self.assertEqual(ready[1]["from"], 1.0)
        self.assertEqual((result["drawn"], result["reused"]), (3, 0))
        self.assertFalse((self.work / "lock.json").exists())

    def test_several_paths_share_the_work(self):
        plenty = (8 * chunked.GB, 16 * chunked.GB)
        with patch.object(chunked, "memory", return_value=plenty), patch.object(chunked, "cores", return_value=4):
            result = self.render(Slow, chunk_seconds=0.5)
        self.assertGreaterEqual(result["paths"], 2)
        self.assertEqual(streams(self.root / "v1/bars.mp4")["video"]["nb_read_packets"], "30")
        cues = json.loads((self.root / "v1/drawn.json").read_text(encoding="utf-8"))["cues"]
        self.assertEqual([(c["start_frame"], c["end_frame"]) for c in cues], [(10, 20)])

    def test_a_path_stops_at_once_when_memory_runs_out(self):
        def crowded():  # plenty of memory until three paths run
            return (0.1 if len(multiprocessing.active_children()) >= 3 else 8) * chunked.GB, 16 * chunked.GB

        said = []
        with patch.object(chunked, "memory", side_effect=crowded), patch.object(chunked, "cores", return_value=4):
            result = self.render(Slow, chunk_seconds=0.5, say=said.append)
        self.assertGreaterEqual(result["paths"], 3)
        self.assertTrue(any("stops now" in line for line in said), said)
        self.assertEqual(streams(self.root / "v1/bars.mp4")["video"]["nb_read_packets"], "30")
        self.assertEqual(multiprocessing.active_children(), [])

    def test_an_interrupted_render_draws_only_what_is_missing(self):
        self.render(folder="v1")
        (self.work / "000010-000020.mp4").unlink()
        with (self.work / "000020-000030.mp4").open("r+b") as half_written:
            half_written.truncate(100)
        result = self.render(folder="v2")
        self.assertEqual((result["drawn"], result["reused"]), (2, 1))
        self.assertEqual(frames_md5(self.root / "v1/bars.mp4"), frames_md5(self.root / "v2/bars.mp4"))

    def test_chunks_of_older_code_are_drawn_again_unless_kept(self):
        self.render(folder="v1")
        with patch.object(chunked, "code_version", return_value="changed"):
            self.assertEqual(self.render(folder="v2")["drawn"], 3)
        result = self.render(folder="v3", keep_old=True, redo=[(1.0, 1.5)])
        self.assertEqual(result["drawn"], 1)
        self.assertEqual(result["older_code"], ["000000-000010", "000020-000030"])
        record = json.loads((self.root / "v3/render.json").read_text(encoding="utf-8"))
        self.assertEqual(record["chunks"]["older_code"], ["000000-000010", "000020-000030"])

    def test_a_span_shares_chunks_with_the_whole_film(self):
        self.render(folder="v1")
        result = self.render(folder="part", span=(0.5, 2.5))
        self.assertEqual((result["drawn"], result["reused"]), (2, 1))
        self.assertEqual(streams(self.root / "part/bars.mp4")["video"]["nb_read_packets"], "20")
        cues = json.loads((self.root / "part/drawn.json").read_text(encoding="utf-8"))["cues"]
        self.assertEqual([(c["start_frame"], c["end_frame"]) for c in cues], [(5, 15)])

    def test_an_error_in_the_film_stops_every_path(self):
        with self.assertRaisesRegex(RuntimeError, "cannot draw 1.5 s"):
            self.render(Broken)
        self.assertEqual(multiprocessing.active_children(), [])
        self.assertFalse((self.root / "v1/bars.mp4").exists())
        self.assertEqual(list(self.work.glob("*.part")), [])
        self.assertFalse((self.work / "lock.json").exists())

    def test_a_frame_of_the_wrong_size_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "returned 10 bytes"):
            self.render(Short)

    def test_a_version_folder_is_never_written_over(self):
        (self.root / "v1").mkdir()
        (self.root / "v1/bars.mp4").write_bytes(b"old")
        with self.assertRaises(FileExistsError):
            self.render()
        self.assertEqual((self.root / "v1/bars.mp4").read_bytes(), b"old")
        self.assertFalse(self.work.exists())

    def test_a_work_folder_in_use_is_left_alone(self):
        self.work.mkdir()
        lock = self.work / "lock.json"
        lock.write_text(json.dumps({"pid": os.getpid(), "host": platform.node()}), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "in use by another render"):
            self.render()
        if sys.platform.startswith("linux"):
            gone = subprocess.Popen([sys.executable, "-c", "pass"])
            gone.wait()
            lock.write_text(json.dumps({"pid": gone.pid, "host": platform.node()}), encoding="utf-8")
            self.assertEqual(self.render()["drawn"], 3)  # the lock of a render that is gone is taken over
            self.assertFalse(lock.exists())

    def test_clean_leaves_no_chunks(self):
        self.render(clean=True)
        self.assertTrue((self.root / "v1/bars.mp4").exists())
        self.assertFalse(self.work.exists())

    def test_a_film_script_needs_only_a_few_lines(self):
        def sound(folder):
            path = folder / "sound.wav"
            with wave.open(str(path), "wb") as track:
                track.setnchannels(1)
                track.setsampwidth(2)
                track.setframerate(48000)
                track.writeframes(b"\0" * 2 * 48000 * 3)
            return path

        parser = argparse.ArgumentParser()
        chunked.add_arguments(parser, {"tiny": (WIDTH, HEIGHT, FPS, 30)})
        said = []
        with patch.object(chunked, "_say", side_effect=said.append):
            chunked.run(parser.parse_args([str(self.root / "v1"), "--work", str(self.work)]), Bars, duration=3.0,
                        name="bars", sizes={"tiny": (WIDTH, HEIGHT, FPS, 30)}, sound=sound, info=lambda: {"fonts": {}})
            chunked.run(parser.parse_args([str(self.root / "v2"), "--estimate"]), Bars, duration=3.0, name="bars",
                        sizes={"tiny": (WIDTH, HEIGHT, FPS, 30)}, sound=sound)
        self.assertEqual(set(streams(self.root / "v1/bars.mp4")), {"video", "audio"})
        self.assertEqual(json.loads((self.root / "v1/render.json").read_text(encoding="utf-8"))["fonts"], {})
        self.assertTrue(any("30 frames at 10 fps" in line for line in said))
        self.assertFalse((self.root / "v2").exists())

    def test_an_estimate_writes_nothing(self):
        guess = chunked.estimate(Bars, duration=3.0, width=WIDTH, height=HEIGHT, fps=FPS, chunk_seconds=1.0,
                                 samples=3, sample_seconds=0.5, say=quiet)
        self.assertEqual((guess["frames"], guess["chunks"], len(guess["samples"])), (30, 3, 3))
        self.assertGreater(guess["seconds"], 0)
        self.assertIn("30 frames at 10 fps in 3 chunks", chunked.describe(guess))
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
