"""Slimming a finished work on a small made-up film. No real film is touched."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import slim
from tools.locate import media_tool
from tools.text_review import sha256

FFMPEG = media_tool("ffmpeg")


def has_encoder():
    if not shutil.which(FFMPEG):
        return False
    listed = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True, check=False).stdout
    return "libx265" in listed


@unittest.skipUnless(has_encoder(), "requires FFmpeg with libx265")
class SlimTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.record = self.project / "films/demo/versions.json"
        self.record.parent.mkdir(parents=True)
        manifest = {"reviews": [{"batch": ".local/x", "reviewed": "v1"}]}
        for key, hue in (("v1", 0), ("v2", 90)):
            folder = self.project / f"Film/{key}"
            folder.mkdir(parents=True)
            subprocess.run([
                FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=2560x1440:rate=12:duration=1",
                "-f", "lavfi", "-i", "sine=duration=1", "-vf", f"hue=h={hue}", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-c:a", "aac", str(folder / "demo.mp4"),
            ], check=True)
            for name in ("sound.wav", "drawn.json", "说明.md"):
                (folder / name).write_text(f"{key} {name}", encoding="utf-8")
            names = ("demo.mp4", "sound.wav", "drawn.json")
            manifest[key] = {"folder": f"Film/{key}", "sha256": {n: sha256(folder / n) for n in names}}
        self.record.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    def files(self):
        return {p.relative_to(self.project).as_posix(): sha256(p) for p in self.project.rglob("*") if p.is_file()}

    def slim(self, worth=1):
        return slim.slim("demo", "v2", project=self.project, worth=worth, say=lambda *a, **k: None)

    def test_old_version_becomes_a_copy_and_the_final_is_untouched(self):
        before = self.files()
        self.slim()
        after = self.files()
        changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
        self.assertEqual(changed, {"Film/v1/demo.mp4", "Film/v1/sound.wav", "Film/v1/demo_1080p.mp4", "films/demo/versions.json"})
        record = json.loads(self.record.read_text(encoding="utf-8"))
        note = record["v1"]["slimmed"]
        self.assertEqual(note["removed"], ["demo.mp4", "sound.wav"])
        self.assertEqual(note["copies"], {"demo_1080p.mp4": after["Film/v1/demo_1080p.mp4"]})
        self.assertEqual(record["v1"]["sha256"]["demo.mp4"], before["Film/v1/demo.mp4"])  # the original stays on record
        self.assertNotIn("slimmed", record["v2"])
        (frames, rate, track), size = slim._facts(self.project / "Film/v1/demo_1080p.mp4")
        self.assertEqual((frames, rate, size), ("12", "12/1", (1920, 1080)))
        self.assertEqual(track, slim._facts(self.project / "Film/v2/demo.mp4")[0][2])
        self.assertEqual(self.slim(), 0)
        self.assertEqual(self.files(), after)

    def test_the_sound_file_goes_too_when_only_the_film_is_registered(self):
        record = json.loads(self.record.read_text(encoding="utf-8"))
        for key in ("v1", "v2"):
            record[key]["sha256"] = {"demo.mp4": record[key]["sha256"]["demo.mp4"]}
        self.record.write_text(json.dumps(record), encoding="utf-8")
        self.slim()
        self.assertFalse((self.project / "Film/v1/sound.wav").exists())
        self.assertTrue((self.project / "Film/v2/sound.wav").exists())
        self.assertEqual(self.slim(), 0)

    def test_interrupted_before_deletion_is_finished_by_the_next_run(self):
        with patch.object(slim, "_clear", return_value=0):
            self.slim()
        self.assertTrue((self.project / "Film/v1/demo.mp4").exists())
        self.slim()
        self.assertFalse((self.project / "Film/v1/demo.mp4").exists())
        self.assertFalse((self.project / "Film/v1/sound.wav").exists())

    def test_nothing_is_deleted_when_anything_is_wrong(self):
        film = self.project / "Film/v1/demo.mp4"
        other = self.project / "Film/v2/demo.mp4"

        def short(original, copy):
            subprocess.run([FFMPEG, "-v", "error", "-i", str(original), "-t", "0.5", "-c", "copy", str(copy)], check=True)

        def another(original, copy):
            subprocess.run([FFMPEG, "-v", "error", "-i", str(other), "-vf", "negate", "-c:a", "copy", str(copy)], check=True)

        before = self.files()
        for wrong in (short, another):
            with self.subTest(wrong.__name__), patch.object(slim, "encode", wrong), self.assertRaises(ValueError):
                self.slim()
            self.assertEqual(self.files(), before)
        film.write_bytes(film.read_bytes() + b" ")  # rendered again and not registered
        before = self.files()
        with self.assertRaisesRegex(ValueError, "Original changed"):
            self.slim()
        self.assertEqual(self.files(), before)

    def test_small_films_and_unknown_versions(self):
        before = self.files()
        self.assertEqual(self.slim(worth=slim.WORTH), 0)
        with self.assertRaisesRegex(ValueError, "Known: v1, v2"):
            slim.slim("demo", "v3", project=self.project, worth=1)
        self.assertEqual(self.files(), before)


if __name__ == "__main__":
    unittest.main()
