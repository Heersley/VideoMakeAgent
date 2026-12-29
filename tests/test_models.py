"""Who directs and who reviews: the pairing, the user's consent and their own API. No program is started and nothing leaves this machine."""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from critic import selection
from critic.selection import SelectionError, load_env, resolve
from studio import models

ROOT = Path(__file__).resolve().parents[1]
HAS_CHAIN = importlib.util.find_spec("langchain") is not None
ADDRESS = "https://vision.example.com/v1/chat/completions"


class ModelsTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        ours = ("VMA_", "CODEX_", "CLAUDE", "ANTIGRAVITY_", "DSH_", "DEEPSEEK_")
        self.enterContext(patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.startswith(ours)}, clear=True))
        (self.folder / "auth.json").write_text("{}", encoding="utf-8")
        os.environ["CODEX_HOME"] = str(self.folder)
        # Every program seems to be here. Whether one of them starts is another matter.
        which = shutil.which
        self.enterContext(patch("shutil.which", side_effect=lambda name: str(self.folder / f"{name}.exe") if name in ("claude", "codex", "agy") else which(name)))

    def service(self, spec=None):
        return resolve(spec, folder=self.folder).service

    def test_the_critic_comes_from_the_directors_own_maker(self):
        for name in selection.PROGRAMS:
            with self.subTest(name), patch.dict(os.environ, {selection.MARKS[name]: "1"}):
                self.assertEqual(self.service(), name)
        with patch.dict(os.environ, {mark: "1" for mark in selection.MARKS.values()}):  # one host started inside another
            with self.assertRaisesRegex(SelectionError, "没有自带独立审片"):
                self.service()
            os.environ["VMA_DIRECTOR"] = "codex"
            self.assertEqual(self.service(), "codex")

    def test_an_agent_nobody_knows_is_told_what_the_user_can_pick(self):
        with patch("subprocess.Popen", side_effect=AssertionError("started a program")):
            for host in ("", "workbuddy"):
                with patch.dict(os.environ, VMA_DIRECTOR=host), self.assertRaises(SelectionError) as stop:
                    self.service()
                for offer in ("claude、codex、antigravity", "登录和额度没有核实", "models deepseek", "models api", "models off", "由用户选"):
                    self.assertIn(offer, selection.explain(stop.exception))

    def test_another_service_sees_nothing_before_the_user_has_agreed(self):
        os.environ["CLAUDECODE"] = "1"
        for attempt in (self.service, lambda spec: models.choose(self.folder, spec)):
            with self.assertRaisesRegex(SelectionError, "还没有同意让 codex .*\n.*models allow codex"):
                attempt("codex:some-model")
        self.assertFalse((self.folder / selection.KEPT).exists())
        models.allow(self.folder, "codex:some-model")
        self.assertEqual((self.service("codex"), self.service()), ("codex", "claude"))  # for one review only
        self.assertEqual(self.service("claude:opus"), "claude")  # another model of the same service is no news
        with self.assertRaisesRegex(SelectionError, "同意让 antigravity"):
            self.service("antigravity")

        models.choose(self.folder, "codex:some-model")
        self.assertEqual(resolve(folder=self.folder).spec, "codex:some-model")
        with patch.dict(os.environ, VMA_DIRECTOR="antigravity"):
            self.assertEqual(self.service(), "codex")  # the Director moved, and the user's choice stands
            models.choose(self.folder, "auto")
            self.assertEqual(self.service(), "antigravity")
        models.choose(self.folder, "codex")
        models.deny(self.folder, "codex")
        self.assertEqual(self.service(), "claude")
        with self.assertRaisesRegex(SelectionError, "还没有同意"):
            self.service("codex")
        with self.assertRaisesRegex(SelectionError, "导演自己这一家"):
            models.deny(self.folder, "claude")

    def test_reviews_can_be_switched_off(self):
        os.environ["CLAUDECODE"] = "1"
        models.choose(self.folder, "off")
        with self.assertRaisesRegex(SelectionError, "不做独立审片"):
            self.service()
        self.assertEqual(models.look(self.folder)["problem"], None)
        self.assertEqual(self.service("claude"), "claude")  # asked for by name
        models.choose(self.folder, "auto")
        self.assertEqual(self.service(), "claude")

    def test_the_users_own_api_stands_in_their_own_file(self):
        page = self.folder / ".env"
        page.write_text("OTHER=1\n", encoding="utf-8")
        for _ in range(2):
            with self.assertRaisesRegex(SelectionError, "请用户本人打开"):
                models.choose(self.folder, "api")
        blank = models.BLANKS["api"][1]
        self.assertEqual(page.read_text(encoding="utf-8"), "OTHER=1\n\n" + blank)
        filled = blank.replace("URL=", f"URL={ADDRESS}").replace("MODEL=", "MODEL=seer").replace("KEY=", "KEY='sec$ret'")
        page.write_text(filled + "DEEPSEEK_API_KEY=other-secret\n", encoding="utf-8-sig")  # as Notepad saves it

        with patch.dict(os.environ):
            load_env(self.folder)
            models.choose(self.folder, "api")  # they have put their key there, and that says it all
            choice = resolve(folder=self.folder)
            self.assertEqual((choice.service, choice.model, choice.key), (f"api@{ADDRESS}", "seer", "sec$ret"))
            self.assertEqual(os.environ["DEEPSEEK_API_KEY"], "other-secret")  # for LangChain's own packages
            out = io.StringIO()
            with redirect_stdout(out):
                models.describe(models.look(self.folder))
            shown = [out.getvalue(), repr(choice), json.dumps(choice.record()), json.dumps(models.look(self.folder)), (self.folder / selection.KEPT).read_text(encoding="utf-8")]
            for text in shown[:4]:
                self.assertIn(ADDRESS, text)
            for text in shown:
                self.assertNotIn("sec$ret", text)
            with self.assertRaisesRegex(SelectionError, "密钥还在 .env 里"):
                models.deny(self.folder, "api")
        self.assertEqual(page.read_text(encoding="utf-8-sig"), filled + "DEEPSEEK_API_KEY=other-secret\n")

        with patch.dict(os.environ, VMA_CRITIC_URL=ADDRESS, VMA_CRITIC_MODEL="seer"):  # as DeepSeek Harness hands on what it read there
            load_env(self.folder)
            self.assertEqual(resolve(folder=self.folder).key, "sec$ret")
        with patch.dict(os.environ, VMA_CRITIC_URL="https://elsewhere.example.com/v1", VMA_CRITIC_MODEL="x"):
            load_env(self.folder)
            self.assertEqual(selection.parse("api").key, "")  # the key stays with its address
            with self.assertRaisesRegex(SelectionError, "还没有同意让 api@https://elsewhere.*\n.*models allow api，"):
                self.service("api")
            models.allow(self.folder, "api")
            self.assertEqual(self.service("api"), "api@https://elsewhere.example.com/v1")
            os.environ["VMA_CRITIC_URL"] = "https://third.example.com/v1"
            with self.assertRaisesRegex(SelectionError, "还没有同意"):  # agreed was to another address
                self.service("api")
            models.deny(self.folder, "api")
        self.assertEqual(selection.kept(self.folder), {"allowed": [], "critic": "auto"})

    def test_in_deepseek_harness_the_key_is_all_that_is_missing(self):
        page, url = self.folder / ".env", "https://api.deepseek.com/chat/completions"
        os.environ["DSH_SESSION_ID"] = "1"
        with self.assertRaisesRegex(SelectionError, "自己的密钥，还没有填.*models deepseek"):
            self.service()
        said = io.StringIO()
        with redirect_stdout(said):
            models.describe(models.look(self.folder))
        self.assertIn("导演　deepseek", said.getvalue())
        for _ in range(2):
            with self.assertRaisesRegex(SelectionError, "请用户本人打开 .*，填好 DeepSeek 的密钥"):
                models.choose(self.folder, "deepseek")
        self.assertEqual(page.read_text(encoding="utf-8"), models.BLANKS["deepseek"][1])
        page.write_text("DEEPSEEK_API_KEY=ds-secret\n", encoding="utf-8")
        with patch.dict(os.environ, DEEPSEEK_API_KEY="for-other-things"):
            load_env(self.folder)
            choice = resolve(folder=self.folder)  # nothing had to be chosen
            self.assertEqual((choice.service, choice.spec, choice.url, choice.key), ("deepseek", "deepseek:deepseek-flash", url, "ds-secret"))
            self.assertEqual(resolve(choice.record()["asked"], folder=self.folder), choice)  # a discussion finds them again
            self.assertNotIn("ds-secret", json.dumps(models.look(self.folder)))
            del os.environ["DSH_SESSION_ID"]
            os.environ["CLAUDECODE"] = "1"
            self.assertEqual((self.service(), self.service("deepseek")), ("claude", "deepseek"))  # the key was put there for this
        with patch.dict(os.environ, VMA_CRITIC_URL=url, VMA_CRITIC_MODEL="deepseek-flash", VMA_CRITIC_API_KEY="three-lines"):
            self.assertEqual((self.service("api"), resolve("deepseek", folder=self.folder).key), ("deepseek", "three-lines"))

        page.unlink()  # a key that lies in the environment for other things is no consent
        with patch.dict(os.environ, CLAUDECODE="1", DSH_SESSION_ID="", DEEPSEEK_API_KEY="for-other-things"):
            with self.assertRaisesRegex(SelectionError, "还没有同意让 deepseek .*\n.*models allow deepseek，"):
                self.service("deepseek")
            models.allow(self.folder, "deepseek")
            self.assertEqual(self.service("deepseek"), "deepseek")

    def test_an_older_python_is_told_what_it_lacks_only_when_there_is_something_to_read(self):
        with patch.dict(sys.modules, dotenv=None):
            load_env(self.folder)
            (self.folder / ".env").write_text("A=1", encoding="utf-8")
            with self.assertRaisesRegex(SelectionError, "pip install python-dotenv"):
                load_env(self.folder)
        (self.folder / ".env").write_text("A=1", encoding="utf-16")
        with self.assertRaisesRegex(SelectionError, "要存成 UTF-8"):
            load_env(self.folder)

    def test_what_is_no_address_or_model_is_refused_and_not_repeated(self):
        for address in ("http://vision.example.com/v1", "https://name:secret@example.com/v1", "https://example.com/v1?key=secret", "https://example.com/v1#secret",
                        'https://example.com/";echo secret', "example.com/v1", "https://", ""):
            with self.subTest(address), patch.dict(os.environ, VMA_CRITIC_URL=address, VMA_CRITIC_MODEL="seer"), self.assertRaises(SelectionError) as stop:
                selection.parse("api")
            self.assertNotIn("secret", str(stop.exception))
        with self.assertRaises(SelectionError) as stop:
            selection.parse("claude:sk-ant-secret")
        self.assertNotIn("secret", str(stop.exception))
        for spec in ("gpt", "langchain", "langchain:google_genai", "claude opus"):
            with self.subTest(spec), self.assertRaisesRegex(SelectionError, "不认识"):
                selection.parse(spec)
        self.assertEqual(selection.parse("langchain:google_genai:gemini-4").service, "langchain:google_genai")

    def test_invalid_api_addresses_stay_out_of_status_even_when_using_a_subscription(self):
        for address in ("https://name:secret@example.com/v1", "https://example.com/v1?key=secret",
                        "https://example.com/v1#secret", "https://example.com:secret/v1", "http://secret.example.com/v1"):
            with self.subTest(address), patch.dict(os.environ, CLAUDECODE="1", VMA_CRITIC_URL=address):
                status = models.look(self.folder)
                self.assertIsNone(status["api"])
                self.assertEqual(status["critic"]["service"], "claude")
                self.assertIsNone(status["problem"])
                with redirect_stdout(io.StringIO()) as output:
                    models.describe(status)
                for text in (output.getvalue(), json.dumps(status)):
                    self.assertNotIn("secret", text)
                    self.assertIn("VMA_CRITIC_URL", text)

    def test_a_file_that_cannot_be_read_stops_instead_of_falling_back(self):
        os.environ["CLAUDECODE"] = "1"
        page = self.folder / selection.KEPT
        page.parent.mkdir()
        for text in ("{", "[]", '{"critic": 3}', '{"allowed": "codex"}'):
            page.write_text(text, encoding="utf-8")
            with self.subTest(text), self.assertRaisesRegex(SelectionError, "读不懂"):
                self.service()

    def test_a_person_at_a_terminal_picks_from_a_list(self):
        said = io.StringIO()
        with redirect_stdout(said):
            for answer, chosen in (("", {}), ("3", {"allowed": ["codex"], "critic": "codex"}), ("claude:opus", {"allowed": ["claude", "codex"], "critic": "claude:opus"}),
                                   ("1", {"allowed": ["claude", "codex"], "critic": "auto"})):
                with patch("builtins.input", return_value=answer):
                    models.menu(self.folder)
                self.assertEqual(selection.kept(self.folder), chosen)
            with patch("builtins.input", return_value="9"), self.assertRaisesRegex(SelectionError, "不认识"):
                models.menu(self.folder)

    def test_every_host_shows_the_user_whom_they_let_in(self):
        for name, words in ((".claude/settings.json", "studio models allow"), ("studio/files/claude-settings.json", "videomakeagent models allow")):
            rules = json.loads((ROOT / name).read_text(encoding="utf-8"))["permissions"]
            self.assertIn(f"Bash(*{words} *)", rules["ask"])
            self.assertIn("Edit(.local/models.json)", rules["ask"])
            self.assertIn("Read(./.env)", rules["deny"])
        for name, words in ((".codex/rules/library.rules", '"-m", "studio", "models", "allow"'), ("studio/files/codex-library.rules", '"videomakeagent", "models", "allow"')):
            self.assertIn(words, (ROOT / name).read_text(encoding="utf-8"))
        for command, words in (([".agents/ask.py"], "python -m studio models allow codex"), (["-m", "studio", "ask"], "videomakeagent models allow codex")):
            for line, asks in ((words, True), (words.replace("allow codex", "--json"), False), (words.replace("allow codex", "auto"), False)):
                done = subprocess.run([sys.executable, "-B", *command], cwd=ROOT, capture_output=True, encoding="utf-8", input=json.dumps({"toolCall": {"args": {"CommandLine": line}}}))
                self.assertEqual(json.loads(done.stdout), {"decision": "force_ask", "reason": line} if asks else {})
        self.assertEqual(json.loads((ROOT / "studio/files/claude-settings.json").read_text(encoding="utf-8"))["env"], {"VMA_DIRECTOR": "claude"})
        self.assertEqual(tomllib.loads((ROOT / "studio/files/codex-config.toml").read_text(encoding="utf-8"))["shell_environment_policy"]["set"], {"VMA_DIRECTOR": "codex"})
        self.assertIn(".env", (ROOT / "studio/files/gitignore.txt").read_text(encoding="utf-8").split())


