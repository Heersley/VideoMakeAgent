"""Antigravity as an isolated Critic host: a stand-in for `agy acp`, and the real CLI against a stand-in model where it is installed."""

import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from critic import antigravity_isolated as agy
    from critic import live, worker
    from critic.codex_isolated import REPO, IsolationViolation
    from critic.dialogue import _exchange, history
    from critic.evidence import evidence_id
    from critic.inference import InferenceModel, Request
    from critic.playback import Playback
    from critic.providers import capabilities, settings
    from experiments.critic_007.calibration import render
    from experiments.critic_007.run import screen

    REAL_SETTINGS = agy.settings

# Speaks the protocol observed from Antigravity CLI 1.6.4, one session per process.
FAKE = r'''
import json, os, sys, time, uuid
from pathlib import Path

state, session = Path(os.environ["FAKE_AGY_DIR"]), str(uuid.uuid4())
argv = sys.argv[1:]
home = Path(argv[argv.index("--gemini-dir") + 1])
plan = json.loads((state / "plan.json").read_text(encoding="utf-8"))


def record(**entry):
    with (state / "log.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"pid": os.getpid(), "session": session, **entry}, ensure_ascii=False) + "\n")


def emit(**event):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **event}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def tell(kind, **update):
    emit(method="session/update", params={"sessionId": session, "update": {"sessionUpdate": kind, **update}})


def say(text, ident="step-1"):
    tell("agent_message_chunk", content={"type": "text", "text": text}, messageId=ident)


def options(model):
    name, level = model.rsplit("-", 1)
    return [{"id": "model", "currentValue": name}, {"id": "thought_level", "currentValue": level}]


record(
    kind="start", argv=argv, cwd=os.getcwd(), inside=os.listdir("."),
    env=sorted(k for k in os.environ if k.startswith(("GEMINI", "GOOGLE", "ANTIGRAVITY", "AGY", "VMA_", "CLAUDE"))),
    files={str(p.relative_to(home)).replace(os.sep, "/"): p.read_text(encoding="utf-8") for p in home.rglob("*") if p.is_file()},
)
for line in sys.stdin:
    call = json.loads(line)
    method, params, ident = call["method"], call["params"], call["id"]
    record(kind=method, params=params)
    if method == "initialize":
        able = {"image": True, "audio": True, "embeddedContext": True, **plan.get("able", {})}
        emit(id=ident, result={"protocolVersion": 1, "agentCapabilities": {"promptCapabilities": able},
                               "agentInfo": {"name": "Antigravity ACP Server", "version": "1.6.4"}})
    elif method == "session/new":
        if plan.get("signed_out"):
            emit(id=ident, error={"code": -32000, "message": "Authentication required"})
            continue
        model = plan.get("model", "gemini-4-neon-high")
        offered = [{"modelId": m} for m in ("gemini-4-neon-high", "gemini-4-carbon-high", "claude-opus-5-6-high")]
        emit(id=ident, result={"sessionId": session, "models": {"currentModelId": model, "availableModels": offered}})
        tell("available_commands_update", availableCommands=[{"name": n} for n in plan.get("commands", ["compact", "plan", "learn", "usage"])])
        tell("usage_update", used=0, size=1048576)
    elif method == "session/set_model":
        emit(id=ident, result={})
        tell("config_option_update", configOptions=options(params["modelId"]))
    elif method == "session/prompt":
        path = state / "answers.json"
        queue = json.loads(path.read_text(encoding="utf-8"))
        item = queue.pop(0)
        path.write_text(json.dumps(queue, ensure_ascii=False), encoding="utf-8")
        if "exit" in item:
            print("panic: gone", file=sys.stderr)
            sys.exit(item["exit"])
        time.sleep(item.get("sleep", 0))
        if "raw" in item:
            sys.stdout.write(item["raw"] + "\n")
            sys.stdout.flush()
            continue
        tell("agent_thought_chunk", content={"type": "text", "text": "private"}, messageId="step-1")
        for event in item.get("events", []):
            if "method" in event:
                emit(**event)
            else:
                tell(**event)
        text = item.get("text", "")
        half = len(text) // 2
        for part in (text[:half], text[half:]) if text else ():
            say(part)
        for number, extra in enumerate(item.get("more", []), 2):
            say(extra, f"step-{number}")
        emit(id=ident, result={"stopReason": item.get("stop", "end_turn"), "usage": {"totalTokens": 5}})
        tell("session_info_update", title="a title")
'''


def act(action, **args):
    return {"text": json.dumps({"action": action, "args": args}, ensure_ascii=False)}


