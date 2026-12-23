"""Recorded paths across Windows, Linux, moved checkouts and external folders."""

import json
import os
import tempfile
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest.mock import patch

from tools.locate import (
    PROJECT,
    PathUnresolved,
    SourceChanged,
    SourceUnavailable,
    find,
    locate,
    mapping,
    parse,
    plan,
    record,
)
from tools.text_review import sha256

FOREIGN = PurePosixPath if os.name == "nt" else PureWindowsPath


def foreign(*parts):
    """An absolute path written on the other kind of system."""
    root = "/srv/media" if FOREIGN is PurePosixPath else "Z:/Media"
    return str(FOREIGN(root).joinpath(*parts))


class PlanTest(unittest.TestCase):
    def test_windows_records_on_linux(self):
        roots = [
            (PureWindowsPath("D:/Media"), [PurePosixPath("/mnt/d/Media"), PureWindowsPath("F:/x")])
        ]
        steps = plan(
            r"D:\Projects\vma\.local\p2\media\clip.mp4",
            root="/srv/vma",
            roots=roots,
            native=PurePosixPath,
        )
        self.assertIn(PurePosixPath("/srv/vma/.local/p2/media/clip.mp4"), [c for c, _, _ in steps])
        self.assertTrue(all(inferred for _, _, inferred in steps))
        (mapped, *_) = plan(
            r"d:\media\Output\a.mp4", root="/srv/vma", roots=roots, native=PurePosixPath
        )
        target = PurePosixPath("/mnt/d/Media")
        self.assertEqual(mapped, (target / "Output/a.mp4", target, False))

    def test_linux_records_on_windows(self):
        roots = [(PurePosixPath("/mnt/d/Media"), [PureWindowsPath("D:/Media")])]
        steps = plan(
            "/home/me/vma/.local/p2/trial", root="C:/vma", roots=[], native=PureWindowsPath
        )
        self.assertIn(PureWindowsPath("C:/vma/.local/p2/trial"), [c for c, _, _ in steps])
        (mapped, *_) = plan(
            "/mnt/d/Media/a.mp4", root="C:/vma", roots=roots, native=PureWindowsPath
        )
        self.assertEqual(mapped[0], PureWindowsPath("D:/Media/a.mp4"))

    def test_native_record_first_then_mapping_then_project(self):
        native = PureWindowsPath if os.name == "nt" else PurePosixPath
        text = str(native(PROJECT).parent / "elsewhere" / "a.mp4")
        steps = plan(text, roots=[(native(PROJECT).parent, [native(PROJECT) / "copies"])])
        self.assertEqual(steps[0], (native(text), None, False))
        self.assertEqual(steps[1][0], native(PROJECT) / "copies" / "elsewhere" / "a.mp4")
        root = native(PROJECT)
        self.assertEqual(plan("a/b.mp4", root=PROJECT), [(root / "a/b.mp4", root, False)])

    def test_out_of_bounds_and_malformed_records(self):
        for text in ["../x", "a/../b", r".local\x", "C:x", "", "a\0b", r"E:\a\..\b", "/a/../b"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(text)
        with self.assertRaises(ValueError):
            plan(".", root=PROJECT)


class FindTest(unittest.TestCase):
    def setUp(self):
        local = PROJECT / ".local/tmp"
        local.mkdir(parents=True, exist_ok=True)
        inside = tempfile.TemporaryDirectory(dir=local)
        outside = tempfile.TemporaryDirectory()
        for tmp in (inside, outside):
            self.addCleanup(tmp.cleanup)
        self.inside, self.outside = Path(inside.name), Path(outside.name)
        self.clip = self.inside / "media" / "clip.mp4"
        self.clip.parent.mkdir()
        self.clip.write_bytes(b"inside")
        self.digest = sha256(self.clip)
        self.relative = self.clip.relative_to(PROJECT).as_posix()

    def test_record_inside_and_outside(self):
        self.assertEqual(record(self.clip), self.relative)
        external = self.outside / "a.mp4"
        self.assertEqual(record(external), str(external.resolve()))
        with self.assertRaises(ValueError):
            record(PROJECT)
        self.assertEqual(locate(self.relative, self.digest), self.clip)

    def test_moved_checkout_and_other_system(self):
        for old in (
            PureWindowsPath("D:/Old Projects/vma"),
            PurePosixPath("/srv/old checkout/vma"),
        ):
            text = str(old.joinpath(*PurePosixPath(self.relative).parts))
            with self.subTest(old=type(old).__name__):
                self.assertEqual(locate(text, self.digest, roots=[]), self.clip)
        folder = str(old.joinpath(*self.clip.parent.relative_to(PROJECT).parts))
        self.assertEqual(find(folder, directory=True, roots=[]), self.clip.parent)

    def test_external_folder_mapping_and_failure_kinds(self):
        source = self.outside / "inbox" / "a.mp4"
        source.parent.mkdir()
        source.write_bytes(b"external")
        digest = sha256(source)
        text = foreign("inbox", "a.mp4")
        with self.assertRaises(PathUnresolved):
            locate(text, digest, roots=[])
        roots = [(parse(foreign()), [parse(str(self.outside))])]
        self.assertEqual(locate(text, digest, roots=roots), source)
        missing = [(parse(foreign()), [parse(str(self.outside / "not-mounted"))])]
        with self.assertRaisesRegex(SourceUnavailable, "not accessible"):
            locate(text, digest, roots=missing)
        with self.assertRaises(SourceUnavailable):
            locate(self.relative + ".missing", digest, roots=[])
        source.write_bytes(b"edited")
        with self.assertRaisesRegex(SourceChanged, "changed"):
            locate(text, digest, roots=roots)

    def test_film_sorted_into_another_folder(self):
        root = self.outside / "project"
        versions = {}
        for name in ("title_V1", "title_V2"):
            folder = root / "Film" / "12.23" / name
            folder.mkdir(parents=True)
            film, drawn = folder / "title.mp4", folder / "drawn.json"
            film.write_bytes(name.encode())
            drawn.write_text(json.dumps({"video_sha256": sha256(film)}))
            versions[name] = film, drawn
        film, drawn = versions["title_V2"]
        old = "Film/2026-12-22_title_V2/"
        self.assertEqual(locate(old + "title.mp4", sha256(film), root=root, roots=[]), film)
        self.assertEqual(locate(old + "drawn.json", sha256(drawn), root=root, roots=[]), drawn)
        self.assertEqual(locate("/srv/old/out/title.mp4", sha256(film), root=root, roots=[]), film)
        with self.assertRaises(SourceUnavailable):
            locate(old + "title.mp4", self.digest, root=root, roots=[])
        with self.assertRaises(SourceUnavailable):
            find(old + "title.mp4", root=root, roots=[])
        digest = sha256(film)
        film.write_bytes(b"edited")
        with self.assertRaisesRegex(SourceChanged, "changed"):
            locate(old + "title.mp4", digest, root=root, roots=[])
        drawn.unlink()  # without its draw record a film is read itself
        self.assertEqual(locate(old + "title.mp4", sha256(film), root=root, roots=[]), film)

    def test_first_existing_location_decides(self):
        # A matching copy later in the search order must not hide a changed file.
        parts = PurePosixPath(self.relative).parts
        changed = self.outside.joinpath(*parts)
        changed.parent.mkdir(parents=True)
        changed.write_bytes(b"tampered")
        text = str(PureWindowsPath("D:/old").joinpath(*parts))
        roots = [(PureWindowsPath("D:/old"), [parse(str(self.outside))])]
        with self.assertRaisesRegex(SourceChanged, "changed"):
            locate(text, self.digest, roots=roots)
        self.assertEqual(locate(text, self.digest, roots=[]), self.clip)
        with self.assertRaises(SourceChanged):
            find(self.relative, directory=True)

    def test_unreadable_location_is_unavailable(self):
        with (
            patch.object(Path, "exists", side_effect=PermissionError(13, "Permission denied")),
            self.assertRaisesRegex(SourceUnavailable, "Permission denied"),
        ):
            locate(self.relative, self.digest)

    @unittest.skipIf(os.name == "nt", "symbolic links need extra rights on Windows")
    def test_link_cannot_leave_mapped_folder(self):
        target = self.outside / "secret.mp4"
        target.write_bytes(b"secret")
        mapped = self.outside / "mapped"
        mapped.mkdir()
        (mapped / "a.mp4").symlink_to(target)
        roots = [(parse(foreign()), [parse(str(mapped))])]
        with self.assertRaisesRegex(ValueError, "outside"):
            locate(foreign("a.mp4"), sha256(target), roots=roots)

    def test_mapping_file(self):
        file = self.outside / "paths.json"
        self.assertEqual(mapping(file), [])
        for bad in [[], {"E:/a": "/e/a"}, {"rel": ["/e/a"]}, {"E:/a": ["rel"]}, {"E:/a": [1]}]:
            file.write_text(json.dumps(bad))
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                mapping(file)
        file.write_text(json.dumps({"D:\\Media": ["/mnt/d/Media", "F:\\Copies"]}), "utf-8")
        ((prefix, targets),) = mapping(file)
        self.assertEqual(prefix, PureWindowsPath("D:/Media"))
        self.assertEqual(targets, [PurePosixPath("/mnt/d/Media"), PureWindowsPath("F:/Copies")])
