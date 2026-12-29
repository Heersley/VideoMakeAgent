"""The program lies in one place and the works in another. Played with folders in a temporary place and the files that are packaged."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import studio.__main__ as studio
from tools import locate

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


class FolderTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "我的 影片"

    def names(self):
        return {p.relative_to(self.folder).as_posix() for p in self.folder.rglob("*") if p.is_file()}

    def test_what_init_wrote_goes_again_and_the_works_stay(self):
        self.assertEqual(studio.init(self.folder), [])
        self.assertEqual(self.names(), {*studio.FILES, locate.MARK})
        works = {"films/a/render.py", "Film/12.23/片名_V1/a.mp4", ".local/creative/偏好.md", ".claude/settings.local.json"}
        for name in works:
            (self.folder / name).parent.mkdir(parents=True, exist_ok=True)
            (self.folder / name).write_text("作品", encoding="utf-8")
        self.assertEqual(studio.remove(self.folder), [])
        self.assertEqual(self.names(), works)
        self.assertEqual({p.name for p in self.folder.iterdir()}, {"films", "Film", ".local", ".claude"})  # no empty folders either

    def test_files_of_the_user_are_named_and_left_alone(self):
        self.folder.mkdir()
        (self.folder / "AGENTS.md").write_text("我自己的指引", encoding="utf-8")
        self.assertEqual(studio.init(self.folder), ["AGENTS.md"])
        page = self.folder / "docs/PRINCIPLES.md"
        page.write_text("- 我的原则", encoding="utf-8")
        self.assertEqual(studio.init(self.folder), ["AGENTS.md", "docs/PRINCIPLES.md"])
        self.assertEqual(studio.remove(self.folder), ["docs/PRINCIPLES.md"])  # AGENTS.md was never ours
        self.assertEqual(self.names(), {"AGENTS.md", "docs/PRINCIPLES.md"})
        self.assertEqual(page.read_text(encoding="utf-8"), "- 我的原则")

    def test_an_update_replaces_what_the_user_has_not_touched_and_keeps_the_settings(self):
        studio.init(self.folder)
        mark = self.folder / locate.MARK
        mark.write_text(json.dumps({**json.loads(mark.read_text(encoding="utf-8")), "plain_zero": True}), encoding="utf-8")
        (self.folder / "CLAUDE.md").write_text("改过", encoding="utf-8")
        newer = self.folder.parent / "newer"
        for source in studio.FILES.values():
            (newer / source).parent.mkdir(parents=True, exist_ok=True)
            (newer / source).write_text((ROOT / source).read_text(encoding="utf-8") + "\n新的一句\n", encoding="utf-8")
        with patch.object(studio, "PROGRAM", newer):
            self.assertEqual(studio.init(self.folder), ["CLAUDE.md"])
        self.assertTrue((self.folder / "AGENTS.md").read_text(encoding="utf-8").endswith("\n新的一句\n"))
        self.assertEqual((self.folder / "CLAUDE.md").read_text(encoding="utf-8"), "改过")
        self.assertTrue(json.loads(mark.read_text(encoding="utf-8"))["plain_zero"])
        self.assertEqual(studio.remove(self.folder), ["CLAUDE.md"])

    def test_the_programs_own_repository_is_left_alone(self):
        before = {p: p.read_bytes() for p in ROOT.iterdir() if p.is_file()}
        for ours in (studio._tell_init, studio._tell_remove):
            with self.assertRaisesRegex(SystemExit, "什么都没有动"):
                ours(ROOT)
        self.assertEqual({p: p.read_bytes() for p in ROOT.iterdir() if p.is_file()}, before)

    def test_the_agent_that_installs_it_is_told_what_there_is_to_connect(self):
        for name in re.findall(r"AGENTS\.md|\.agents/skills/|\.mcp\.json", studio.CONNECT):
            self.assertTrue(any(target.startswith(name) for target in studio.FILES), name)

    def test_the_nearest_prepared_folder_counts(self):
        studio.init(self.folder)
        inner = self.folder / "films/a"
        inner.mkdir(parents=True)
        with patch.object(locate, "PROGRAM", self.folder / "nowhere"):
            for here, found in ((inner, self.folder), (self.folder.parent, None)):
                with patch.object(Path, "cwd", return_value=here):
                    self.assertEqual(locate.works(), found)
        with patch.object(Path, "cwd", return_value=self.folder.parent):
            self.assertEqual(locate.works(), locate.PROGRAM)  # where the program is developed

    def test_the_guides_and_settings_name_only_what_exists(self):
        texts = {source: (ROOT / source).read_text(encoding="utf-8") for source in studio.FILES.values()}
        used = {name for text in texts.values() for name in re.findall(r"videomakeagent (?!init|\.\.\.)([a-z]+)", text)}
        self.assertLessEqual(used, {*studio.PARTS, "python", "ask"})
        for text in texts.values():
            self.assertNotRegex(text, r"python -m (creative_library|critic|experiments|studio)|_isolated|/e/|E:")
        json.loads(texts["studio/files/mcp.json"]), json.loads(texts["studio/files/claude-settings.json"]), json.loads(texts["studio/files/antigravity-hooks.json"])
        tomllib.loads(texts["studio/files/codex-config.toml"])

    def test_antigravity_asks_before_the_library_takes_a_note(self):
        for line, asks in (("videomakeagent library note 反馈 x", True), ("videomakeagent python -m creative_library note 反馈 x", True), ("videomakeagent library search x", False)):
            done = subprocess.run([sys.executable, "-B", "-m", "studio", "ask"], cwd=ROOT, capture_output=True, encoding="utf-8",
                                  input=json.dumps({"toolCall": {"args": {"CommandLine": line}}}))
            self.assertEqual(json.loads(done.stdout), {"decision": "force_ask", "reason": line} if asks else {})


class InstalledTest(unittest.TestCase):
    """As after an installation: only the packaged files, in a place of their own, and a folder that was prepared for films."""

    @classmethod
    def setUpClass(cls):
        home = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.site, cls.folder, cls.bin = home / "site", home / "我的 影片", home / "bin"
        for name in PACKAGE["tool"]["hatch"]["build"]["targets"]["wheel"]["only-include"]:
            (cls.site / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(ROOT / name, cls.site / name, ignore=shutil.ignore_patterns("__pycache__")) if (ROOT / name).is_dir() else shutil.copyfile(ROOT / name, cls.site / name)
        cls.before = cls.beside_the_program()
        cls.call("init", str(cls.folder), at=home)

    @classmethod
    def beside_the_program(cls):
        return {p for p in cls.site.rglob("*") if "__pycache__" not in p.parts}  # apart from what Python keeps for itself

    @classmethod
    def call(cls, *args, at=None, code=0, **env):
        done = subprocess.run([sys.executable, "-B", "-m", "studio", *args], cwd=at or cls.folder, capture_output=True, encoding="utf-8",
                              env={**os.environ, "PYTHONPATH": str(cls.site), "PYTHONUTF8": "1", **env}, timeout=120)
        assert done.returncode == code, done.stdout + done.stderr
        return done.stdout + done.stderr

    def tearDown(self):
        self.assertEqual(self.beside_the_program(), self.before)  # nothing is ever written there

    def test_outside_a_prepared_folder_nothing_is_begun(self):
        self.assertIn("这里不是作品文件夹", self.call("library", "rules", at=self.folder.parent, code=1))
        self.assertFalse((self.folder.parent / ".local").exists())
        self.assertIn("什么都没有动", self.call("remove", at=self.folder.parent, code=1))

    def test_init_and_models_never_echo_a_rejected_api_url(self):
        bad = dict(VMA_DIRECTOR="codex", VMA_CRITIC_BACKEND="api", VMA_CRITIC_MODEL="vision",
                   VMA_CRITIC_URL="https://example.com/v1?token=private-value")
        for args in (("init", str(self.folder)), ("models",), ("models", "--json")):
            with self.subTest(args):
                output = self.call(*args, **bad)
                self.assertNotIn("private-value", output)
                self.assertIn("VMA_CRITIC_URL", output)
                if "--json" in args:
                    status = json.loads(output)
                    self.assertIsNone(status["api"])
                    self.assertIsNone(status["critic"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("git"), "requires FFmpeg and Git")
    def test_the_library_grows_where_the_works_are(self):
        film = self.folder / "Film/12.23/片名_V1/a.mp4"
        film.parent.mkdir(parents=True)
        subprocess.run([locate.media_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=5:duration=1", "-pix_fmt", "yuv420p", str(film)], check=True)
        inner = self.folder / "films/a"
        inner.mkdir(parents=True)
        self.call("library", "add", str(film), "--title", "片名", "--about", "测试图", "--origin", "自己做的", at=inner)
        self.assertIn("videomakeagent library open", (self.folder / ".local/creative/总片.md").read_text(encoding="utf-8"))
        self.assertIn("片名", self.call("library", "search", "测试图"))

    def test_a_films_code_finds_the_renderer(self):
        (self.folder / "films/b").mkdir(parents=True)
        (self.folder / "films/b/show.py").write_text("from tools import render\nprint(render.PROJECT)", encoding="utf-8")
        self.assertEqual(self.call("python", "-m", "films.b.show").strip(), str(self.folder))

    @unittest.skipUnless(importlib.util.find_spec("langchain") and os.name != "nt", "requires LangChain, and a script as the host's program")
    def test_a_review_and_the_talk_after_it(self):
        from PIL import ImageFont

        from experiments.critic_005.run import render
        from tests.test_claude_isolated import FAKE

        self.bin.mkdir()
        (self.bin / "claude").write_text(f"#!{sys.executable}\n" + FAKE.replace('os.environ["FAKE_CLAUDE_DIR"]', repr(str(self.bin))), encoding="utf-8")
        (self.bin / "claude").chmod(0o755)
        lines = [{"action": "inspect_frame", "args": {"film": "A", "second": 1}}, {"final": "评语"}, {"action": "message_director", "args": {"message": "回答"}}]
        (self.bin / "answers.json").write_text(json.dumps([{"text": json.dumps(line)} for line in lines]), encoding="utf-8")
        render(self.folder / "Film/样片", False, ImageFont.load_default(24))
        host = {"VMA_DIRECTOR": "claude", "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "VMA_CRITIC_IDLE_SECONDS": "1"}
        talk = ".local/reviews/片名_V1/discussion"
        self.call("review", ".local/reviews/片名_V1", "Film/样片/clip.mp4", "Film/样片/drawn.json", **host)
        self.assertEqual(json.loads(self.call("discuss", talk, "--review"))["review"], "评语")
        self.assertEqual(json.loads(self.call("discuss", talk, "--message-critic", "用户的原话", **host))["critic"], "回答")  # by a worker of its own
        said = (self.bin / "log.jsonl").read_text(encoding="utf-8")
        self.assertIn("表现方式要合适", said)
        for place in (self.site, self.folder):
            self.assertNotIn(json.dumps(str(place), ensure_ascii=False)[1:-1], said)
        time.sleep(1.5)  # the worker leaves by itself before the folder goes


if __name__ == "__main__":
    unittest.main()