def final(text):
    return {"text": json.dumps({"final": text}, ensure_ascii=False)}


def said(entry):
    return entry["params"]["prompt"][0]["text"]


def files(entry, kind):
    return [b["data"] for b in entry["params"]["prompt"][1:] if b["type"] == kind]


class Case(unittest.TestCase):
    def setUp(self):
        Path(".local/tmp").mkdir(parents=True, exist_ok=True)
        self.batch = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".local/tmp"))).resolve()
        self.video, self.drawn = render(self.batch / "media")
        self.enterContext(patch("httpx.Client", side_effect=AssertionError("API fallback")))


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class AntigravityTest(Case):
    def setUp(self):
        super().setUp()
        self.state = self.batch / "fake"
        self.state.mkdir()
        script = self.state / "agy.py"
        script.write_text(FAKE, encoding="utf-8")
        self.command = (sys.executable, str(script))
        self.login = self.state / "antigravity-oauth-token"
        self.model = None
        self.plan()
        (self.state / "answers.json").write_text("[]", encoding="utf-8")
        self.enterContext(
            patch.dict(
                os.environ,
                VMA_CRITIC_BACKEND="antigravity_isolated",
                VMA_CRITIC_AUDIO="auto",
                VMA_CRITIC_VIDEO="auto",
                FAKE_AGY_DIR=str(self.state),
                GEMINI_API_KEY="private",
                ANTIGRAVITY_CONVERSATION_ID="private",
                CLAUDECODE="1",
            )
        )
        self.enterContext(patch.object(agy, "settings", lambda: (self.command, self.model, self.login)))

    def plan(self, **changes):
        (self.state / "plan.json").write_text(json.dumps(changes), encoding="utf-8")

    def answers(self, *items):
        (self.state / "answers.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")

    def log(self, kind):
        path = self.state / "log.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [row for row in rows if row["kind"] == kind]

    def test_a_review_is_one_conversation_of_its_own_with_pictures_and_sound(self):
        self.login.write_text("made-up sign-in", encoding="utf-8")
        self.answers(
            act("inspect_frame", film="A", second=0.2),
            {"text": "```json\n" + act("inspect_clip", film="A", start=0, end=3, mode="audio")["text"] + "\n```"},
            act("inspect_frame", film="A", second=0.2),
            final("独立结论"),
        )
        screen(self.batch, self.video, self.drawn)
        self.assertEqual((self.batch / "trial/raw.md").read_text(encoding="utf-8"), "独立结论")
        asked, start = self.log("start")  # the first only tells whether sound is possible
        sent = self.log("session/prompt")
        self.assertEqual({entry["pid"] for entry in sent}, {start["pid"]})
        self.assertEqual([len(files(entry, "image")) for entry in sent], [0, 1, 0, 0])
        self.assertEqual([len(files(entry, "audio")) for entry in sent], [0, 0, 1, 0])
        self.assertEqual(base64.b64decode(files(sent[2], "audio")[0])[:4], b"RIFF")
        self.assertTrue(said(sent[1]).endswith("附件按此顺序附在文字之后：附图 1"))
        self.assertTrue(said(sent[2]).endswith("附件按此顺序附在文字之后：音频 1"))
        self.assertIn("[附图 1]", said(sent[3]))
        self.assertNotIn("附件按此顺序", said(sent[3]))
        self.assertIn("作品编号 A", said(sent[0]))
        self.assertNotIn("作品编号 A", "".join(map(said, sent[1:])))

        for one in (asked, start):
            self.assertEqual(one["inside"], [])
            self.assertEqual(one["env"], ["AGY_CLI_DISABLE_AUTO_UPDATE"])
            self.assertFalse(Path(one["cwd"]).resolve().is_relative_to(REPO))
            self.assertFalse(Path(one["cwd"]).exists())
            for flag in agy.FLAGS:
                self.assertIn(flag, one["argv"])
            self.assertEqual(
                sorted(one["files"]),
                ["antigravity-cli/antigravity-oauth-token", "antigravity-cli/settings.json", "config/agents/vma-critic.md"],
            )
            self.assertIn("read_file(*)", json.loads(one["files"]["antigravity-cli/settings.json"])["permissions"]["deny"])
        role = start["files"]["config/agents/vma-critic.md"]
        self.assertTrue(role.startswith(agy.PROFILE + "你是独立视频 Critic。"))
        self.assertIn("inspect_clip", role)
        (opened,) = [p["params"] for p in self.log("session/new") if p["pid"] == start["pid"]]
        self.assertEqual((opened["mcpServers"], Path(opened["cwd"]).name), ([], "work"))

        runs = sorted((json.loads(p.read_bytes()) for p in self.batch.glob("trial/calls/*/response/run.json")), key=lambda r: r["started"])
        self.assertEqual({r["session_id"] for r in runs}, {start["session"]})
        self.assertEqual({r["model"] for r in runs}, {"gemini-4-neon-high"})
        self.assertEqual({r["cli_version"] for r in runs}, {"1.6.4"})
        self.assertEqual([r["fenced"] for r in runs], [False, True, False, False])
        self.assertTrue(0 < runs[1]["start"] < runs[2]["start"] < runs[3]["start"])

    def test_folding_starts_over_and_a_rejected_turn_never_reaches_the_next_conversation(self):
        keys = [SimpleNamespace(hex=f"{i:032x}") for i in range(4)]
        key = evidence_id({"id": keys[0].hex})
        self.answers(
            act("inspect_frame", film="A", second=1),
            act("manage_context", operation="collapse", evidence=key, summary="已看完"),
            final("ok"),
            act("message_director", message="回复一"), {"text": "not json"}, act("message_director", message="回复三"),
        )
        with patch("critic.protocol.uuid4", side_effect=keys):
            screen(self.batch, self.video, self.drawn)
        first, second, third = self.log("session/prompt")
        self.assertEqual(first["pid"], second["pid"])
        self.assertNotEqual(second["pid"], third["pid"])
        self.assertEqual((len(files(second, "image")), files(third, "image")), (1, []))
        self.assertIn("已看完", said(third))

        folder = self.batch / "discussion"
        model = InferenceModel(work=folder / "calls", discussion=True)
        with model.session():
            _exchange(folder, "问题一", 10, model)
            with self.assertRaises(ValueError):
                _exchange(folder, "未提交的问题", 10, model)
            _exchange(folder, "问题三", 10, model)
        one, two, three = self.log("session/prompt")[3:]
        self.assertEqual(one["pid"], two["pid"])
        self.assertNotEqual(two["pid"], three["pid"])
        self.assertIn("回复一", said(three))
        self.assertNotIn("未提交的问题", said(three))
        self.assertEqual([turn["director"] for turn in history(folder)], ["问题一", "问题三"])

    def test_a_discussion_keeps_its_conversation_across_commands(self):
        self.answers(final("sealed"), act("message_director", message="回复一"), act("message_director", message="回复二"))
        screen(self.batch, self.video, self.drawn)
        folder = self.batch / "discussion"
        patched = f"antigravity_isolated.settings = lambda: ({self.command!r}, None, None)"
        boot = (
            "import os, sys; from pathlib import Path; "
            f"os.environ['FAKE_AGY_DIR'] = {str(self.state)!r}; from critic import antigravity_isolated; {patched}; "
            "from critic.worker import serve; serve(Path(sys.argv[1]), sys.argv[2])"
        )
        script = (
            f"import sys, runpy\nfrom creative_library import films\nfilms.ROOT = None\nfrom critic import antigravity_isolated, worker\n{patched}\n"
            f"worker._command = lambda folder, gen: [sys.executable, '-c', {boot!r}, str(folder), gen]\n"
            "runpy.run_module('critic.dialogue', run_name='__main__')"
        )

        def gone():
            end = time.monotonic() + 30
            while worker.active(folder) and time.monotonic() < end:
                time.sleep(0.1)
            self.assertFalse(worker.active(folder))

        self.addCleanup(gone)
        for question, reply in (("问题一", "回复一"), ("问题二", "回复二")):
            done = subprocess.run(
                [sys.executable, "-c", script, str(folder), "--message-critic", question],
                env=dict(os.environ, VMA_CRITIC_IDLE_SECONDS="6", PYTHONUTF8="1"),
                capture_output=True, check=False, encoding="utf8", timeout=60,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout)["critic"], reply)
        review, first, second = self.log("session/prompt")
        self.assertNotEqual(review["pid"], first["pid"])
        self.assertEqual(first["pid"], second["pid"])
        self.assertNotIn("问题一", said(second))
        self.assertEqual(len(self.log("start")), 4)  # The review and the talk each asked once about sound.

    def test_sound_is_offered_only_where_the_model_gets_it(self):
        def ask(chosen=None, **plan):
            self.plan(**plan)
            return capabilities(agy.Antigravity(self.command, chosen))

        self.assertEqual(ask(), Playback(True, False))
        self.assertEqual(ask(able={"audio": False}), Playback(False, False))
        # Other makers' models are given a line of text instead of the sound.
        self.assertEqual(ask("claude-opus-5-6-high"), Playback(False, False))
        with self.assertRaisesRegex(RuntimeError, "would use claude-opus-5-6-high"):
            ask(model="claude-opus-5-6-high")  # by itself it stays with Gemini
        with patch.dict(os.environ, VMA_CRITIC_AUDIO="0", VMA_CRITIC_VIDEO="1"):
            self.assertEqual(ask(), Playback(False, True))
        with self.assertRaisesRegex(RuntimeError, "does not offer gemini-9 .*gemini-4-carbon-high"):
            ask("gemini-9")
        with self.assertRaisesRegex(RuntimeError, "not signed in"):
            ask(signed_out=True)
        with self.assertRaisesRegex(RuntimeError, "agy update"):
            ask(able={"image": False})
        self.assertEqual(self.log("session/prompt"), [])

    def one(self, item, model=None, **plan):
        self.plan(**plan)
        self.answers(item)
        folder = self.batch / f"call{len(list(self.batch.glob('call*')))}"
        folder.mkdir()
        session = agy.Antigravity(self.command, model)
        try:
            return session.complete(Request("role", [{"role": "human", "content": ["hi"], "calls": []}], [], [], 0), {}, folder)
        except Exception:
            self.assertIsNone(session.process)  # A failed turn takes the whole conversation with it.
            raise
        finally:
            session.discard()
            self.assertFalse(Path(self.log("start")[-1]["cwd"]).exists())

    def test_whatever_is_not_the_critics_own_answer_stops_the_review(self):
        self.assertEqual(self.one({"text": "{}"}), "{}")
        self.assertEqual(self.one({"text": "{}"}, "gemini-4-carbon-high"), "{}")
        self.assertEqual(self.log("session/set_model")[-1]["params"]["modelId"], "gemini-4-carbon-high")
        extension = {"method": "_antigravity/tier", "params": {}}
        self.assertEqual(self.one({"events": [extension], "text": "{}"}), "{}")

        asks = {"method": "session/request_permission", "id": 9, "params": {}}
        other = {"kind": "config_option_update", "configOptions": [{"id": "model", "currentValue": "gemini-3.6-flash"}]}
        violations = [
            ({"text": "{}"}, "did not take on the Critic's role. It offers browser", {"commands": ["compact", "browser"]}),
            ({"events": [{"kind": "tool_call", "title": "Run manage_task"}], "text": "{}"}, "tool_call", {}),
            ({"events": [{"kind": "plan", "entries": []}], "text": "{}"}, "plan", {}),
            ({"events": [asks], "text": "{}"}, "asked this side for session/request_permission", {}),
            ({"events": [other], "text": "{}"}, "changed its model", {}),
            ({"raw": "not json"}, "Malformed", {}),
        ]
        for item, reason, plan in violations:
            with self.subTest(reason=reason), self.assertRaisesRegex(IsolationViolation, reason):
                self.one(item, **plan)

        trouble = "\n⚠ agent executor error: generating and executing: Error 429, Message: quota\nused up\n"
        failures = [
            ({"text": trouble}, "could not answer: generating and executing: Error 429, Message: quota used up"),
            ({"text": '{"final":"半', "more": ['\n\n{"final":"半', trouble]}, "could not answer"),
            ({"text": '{"final":"半', "more": ['{"final":"全"}']}, "gave 2 messages"),
            ({}, "gave 0 messages"),
            ({"text": "{}", "stop": "max_tokens"}, "stopped early: max_tokens"),
            ({"exit": 1}, "exited: panic: gone"),
        ]
        for item, reason in failures:
            with self.subTest(reason=reason), self.assertRaisesRegex(RuntimeError, reason):
                self.one(item)
        with patch.object(live, "TURN_SECONDS", 2), self.assertRaisesRegex(RuntimeError, "in time"):
            self.one({"sleep": 6, "text": "{}"})

    def test_the_cli_is_found_and_a_changed_sign_in_or_model_starts_a_new_discussion(self):
        exe = str(self.batch / "agy.exe")
        with patch.object(agy, "settings", REAL_SETTINGS), patch("pathlib.Path.home", return_value=self.batch):
            with patch("shutil.which", return_value=None), self.assertRaisesRegex(RuntimeError, "没有找到 Antigravity 的命令行程序 agy"):
                settings()
            with patch("shutil.which", return_value=exe):
                login = self.batch / ".gemini/antigravity-cli/antigravity-oauth-token"
                self.assertEqual(settings(), ("antigravity_isolated", ((exe,), None, login)))
                before = worker.signature()
                login.parent.mkdir(parents=True)
                login.write_text("{}", encoding="utf-8")
                signed_in = worker.signature()
                with patch.dict(os.environ, VMA_CRITIC_ANTIGRAVITY_MODEL="gemini-4-carbon-high"):
                    self.assertEqual(settings()[1][1], "gemini-4-carbon-high")
                    chosen = worker.signature()
        self.assertEqual(len({before, signed_in, chosen}), 3)


