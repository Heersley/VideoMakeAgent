"""The Director's tools as an agent host meets them: started by the command in .mcp.json, spoken to line by line over stdin and stdout.

This happens in a copy of the project with a made-up film. The real library is never opened. The first run fetches the server's packages.
"""

import base64
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from pathlib import Path

from tools.locate import media_tool

PROJECT = Path(__file__).resolve().parents[1]
ENTRY = json.loads((PROJECT / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["videomakeagent"]


class Host:
    """What Claude Code and Codex do with the entry in their settings."""

    def __init__(self, project):
        self.process = subprocess.Popen([ENTRY["command"], *ENTRY["args"]], cwd=project, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8")
        self.watch = threading.Timer(120, self.process.kill)  # a server that hangs is ended, and the test fails
        self.watch.start()
        self.asked = 0
        self.about = self.ask("initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "test", "version": "1"})
        self.tell({"method": "notifications/initialized"})

    def tell(self, message):
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.process.stdin.flush()

    def ask(self, method, **params):
        self.asked += 1
        self.tell({"id": self.asked, "method": method, "params": params})
        while line := self.process.stdout.readline():
            answer = json.loads(line)  # anything else on stdout would break the connection, so it has to fail here
            if answer.get("id") == self.asked:
                return answer["result"]
        raise AssertionError("The server has ended")

    def call(self, tool, **arguments):
        """The text of the answer, and its pictures."""
        answer = self.ask("tools/call", name=tool, arguments=arguments)
        text = "\n".join(b["text"] for b in answer["content"] if b["type"] == "text")
        return answer.get("isError", False), text, [base64.b64decode(b["data"]) for b in answer["content"] if b["type"] == "image"]

    def close(self):
        self.process.stdin.close()
        self.process.wait(20)
        self.process.stdout.close()
        self.watch.cancel()


def width(jpeg):
    """From the frame header, so that no picture library is needed."""
    return int.from_bytes(re.search(rb"\xff[\xc0\xc1\xc2]..\x08..(..)", jpeg, re.S).group(1), "big")


@unittest.skipUnless(shutil.which(ENTRY["command"]) and shutil.which("ffmpeg"), "requires uv and FFmpeg")
class McpServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        for name in ("creative_library", "tools"):
            shutil.copytree(PROJECT / name, cls.project / name, ignore=shutil.ignore_patterns("__pycache__"))
        cls.film = cls.project / ".local/creative/media/ball/ball.mp4"
        cls.draft = cls.project / "Film/12.23/样片_V1/draft.mp4"
        cls.mute = cls.project / ".local/tmp/mute.mp4"
        for path in (cls.film, cls.draft, cls.mute):
            path.parent.mkdir(parents=True)
        heard = "aevalsrc=if(between(t\\,2\\,3)\\,0\\,0.3*sin(2764*t)):s=44100"  # nothing from 2 to 3 s
        subprocess.run([media_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=5", "-f", "lavfi", "-i", heard, "-t", "6", "-pix_fmt", "yuv420p", str(cls.film)], check=True)
        shutil.copyfile(cls.film, cls.draft)
        subprocess.run([media_tool("ffmpeg"), "-v", "error", "-i", str(cls.film), "-an", "-c", "copy", str(cls.mute)], check=True)
        library = lambda *args: subprocess.run([sys.executable, "-B", "-m", "creative_library", *args], cwd=cls.project, check=True, capture_output=True)
        library("add", str(cls.film), "--title", "运气的形状", "--about", "从骰子讲到概率分布", "--origin", "某作者，仅本机学习")
        library("describe", "1", "0:01-0:02.5 高尔顿板，落珠", *(f"{n / 10}-{n / 10 + 1} 骰子特写" for n in range(25)))
        cls.host = Host(cls.project)
        cls.addClassCleanup(cls.host.close)

    def test_the_model_is_told_what_it_has_and_none_of_it_writes(self):
        tools = {t["name"]: t for t in self.host.ask("tools/list")["tools"]}
        self.assertEqual(set(tools), {"search_library", "view_film", "listen_audio"})
        for name, tool in tools.items():
            with self.subTest(name):
                self.assertTrue(tool["annotations"]["readOnlyHint"])
                self.assertLess(len(tool["description"]), 4096)  # Claude Code cuts off what is longer
                self.assertTrue(all(p.get("description") for p in tool["inputSchema"]["properties"].values()))
        self.assertLess(len(self.host.about["instructions"]), 512)  # Codex may show no more than this

    def test_what_a_search_finds_can_be_looked_at(self):
        wrong, found, _ = self.host.call("search_library", query="落珠 不存在")
        self.assertFalse(wrong)
        number, title, span, what = re.search(r"镜头\n  (.*)", found).group(1).split("　")
        self.assertEqual((number, title, what), ("1", "运气的形状", "高尔顿板，落珠"))
        wrong, text, (picture,) = self.host.call("view_film", film=int(number), span=span)  # just as it was printed
        self.assertFalse(wrong)
        self.assertEqual(picture, Path(re.search("画面：(.*)", text).group(1)).read_bytes())
        self.assertEqual(text.count(":0"), 12)  # the times of twelve moments
        _, text, (picture,) = self.host.call("view_film", film="1")
        self.assertIn("从骰子讲到概率分布", text)
        self.assertEqual(text.count("骰子特写"), 25)  # all there is to know about a film, however much
        self.assertTrue((self.project / ".local/creative/封面/1.jpg").read_bytes() == picture)

    def test_a_draft_is_looked_at_and_listened_to_by_its_path(self):
        draft = self.draft.relative_to(self.project).as_posix()
        for frames in (1, 4, 12):  # the fewer, the larger
            with self.subTest(frames):
                _, text, (picture,) = self.host.call("view_film", film=draft, span="1-3", frames=frames)
                self.assertAlmostEqual(width(picture), 1792, delta=16)
        _, text, (picture,) = self.host.call("view_film", film=draft)
        self.assertIn("0:05.88", text)
        wrong, heard, _ = self.host.call("listen_audio", film=draft, span="0-6", piece=3)
        self.assertFalse(wrong)
        first, second = heard.splitlines()[:2]
        self.assertRegex(first, r"^0:00–0:03　响度 -\d+\.\d dB，峰值 -\d+\.\d dB，无声 0:02–0:03$")
        self.assertRegex(second, r"^0:03–0:06　响度 -\d+\.\d dB，峰值 -\d+\.\d dB$")
        call = json.loads(re.search(r"^\{.*\}$", heard, re.M).group())
        self.assertEqual((call["runner"], call["args"]), ("python", ["tools/listen.py", draft, "0-6", "--piece", "3"]))
        self.assertRegex(self.host.call("listen_audio", film=draft, span="1-6", piece=3)[1], "^0:01–0:06　")  # too short a rest is not left alone

    def test_a_wrong_call_says_what_is_wrong(self):
        for tool, arguments, reason in (
            ("view_film", {"film": 99}, "no film 99"),
            ("view_film", {"film": 1, "span": "0:05-0:09"}, "ends at 0:06"),
            ("view_film", {"film": 1, "span": "soon"}, "Write 1:41-1:52"),
            ("view_film", {"film": "运气的形状"}, "neither the number of a film"),
            ("view_film", {"film": "../somewhere.mp4"}, "inside the project"),
            ("view_film", {"film": sys.executable}, "inside the project"),
            ("listen_audio", {"film": ".local/tmp/mute.mp4"}, "no sound"),
            ("search_library", {"query": " "}, "Say what"),
        ):
            with self.subTest(arguments):
                wrong, text, pictures = self.host.call(tool, **arguments)
                self.assertTrue(wrong)
                self.assertFalse(pictures)
                self.assertIn(reason, text)

    def test_while_the_library_is_away_it_says_so_and_starts_no_empty_one(self):
        home, away = self.project / ".local/creative", self.project / ".local/away"
        home.rename(away)
        try:
            for tool, arguments in (("search_library", {"query": "落珠"}), ("view_film", {"film": 1}), ("listen_audio", {"film": "1"})):
                with self.subTest(tool):
                    wrong, text, _ = self.host.call(tool, **arguments)
                    self.assertTrue(wrong)
                    self.assertIn("There is no library", text)
            draft = self.draft.relative_to(self.project).as_posix()
            for tool in ("view_film", "listen_audio"):  # a file is enough for these
                self.assertFalse(self.host.call(tool, film=draft, span="0-3")[0])
            self.assertFalse(home.exists())
        finally:
            away.rename(home)
        self.assertIn("高尔顿板", self.host.call("search_library", query="落珠")[1])  # and goes on when it is back

    def test_both_hosts_start_the_same_server(self):
        config = tomllib.loads((PROJECT / ".codex/config.toml").read_text(encoding="utf-8"))
        self.assertGreater(config["mcp_optional_startup_grace_ms"], 1000)
        codex = config["mcp_servers"]["videomakeagent"]
        self.assertEqual((codex["command"], codex["args"]), (ENTRY["command"], ENTRY["args"]))
        self.assertEqual((ENTRY["alwaysLoad"], codex["omit_tools_from"]), (True, ["deferred"]))  # or the model would have to search before it knew that it has them

    def test_search_can_focus_on_a_film_or_fetch_one_note_with_its_source(self):
        wrong, result, _ = self.host.call("search_library", query="落珠", film=1)
        self.assertFalse(wrong)
        self.assertIn("高尔顿板", result)
        self.assertTrue(self.host.call("search_library", query="落珠", film=42)[0])
        path = self.project / ".local/creative/经验.md"
        path.write_text("## 片甲\n\n### 8 · 经验 · 2026-12-26\n\n节奏变化\n\n出处：测试记录\n", encoding="utf-8")
        wrong, result, _ = self.host.call("search_library", query="#8")
        self.assertFalse(wrong)
        self.assertIn("出处：测试记录", result)


if __name__ == "__main__":
    unittest.main()
