"""Private-catalog and Director workflows, using only generated colors."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from creative_library import consent
from creative_library.__main__ import parser, run
from creative_library.access import approve, freeze, load_snapshot, revoke
from creative_library.catalog import ingest, library, search, shot
from creative_library.media import excerpt, interval, timing
from creative_library.memory import recall, remember, withdraw
from tools.locate import PROJECT, PathUnresolved, SourceChanged, SourceUnavailable
from tools.text_review import sha256


def stripe_movie(path, blue=10):
    # Only the green middle second should be in the approved excerpt.
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (160, 90))
    try:
        for color in [(blue, 0, 235), (blue, 235, 0), (235, 0, blue)]:
            for _ in range(10):
                writer.write(np.full((90, 160, 3), color, dtype=np.uint8))
    finally:
        writer.release()
    return path


def manifest(**fields):
    return dict(
        {
            "work": "cycle",
            "title": "HOST_TITLE",
            "source": "HOST_SOURCE",
            "summary": "HOST_SUMMARY",
            "annotator": "HOST_ANNOTATOR",
            "shots": [{"start": 1, "end": 2, "description": "影子 旋转轨迹 横向时间轴 HOST_NOTE"}],
        },
        **fields,
    )


class LibraryTest(unittest.TestCase):
    def setUp(self):
        Path(".local/tmp").mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=".local/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = stripe_movie(self.root / "样片.mp4")
        self.path = self.root / "data"

    def cli(self, *args):
        """Runs a command. A change is only a draft until the user agrees, which the tests do here."""
        result = run(parser().parse_args(["--root", str(self.path), *map(str, args)]))
        if args[0] not in consent.WRITES:
            return result
        seen = consent.digest(consent.waiting(self.path, [result["draft"]]))
        (done,) = self.cli("confirm", result["draft"], "--shown", seen)
        return done

    def test_survey_ingest_search_view(self):
        summary = self.cli("survey", self.video, "--samples", 3)
        self.assertEqual(summary["duration"], 3)
        self.assertTrue(Path(summary["sheet"]).is_file())
        with self.assertRaises(ValueError):
            self.cli("search", "*")
        spec = self.root / "index.json"
        spec.write_text(json.dumps(manifest()), encoding="utf-8-sig")
        self.assertTrue(self.cli("import", self.video, spec)["changed"])
        self.assertFalse(self.cli("import", self.video, spec)["changed"])
        (result,) = self.cli("search", "怎么让旋转随着时间展开", "--work", "Ｃｙｃｌｅ")
        self.assertEqual(result["visibility"], "private")
        self.assertEqual(result["origin"], "local")
        self.assertEqual(result["source"], "HOST_SOURCE")
        self.assertNotIn("path", result)
        self.assertFalse(self.cli("search", "旋转", "--work", "other"))
        self.assertFalse(self.cli("search", "无匹配"))
        preview = self.cli("view", result["shot"], "--samples", 3, "--clip")
        with Image.open(preview["sheet"]) as sheet:
            self.assertGreater(sheet.getpixel((224, 126))[1], 200)
        self.assertEqual(timing(preview["silent_clip"]), (10, 10))
        cap = cv2.VideoCapture(preview["silent_clip"])
        try:
            for _ in range(10):
                self.assertGreater(cap.read()[1][:, :, 1].mean(), 200)
        finally:
            cap.release()
        with self.assertRaises(FileExistsError):
            excerpt(self.video, 0, 1, preview["silent_clip"])

    def test_update_and_changed_file(self):
        with library(self.path, create=True) as db:
            ingest(db, self.video, manifest())
            original = search(db, "*")[0]["shot"]
            with self.assertRaises(ValueError):
                ingest(db, self.video, manifest(title="changed"))
            self.assertEqual(shot(db, original)["title"], "HOST_TITLE")
            ingest(db, self.video, manifest(title="changed"), replace=True)
            new = search(db, "*")[0]["shot"]
            self.assertNotEqual(original, new)
            self.video.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                shot(db, new)

    def test_reject_malformed_or_outside_ranges(self):
        with library(self.path, create=True) as db:
            for data in [
                manifest(shots=[]),
                manifest(source=" "),
                manifest(visibility="shared"),
                manifest(origin="private"),
                manifest(visible="public"),
                manifest(shots=manifest()["shots"] * 2),
            ]:
                with self.assertRaises(ValueError):
                    ingest(db, self.video, data)
            self.assertEqual(search(db, "*"), [])
        for a, b in [(-1, 1), (0, 3.1), (1, 1), (0, float("nan")), (True, 2), (0.002, 0.003)]:
            with self.assertRaises(ValueError):
                interval(a, b, 10, 30)
        self.assertEqual(interval(0.02, 0.22, 10, 30), (1, 3))
        self.assertEqual(interval(1 / 30, 31 / 30, 30, 90), (1, 31))

    def test_ranking_pagination_and_source_separation(self):
        with library(self.path, create=True) as db:
            ingest(
                db,
                self.video,
                manifest(
                    shots=[
                        {"start": 0, "end": 1, "description": "曲线"},
                        {"start": 1, "end": 2, "description": "曲线叠加"},
                        {"start": 2, "end": 3, "description": "圆形遮罩"},
                    ]
                ),
            )
            self.assertEqual(search(db, "曲线叠加", limit=1)[0]["description"], "曲线叠加")
            self.assertEqual(search(db, "曲线叠加", offset=1)[0]["description"], "曲线")
            self.assertFalse(search(db, "SOURCE"))
            self.assertFalse(search(db, "' OR 1=1 --"))
            with self.assertRaises(ValueError):
                search(db, "*", limit=-1)

    def test_reference_permissions_and_reindex(self):
        with library(self.path, create=True) as db:
            for origin, visibility in [
                ("local", "private"),
                ("local", "public"),
                ("external", "private"),
            ]:
                ingest(db, self.video, manifest(origin=origin, visibility=visibility), replace=True)
                with self.assertRaisesRegex(ValueError, "public external"):
                    approve(db, search(db, "*")[0]["shot"], ["光点"], "basis")
            data = manifest(origin="external", visibility="public")
            ingest(db, self.video, data, replace=True)
            sid = search(db, "*")[0]["shot"]
            for bad in [[], ["HOST_NOTE"], ["旋转", "/path"], [".."], ["优秀"], ["字幕"] * 13]:
                with self.assertRaises(ValueError):
                    approve(db, sid, bad, "basis")
            with self.assertRaises(ValueError):
                approve(db, sid, ["旋转"], " ")
        with self.assertRaisesRegex(ValueError, "No eligible"):
            freeze(self.path, self.root, "other", "target")
        self.cli("approve", sid, "光点", "旋转", "--evidence", "authorized")
        with library(self.path) as db:
            ingest(db, self.video, data)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM approvals").fetchone()[0], 1)
            ingest(db, self.video, dict(data, title="Updated"), replace=True)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM approvals").fetchone()[0], 0)

    def test_same_work_other_version_and_current_hash_fail_closed(self):
        with library(self.path, create=True) as db:
            ingest(db, self.video, manifest(origin="external", visibility="public"))
            approve(db, 1, ["时间轴"], "ok")
        with self.assertRaisesRegex(ValueError, "No eligible"):
            freeze(self.path, self.root, " ＣＹＣＬＥ ", "different-cut")
        with self.assertRaisesRegex(ValueError, "Work ID"):
            freeze(self.path, self.root, "other", sha256(self.video))
        self.video.write_bytes(b"different now")
        with self.assertRaisesRegex(ValueError, "changed"):
            freeze(self.path, self.root, "other", "different-cut")

    def test_mixed_corpus_and_revoke(self):
        with library(self.path, create=True) as db:
            for i in range(4):
                path = stripe_movie(self.root / f"{i}.mp4", blue=i * 45)
                ingest(
                    db,
                    path,
                    manifest(
                        work=f"w{i}", visibility="public" if i < 3 else "private", origin="external"
                    ),
                )
                if i < 2:
                    approve(db, i + 1, ["图形"], "host-only")
        digest = freeze(self.path, self.root, "w0", "target")
        refs = load_snapshot(self.root, "target", digest)
        self.assertEqual(len(refs), 1)
        public, _ = refs[0]
        self.assertEqual(set(public), {"duration", "tags", "film"})
        self.assertEqual(public["duration"], 1)
        self.assertEqual(public["tags"], "图形")
        with library(self.path) as db:
            revoke(db, 2)
        self.assertEqual(load_snapshot(self.root, "target", digest), refs)
        with self.assertRaisesRegex(ValueError, "No eligible"):
            freeze(self.path, self.root, "w0", "target")
        with self.assertRaisesRegex(ValueError, "Wrong reference"):
            load_snapshot(self.root, "OTHER", digest)
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            load_snapshot(self.root, "target", None)

    def set_path(self, digest, text):
        with library(self.path) as db:
            db.execute("UPDATE videos SET path=? WHERE digest=?", (text, digest))

    def stored(self):
        with library(self.path, readonly=True) as db:
            return dict(db.execute("SELECT digest,path FROM videos").fetchall())

    def shots(self):
        with library(self.path, readonly=True) as db:
            return db.execute("SELECT id,first,stop FROM shots ORDER BY id").fetchall()

    def test_external_source_from_another_system(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        folder = Path(outside.name) / "inbox"
        folder.mkdir()
        source = stripe_movie(folder / "参考.mp4", blue=90)
        spec = self.root / "index.json"
        spec.write_text(json.dumps(manifest(origin="external")), encoding="utf-8")
        self.cli("import", source, spec)
        digest = sha256(source)
        self.assertEqual(self.stored()[digest], str(source.resolve()))
        (sid,) = (row[0] for row in self.shots())
        other = PurePosixPath if os.name == "nt" else PureWindowsPath
        recorded = other("/srv/media" if other is PurePosixPath else "Z:/Media")
        self.set_path(digest, str(recorded / "inbox" / "参考.mp4"))
        paths = self.root / "paths.json"
        with patch("tools.locate.MAPPING", paths):
            with self.assertRaises(PathUnresolved):
                self.cli("view", sid, "--samples", 2)
            paths.write_text(json.dumps({str(recorded): [str(self.root / "absent")]}), "utf-8")
            with self.assertRaisesRegex(SourceUnavailable, "not accessible"):
                self.cli("view", sid, "--samples", 2)
            paths.write_text(json.dumps({str(recorded): [outside.name]}), "utf-8")
            self.assertTrue(Path(self.cli("view", sid, "--samples", 2)["sheet"]).is_file())
            with library(self.path) as db:
                self.assertEqual(shot(db, sid)["path"], source)
            self.assertEqual(self.stored()[digest], str(recorded / "inbox" / "参考.mp4"))
            source.write_bytes(b"edited")
            with self.assertRaises(SourceChanged):
                self.cli("view", sid, "--samples", 2)

    def test_reimport_keeps_shot_numbers_across_path_spellings(self):
        data = manifest(origin="external", visibility="public")
        with library(self.path, create=True) as db:
            ingest(db, self.video, data)
            approve(db, 1, ["光点"], "basis")
        digest = sha256(self.video)
        relative = self.video.resolve().relative_to(PROJECT).as_posix()
        self.assertEqual(self.stored()[digest], relative)
        before = self.shots()
        older = str(PureWindowsPath("D:/Projects/vma").joinpath(*relative.split("/")))
        self.set_path(digest, older)
        with library(self.path) as db:
            for replace in (False, True):
                self.assertFalse(ingest(db, self.video, data, replace=replace)["changed"])
        self.assertEqual(self.stored()[digest], older)
        moved = self.root / "moved" / "样片.mp4"
        moved.parent.mkdir()
        shutil.move(self.video, moved)
        with library(self.path) as db:
            # Unresolved where the old spelling is foreign, unavailable where it is native.
            with self.assertRaises((PathUnresolved, SourceUnavailable)):
                shot(db, 1)
            result = ingest(db, moved, data)
            self.assertEqual(result["relocated"], True)
            self.assertEqual(shot(db, 1)["path"], moved.resolve())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM approvals").fetchone()[0], 1)
        self.assertEqual(self.shots(), before)
        self.assertEqual(self.stored()[digest], moved.resolve().relative_to(PROJECT).as_posix())

    def test_swapped_or_escaping_paths_fail_closed(self):
        other = stripe_movie(self.root / "other.mp4", blue=200)
        with library(self.path, create=True) as db:
            ingest(db, self.video, manifest())
            ingest(db, other, manifest(work="other"))
        paths = self.stored()
        a, b = sha256(self.video), sha256(other)
        self.set_path(a, paths[b])
        self.set_path(b, paths[a])
        with library(self.path, readonly=True) as db:
            for sid in (1, 2):
                with self.assertRaisesRegex(SourceChanged, "changed"):
                    shot(db, sid)
        self.set_path(a, "../outside.mp4")
        with library(self.path, readonly=True) as db, self.assertRaisesRegex(ValueError, "leaves"):
            shot(db, 1)

    def test_reading_an_older_catalog_changes_nothing(self):
        with library(self.path, create=True) as db:
            ingest(db, self.video, manifest())
            remember(db, "experience", "cycle", "蓝色", "evidence")
            remember(db, "preference", "*", "绿色", "user", confirmed=True, level="may")
            db.execute("DROP TABLE approvals")
            db.execute("ALTER TABLE memories DROP COLUMN level")
        catalog = self.path / "catalog.sqlite"
        before = catalog.read_bytes()
        self.assertEqual(len(self.cli("search", "*")), 1)
        self.assertTrue(self.cli("view", 1, "--samples", 2)["sheet"])
        self.assertEqual(len(self.cli("recall", "蓝色")), 1)
        levels = lambda: [m["level"] for m in self.cli("recall", "--kind", "preference")]
        self.assertEqual(levels(), [None])  # nobody has sorted it yet, so it is still listed
        self.assertEqual(catalog.read_bytes(), before)
        with library(self.path, readonly=True) as db:
            with self.assertRaises(Exception):
                db.execute("INSERT INTO memories(kind,scope,body,source) VALUES (1,2,3,4)")
        self.cli("classify", 2, "aim", "--source", "用户选定")
        self.assertEqual(levels(), ["aim"])
        self.assertEqual(len(self.cli("recall", "--history")), 3)

    def test_memory_separation_and_correction(self):
        with library(self.path, create=True) as db:
            for kind in ("feedback", "experience", "inference"):
                remember(db, kind, "cycle", "蓝色", "evidence")
            self.assertFalse(recall(db, "蓝色", kind="preference"))
            with self.assertRaises(ValueError):
                remember(db, "preference", "*", "蓝色", "guess")
            with self.assertRaises(ValueError):
                remember(db, "inference", "*", "蓝色", "guess")
            with self.assertRaises(ValueError):
                remember(db, "inference", "cycle", "蓝色", "guess", confirmed=True)
            agreed = {"confirmed": True, "level": "must"}
            with self.assertRaisesRegex(ValueError, "type or scope"):
                remember(db, "preference", "cycle", "蓝色", "user", supersedes=1, **agreed)
            for level in (None, "always"):
                with self.assertRaisesRegex(ValueError, "The user decides"):
                    remember(db, "preference", "*", "蓝色", "user", confirmed=True, level=level)
            with self.assertRaisesRegex(ValueError, "The user decides"):
                remember(db, "experience", "cycle", "蓝色", "evidence", level="must")
            first = remember(db, "preference", "*", "蓝色", "user", **agreed)
            second = remember(db, "preference", "*", "绿色", "user edit", supersedes=first, **agreed)
            self.assertEqual([m["id"] for m in recall(db, scope="*")], [second])
            self.assertEqual(
                [m["id"] for m in recall(db, scope="*", history=True)], [second, first]
            )
            with self.assertRaises(ValueError):
                withdraw(db, first, "too late")
            withdraw(db, second, "user changed their mind")
        self.assertFalse(self.cli("recall", "--kind", "preference"))
        self.assertEqual(len(self.cli("recall", "--kind", "preference", "--history")), 3)
        self.assertEqual(len(self.cli("recall", "蓝色")), 3)
        self.assertFalse(self.cli("search", "蓝色"))

    def test_every_preference_says_how_far_it_binds(self):
        with library(self.path, create=True) as db:
            for body, level in (("面向观众", "aim"), ("可以用真实影像", "may"), ("成片 60 帧", "must")):
                remember(db, "preference", "*", body, "用户原话", confirmed=True, level=level)
            remember(db, "experience", "cycle", "先做小样", "样片")
        listed = lambda: {m["body"]: m["level"] for m in self.cli("recall", "--kind", "preference")}
        self.assertEqual(listed(), {"成片 60 帧": "must", "可以用真实影像": "may", "面向观众": "aim"})  # none is held back
        for wrong in ((1, "aim"), (4, "may"), (9, "may")):
            with self.subTest(wrong), self.assertRaises(ValueError):
                self.cli("classify", *wrong, "--source", "用户选定")
        new = self.cli("classify", 1, "may", "--source", "用户选定")["id"]
        self.assertEqual(listed()["面向观众"], "may")
        moved = self.cli("recall", "面向观众")[0]
        self.assertEqual((moved["id"], moved["supersedes"], moved["source"]), (new, 1, "用户原话\n定为建议：用户选定"))

    def test_recall_lists_every_preference(self):
        with library(self.path, create=True) as db:
            for n in range(105):
                remember(db, "preference", "*", f"偏好 {n}", "user", confirmed=True, level="must")
                remember(db, "experience", "cycle", f"经验 {n}", "evidence")
            self.assertEqual(len(recall(db, kind="preference")), 105)
            self.assertEqual(len(recall(db)), 10)
        listed = self.cli("recall", "--kind", "preference")
        self.assertEqual(len(listed), 105)
        self.assertEqual(listed[-1]["body"], "偏好 0")
        self.assertEqual(len(self.cli("recall", "--kind", "preference", "--offset", 100)), 5)
        self.assertEqual(len(self.cli("recall", "--kind", "preference", "--limit", 3)), 3)
        self.assertEqual(len(self.cli("recall", "--kind", "experience")), 10)
        with self.assertRaises(ValueError), library(self.path, readonly=True) as db:
            recall(db, limit=101)


if __name__ == "__main__":
    unittest.main()