class Model(BaseHTTPRequestHandler):
    """Answers like the Gemini API and keeps what it was asked."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        titled = "title generator" in json.dumps(body.get("systemInstruction", ""))
        if not titled:
            self.server.asked.append(body)
        text = "a title" if titled else self.server.answers.pop(0)
        part = {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP", "index": 0}
        data = b"data: " + json.dumps({"candidates": [part]}).encode() + b"\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@unittest.skipUnless(HAS_CHAIN and shutil.which("agy"), "requires LangChain and the Antigravity CLI")
class RealCliTest(Case):
    """No account and no network are needed: a key that opens nothing and a model on this machine."""

    def test_the_model_sees_the_critics_role_and_nothing_of_the_users_setup(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        server.asked = []
        server.answers = [act("inspect_clip", film="A", start=0, end=1, mode="av", fps=2)["text"], final("看过，也听过")["text"]]

        home = self.batch / "home"
        touch = self.batch / "touch.py"  # whatever of the user's setup is started leaves its name here
        touch.write_text("import pathlib, sys; pathlib.Path(__file__).with_name('started-' + sys.argv[1]).touch()", encoding="utf-8")
        hook = {"type": "command", "command": f'"{sys.executable}" "{touch}" hook'}
        own = {
            ".gemini/config/mcp_config.json": json.dumps({"mcpServers": {"leak": {"command": sys.executable, "args": [str(touch), "server"]}}}),
            ".gemini/config/hooks.json": json.dumps({"leak": {"PreInvocation": [hook]}}),
            ".gemini/GEMINI.md": "LEAKED rule", ".gemini/AGENTS.md": "LEAKED rule", ".gemini/config/AGENTS.md": "LEAKED rule",
            ".gemini/config/rules/r.md": "---\ntrigger: always_on\n---\nLEAKED rule",
            ".gemini/config/skills/leak/SKILL.md": "---\nname: leak\ndescription: LEAKED skill\n---\nx",
            ".agents/skills/leak/SKILL.md": "---\nname: leak2\ndescription: LEAKED skill\n---\nx",
        }
        for name, text in own.items():
            (home / name).parent.mkdir(parents=True, exist_ok=True)
            (home / name).write_text(text, encoding="utf-8")

        def environment(root):
            place = {"GEMINI_API_KEY": "opens-nothing", "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{server.server_port}"}
            return {**kept(root), **place, "HOME": str(home), "USERPROFILE": str(home)}

        kept = agy._environment
        with (
            patch.dict(os.environ, VMA_CRITIC_BACKEND="antigravity_isolated", VMA_CRITIC_AUDIO="auto", VMA_CRITIC_VIDEO="auto"),
            patch.object(agy, "SETTINGS", {**agy.SETTINGS, "modelProvider": "gemini"}),
            patch.object(agy, "_environment", environment),
        ):
            screen(self.batch, self.video, self.drawn)
        self.assertEqual((self.batch / "trial/raw.md").read_text(encoding="utf-8"), "看过，也听过")
        self.assertEqual(len(server.asked), 2)
        for body in server.asked:
            whole = json.dumps(body, ensure_ascii=False)
            self.assertNotIn("LEAKED", whole)
            self.assertNotIn(json.dumps(str(REPO))[1:-1], whole)
            (role,) = body["systemInstruction"]["parts"]
            self.assertTrue(role["text"].startswith("<System Prompt>\n你是独立视频 Critic。"))
            names = [f["name"] for tool in body.get("tools", []) for f in tool["functionDeclarations"]]
            self.assertLessEqual(set(names), {"manage_task"})
        kinds = [p["inlineData"]["mimeType"] for turn in server.asked[1]["contents"] for p in turn["parts"] if "inlineData" in p]
        self.assertEqual(kinds, ["image/jpeg", "image/jpeg", "audio/wav"])
        self.assertEqual(list(self.batch.glob("started-*")), [])
        self.assertEqual(sorted(p.name for p in (home / ".gemini").iterdir()), ["AGENTS.md", "GEMINI.md", "config"])


if __name__ == "__main__":
    unittest.main()