@unittest.skipUnless(HAS_CHAIN and os.name != "nt", "requires LangChain, and a script as the host's program")
class TwoCriticsTest(unittest.TestCase):
    """The commands as an Agent types them, in a folder of works. One Critic is a stand-in for Claude Code, the other an API on this machine."""

    def setUp(self):
        from PIL import ImageFont

        import studio.__main__ as studio
        from experiments.critic_005.run import render
        from tests.test_claude_isolated import FAKE
        from tests.test_inference import Endpoint

        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder, self.bin = home / "我的 影片", home / "bin"
        self.bin.mkdir()
        studio.init(self.folder)
        render(self.folder / "Film/样片", False, ImageFont.load_default(24))
        (self.bin / "claude").write_text(f"#!{sys.executable}\n" + FAKE.replace('os.environ["FAKE_CLAUDE_DIR"]', repr(str(self.bin))), encoding="utf-8")
        (self.bin / "claude").chmod(0o755)
        self.api = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        self.api.requests, self.api.answers = [], []
        self.api.handle_error = lambda *_: None  # without an answer left it hangs up, which is meant
        self.addCleanup(self.api.server_close)
        self.addCleanup(self.api.shutdown)
        threading.Thread(target=self.api.serve_forever, args=(0.05,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.api.server_port}/v1/chat/completions"

    def call(self, *args, code=0):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("VMA_", "CODEX_", "CLAUDE", "ANTIGRAVITY_"))}
        env |= {"CLAUDECODE": "1", "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "PYTHONPATH": str(ROOT), "PYTHONUTF8": "1", "VMA_CRITIC_IDLE_SECONDS": "1"}
        done = subprocess.run([sys.executable, "-B", "-m", "studio", *args], cwd=self.folder, env=env, capture_output=True, encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout if code == 0 else done.stderr

    def answers(self, *lines, api=False):
        if api:
            self.api.answers = [{"content": json.dumps(line)} for line in lines]
        else:
            (self.bin / "answers.json").write_text(json.dumps([{"text": json.dumps(line)} for line in lines]), encoding="utf-8")

    def test_a_second_critic_joins_the_talk_or_starts_afresh(self):
        film = ("Film/样片/clip.mp4", "Film/样片/drawn.json")
        look = {"action": "inspect_frame", "args": {"film": "A", "second": 1}}
        say = lambda text: {"action": "message_director", "args": {"message": text}}
        first, talk = ".local/reviews/片名_V1", ".local/reviews/片名_V1/discussion"

        # The Director's own service has no answer: the user hears why and what there is, and nobody else is asked.
        (self.bin / "answers.json").write_text(json.dumps([{"events": [{"type": "result", "subtype": "success", "is_error": True, "result": "You've hit your limit"}]}]), encoding="utf-8")
        said = self.call("review", ".local/reviews/片名_V0", *film, code=1)
        for words in ("did not answer: You've hit your limit", "由用户选", "不会自动换成别家"):
            self.assertIn(words, said)
        self.assertNotIn("Traceback", said)
        self.assertIn("换一个批次名字", self.call("review", ".local/reviews/片名_V0", *film, code=1))

        self.answers(look, {"final": "第一位的评语"}, say("第一位的回答"))
        self.call("review", first, *film)
        verdict = (self.folder / first / "trial/raw.md").read_bytes()
        reply = json.loads(self.call("discuss", talk, "--message-critic", "导演的问题"))
        self.assertEqual((reply["critic"], reply["reviewer"]["service"], "note" in reply), ("第一位的回答", "claude", False))

        # Somebody else joins in: not before the user has set it up and agreed, and then with everything that was said.
        self.assertIn("请用户本人打开", self.call("models", "api", code=1))
        own = f"VMA_CRITIC_URL={self.url}\nVMA_CRITIC_MODEL=seer\n"
        (self.folder / ".env").write_text(own, encoding="utf-8")
        self.assertIn("还没有同意", self.call("discuss", talk, "--critic", "api", "--message-critic", "你怎么看", code=1))
        self.assertEqual(self.api.requests, [])
        (self.folder / ".env").write_text(own + "VMA_CRITIC_API_KEY=test-only-secret\n", encoding="utf-8")
        self.answers(say("第二位的回答"), say("第二位接着说"), api=True)
        reply = json.loads(self.call("discuss", talk, "--critic", "api", "--message-critic", "你怎么看"))
        self.assertEqual((reply["critic"], reply["reviewer"]["service"]), ("第二位的回答", f"api@{self.url}"))
        self.assertIn("不算独立意见", reply["note"])
        self.assertEqual(json.loads(self.call("discuss", talk, "--message-critic", "请接着说"))["critic"], "第二位接着说")  # whoever spoke last
        heard = json.dumps(self.api.requests, ensure_ascii=False)
        for words in ("第一位的评语", "导演的问题", "第一位的回答"):
            self.assertIn(words, heard)
        self.assertEqual([turn["reviewer"]["service"].partition("@")[0] for turn in json.loads(self.call("discuss", talk, "--history"))], ["claude", "api", "api"])
        self.assertIn(f"## 第 2 轮 · api@{self.url} · seer", (self.folder / talk / "讨论.md").read_text(encoding="utf-8"))
        self.assertEqual((self.folder / first / "trial/raw.md").read_bytes(), verdict)

        # The same service from the beginning, in a batch of its own: it hears of nobody.
        self.api.requests.clear()
        self.answers(look, {"final": "第二位自己的评语"}, api=True)
        self.call("review", "--critic", "api", ".local/reviews/片名_V1_第二位", *film)
        heard = json.dumps(self.api.requests, ensure_ascii=False)
        self.assertIn("独立影评人", heard)
        for words in ("第一位", "导演的问题", "claude", "seer 是", "test-only-secret", "片名_V1", str(self.folder)):
            self.assertNotIn(words, heard)
        said = json.loads(self.call("discuss", ".local/reviews/片名_V1_第二位/discussion", "--review"))
        self.assertEqual((said["review"], said["reviewer"]["asked"]), ("第二位自己的评语", "api:seer"))
        said = self.call("discuss", talk, "--message-critic", "还在吗", code=1)  # the API hangs up
        self.assertIn(f"{self.url} cannot be reached", said)
        self.assertIn("由用户选", said)
        kept = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (self.folder / ".local").rglob("*") if p.is_file() and p.suffix in (".json", ".md", ".txt"))
        self.assertNotIn("test-only-secret", kept)


if __name__ == "__main__":
    unittest.main()
