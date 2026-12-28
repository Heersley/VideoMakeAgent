"""Claude Code as an isolated Critic host, driven through a persistent fake CLI process."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from PIL import ImageFont

    from critic import claude_isolated as cc
    from critic import live, worker
    from critic.codex_isolated import REPO, IsolationViolation, NoAnswer
    from critic.dialogue import _exchange, history, read_review
    from critic.evidence import evidence_id
    from critic.harness import ROLE
    from critic.inference import InferenceModel, Request
    from critic.playback import Playback
    from critic.providers import capabilities, settings
    from experiments.critic_005.run import render
    from experiments.critic_007.run import screen

    REAL_SETTINGS = cc.settings

# Speaks the stream-json protocol observed from Claude Code 2.1.348, one session per process.
FAKE = r'''
import json, os, sys, time, uuid
from pathlib import Path

state = Path(os.environ["FAKE_CLAUDE_DIR"])
session = str(uuid.uuid4())


def record(**entry):
    with (state / "log.jsonl").open("a", encoding="utf-8") as log:
        entry = {"pid": os.getpid(), "session": session, **entry}
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")


def emit(event):
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def answer():
    path = state / "answers.json"
    queue = json.loads(path.read_text(encoding="utf-8"))
    item = queue.pop(0)
    path.write_text(json.dumps(queue, ensure_ascii=False), encoding="utf-8")
    return item


model = "claude-sonnet-5-5" if "sonnet" in sys.argv else "claude-opus-5-5"
if (state / "stall").exists():
    time.sleep(30)  # Never read stdin, so a large request blocks the writer.
record(
    kind="start",
    argv=sys.argv[1:],
    cwd=os.getcwd(),
    env=sorted(k for k in os.environ if k.startswith(("ANTHROPIC", "CLAUDE", "VMA_", "DISABLE_"))),
    compaction=[os.environ.get("DISABLE_COMPACT"), os.environ.get("DISABLE_AUTO_COMPACT")],
)
init = {
    "type": "system", "subtype": "init", "cwd": os.getcwd(), "session_id": session,
    "tools": [], "mcp_servers": [], "model": model, "permissionMode": "default",
    "slash_commands": [], "apiKeySource": "none", "claude_code_version": "2.1.348",
    "skills": [], "plugins": [{"name": "cc-plugin-sec-default", "path": "builtin"}],
    "additional_directories": [],
}
turns = 0
for line in sys.stdin:
    message = json.loads(line)
    record(kind="message", message=message)
    item = answer()
    if "exit" in item:
        sys.exit(item["exit"])
    time.sleep(item.get("sleep", 0))
    for event in item.get("before", []):
        emit({"session_id": session, **event})
    if not turns and not item.get("no_init"):
        emit({**init, **item.get("init", {})})
    turns += 1
    if "raw" in item:
        sys.stdout.write(item["raw"] + "\n")
        sys.stdout.flush()
        continue
    if "events" in item:
        for event in item["events"]:
            emit({"session_id": session, **event})
        continue
    text = item["text"]
    ident = "msg_" + uuid.uuid4().hex
    emit({"type": "system", "subtype": "thinking_tokens", "estimated_tokens": 1,
          "session_id": session})
    for block in ({"type": "thinking", "thinking": ""}, {"type": "text", "text": text}):
        emit({"type": "assistant", "parent_tool_use_id": None, "session_id": session,
              "message": {"id": ident, "model": model, "role": "assistant",
                          "content": [block]}})
    emit({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"},
          "session_id": session})
    emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": turns,
          "permission_denials": [], "result": item.get("result", text), "session_id": session,
          "usage": {"input_tokens": 3, "output_tokens": 2}, "total_cost_usd": 0.01})
    for event in item.get("after", []):
        emit({"session_id": session, **event})
'''


def act(action, **args):
    return {"text": json.dumps({"action": action, "args": args}, ensure_ascii=False)}


def say(message):
    return act("message_director", message=message)


def final(text):
    return {"text": json.dumps({"final": text}, ensure_ascii=False)}


def images(entry):
    blocks = entry["message"]["message"]["content"]
    return [b["source"]["data"] for b in blocks if b["type"] == "image"]


def texts(entry):
    blocks = entry["message"]["message"]["content"]
    return "".join(b["text"] for b in blocks if b["type"] == "text")


def records(root):
    return sorted(
        (json.loads(p.read_bytes()) for p in root.glob("calls/*/response/run.json")),
        key=lambda row: row["started"],
    )


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class ClaudeSessionTest(unittest.TestCase):
    def setUp(self):
        Path(".local/tmp").mkdir(parents=True, exist_ok=True)
        self.batch = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".local/tmp"))).resolve()
        self.video = self.batch / "media/clip.mp4"
        self.drawn = self.video.with_name("drawn.json")
        render(self.video.parent, False, ImageFont.load_default(size=32))
        self.state = self.batch / "fake"
        self.state.mkdir()
        script = self.state / "claude.py"
        script.write_text(FAKE, encoding="utf-8")
        self.command = (sys.executable, str(script))
        (self.state / "answers.json").write_text("[]", encoding="utf-8")
        self.enterContext(
            patch.dict(
                os.environ,
                VMA_CRITIC_BACKEND="claude_isolated",
                VMA_CRITIC_CLAUDE_MODEL="opus",
                VMA_CRITIC_AUDIO="auto",
                VMA_CRITIC_VIDEO="auto",
                FAKE_CLAUDE_DIR=str(self.state),
                ANTHROPIC_API_KEY="private",
                CLAUDECODE="1",
                CLAUDE_CODE_SESSION_ID="private",
            )
        )
        self.enterContext(patch.object(cc, "settings", lambda: (self.command, "opus")))
        self.enterContext(patch("httpx.Client", side_effect=AssertionError("API fallback")))

    def answers(self, *items):
        path = self.state / "answers.json"
        queue = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps([*queue, *items], ensure_ascii=False), encoding="utf-8")

    def log(self, kind):
        path = self.state / "log.jsonl"
        if not path.exists():
            return []
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        return [row for row in rows if row["kind"] == kind]

    def test_review_keeps_one_session_and_appends_new_evidence(self):
        # 0.2 s precedes the subtitle (0.5-2.5 s), so its picture always differs from 1 s.
        # Repeating 1 s gives the identical picture, which is attached only once.
        self.answers(
            act("inspect_frame", film="A", second=0.2),
            act("inspect_frame", film="A", second=1),
            act("inspect_frame", film="A", second=1),
            final("独立结论"),
        )
        screen(self.batch, self.video, self.drawn)
        (start,), sent = self.log("start"), self.log("message")
        self.assertEqual({entry["pid"] for entry in sent}, {start["pid"]})
        self.assertEqual([len(images(entry)) for entry in sent], [0, 1, 1, 0])
        self.assertNotEqual(images(sent[1]), images(sent[2]))
        self.assertIn("[附图 2]", texts(sent[3]))
        self.assertIn("作品编号 A", texts(sent[0]))
        self.assertNotIn("作品编号 A", "".join(texts(entry) for entry in sent[1:]))
        for flag in cc.FLAGS:
            self.assertIn(flag, start["argv"])
        self.assertEqual(start["argv"][start["argv"].index("--model") + 1], "opus")
        prompt = start["argv"][start["argv"].index("--system-prompt-file") + 1]
        self.assertFalse(Path(prompt).exists())
        self.assertEqual(start["compaction"], ["1", "1"])
        kept = ("DISABLE_", "CLAUDE_CONFIG")
        self.assertFalse([k for k in start["env"] if not k.startswith(kept)])
        self.assertFalse(Path(start["cwd"]).resolve().is_relative_to(REPO))
        self.assertFalse(Path(start["cwd"]).exists())
        rows = records(self.batch / "trial")
        self.assertEqual(rows[0]["start"], 0)
        self.assertTrue(0 < rows[1]["start"] < rows[2]["start"] < rows[3]["start"])
        self.assertEqual([r["images_sent"] for r in rows], [0, 1, 1, 0])
        self.assertEqual(len({r["session_id"] for r in rows}), 1)
        self.assertEqual({r["generation"] for r in rows}, {1})

    def test_several_looks_in_one_answer_follow_one_another_in_the_same_session(self):
        both = act("inspect_frame", film="A", second=0.2), act("inspect_frame", film="A", second=1)
        self.answers({"text": "\n".join(a["text"] for a in both)}, final("两张都看过"))
        screen(self.batch, self.video, self.drawn)
        (_,), (_, second) = self.log("start"), self.log("message")
        self.assertEqual(len(images(second)), 2)
        self.assertLess(texts(second).index("0.2000 秒"), texts(second).index("1.0000 秒"))
        self.assertIn("剩余观察动作上限 8", texts(second))
        self.assertEqual({r["generation"] for r in records(self.batch / "trial")}, {1})

    def test_a_connection_that_breaks_in_mid_answer_starts_over_once_with_the_same_context(self):
        half = {"type": "assistant", "parent_tool_use_id": None,
                "message": {"id": "m1", "model": "claude-opus-5-5", "role": "assistant", "content": [{"type": "text", "text": '{"fin'}]}}
        resume = "Your response above was cut off mid-stream. Resume directly from where it stops."
        cut = {"events": [half, {"type": "user", "isSynthetic": True, "message": {"role": "user", "content": [{"type": "text", "text": resume}]}}]}
        self.answers(act("inspect_frame", film="A", second=1), cut, final("独立结论"))
        screen(self.batch, self.video, self.drawn)
        self.assertEqual((self.batch / "trial/raw.md").read_text(encoding="utf-8"), "独立结论")
        self.assertEqual(len(self.log("start")), 2)
        asked, again = self.log("message")[1:]
        self.assertIn("作品编号 A", texts(again))  # everything visible goes out again, and nothing of the half answer
        self.assertEqual(images(again), images(asked))
        self.assertNotIn('{"fin', texts(again))
        self.assertEqual([r.get("restarts") for r in records(self.batch / "trial")], [None, 1])

        self.root = self.batch / "calls"
        self.root.mkdir()
        self.answers(cut)
        with self.assertRaisesRegex(RuntimeError, "broke in the middle"):
            self.one(cut)

    def test_fold_rebuilds_without_the_original_and_restore_appends(self):
        keys = [SimpleNamespace(hex=f"{i:032x}") for i in range(4)]
        key = evidence_id({"id": keys[0].hex})
        self.answers(
            act("inspect_frame", film="A", second=1),
            act("manage_context", operation="collapse", evidence=key, summary="标题帧已看完"),
            act("manage_context", operation="restore", evidence=key),
            final("ok"),
        )
        with patch("critic.protocol.uuid4", side_effect=keys):
            screen(self.batch, self.video, self.drawn)
        starts, sent = self.log("start"), self.log("message")
        self.assertEqual(len(starts), 2)
        self.assertEqual([e["pid"] for e in sent], [starts[0]["pid"]] * 2 + [starts[1]["pid"]] * 2)
        (original,) = images(sent[1])
        self.assertEqual(images(sent[2]), [])
        self.assertNotIn(original, json.dumps(sent[2]))
        self.assertIn("标题帧已看完", texts(sent[2]))
        self.assertIn(key, texts(sent[2]))
        self.assertEqual(images(sent[3]), [original])
        rows = records(self.batch / "trial")
        self.assertEqual([r["start"] == 0 for r in rows], [True, False, True, False])
        self.assertEqual([r["images_sent"] for r in rows], [0, 1, 0, 1])
        self.assertEqual(len({r["session_id"] for r in rows}), 2)

    def test_uncommitted_turn_never_reaches_the_next_session(self):
        self.answers(final("sealed"))
        screen(self.batch, self.video, self.drawn)
        review = self.log("start")[0]["pid"]
        folder = self.batch / "discussion"
        self.answers(say("回复一"), {"text": "not json"}, say("回复三"))
        model = InferenceModel(work=folder / "calls", discussion=True)
        with model.session():
            self.assertEqual(_exchange(folder, "问题一", 10, model)["critic"], "回复一")
            with self.assertRaises(ValueError):
                _exchange(folder, "未提交的问题", 10, model)
            self.assertEqual(_exchange(folder, "问题三", 10, model)["critic"], "回复三")
        one, two, three = self.log("message")[1:]
        self.assertNotEqual(one["pid"], review)
        self.assertEqual(one["pid"], two["pid"])
        self.assertNotIn("问题一", texts(two))
        self.assertNotEqual(three["pid"], two["pid"])
        self.assertIn("回复一", texts(three))
        self.assertNotIn("未提交的问题", texts(three))
        self.assertEqual([turn["director"] for turn in history(folder)], ["问题一", "问题三"])

    def test_discussion_session_survives_commands_until_failure_idle_or_change(self):
        self.answers(final("sealed"))
        screen(self.batch, self.video, self.drawn)
        review = self.log("start")[0]["pid"]
        folder = self.batch / "discussion"
        self.answers(
            say("回复一"), {"text": '{"pass":true}'}, {"exit": 1}, say("回复四"),
            say("回复五"), say("回复六"),
        )
        patched = f"claude_isolated.settings = lambda: ({self.command!r}, 'opus')"
        boot = (
            "import os, sys; from pathlib import Path; "
            f"os.environ['FAKE_CLAUDE_DIR'] = {str(self.state)!r}; "
            f"from critic import claude_isolated; {patched}; "
            "from critic.worker import serve; serve(Path(sys.argv[1]), sys.argv[2])"
        )
        script = (
            f"import sys, runpy\nfrom creative_library import films\nfilms.ROOT = None\nfrom critic import claude_isolated, worker\n{patched}\n"
            "worker._command = lambda folder, gen: "
            f"[sys.executable, '-c', {boot!r}, str(folder), gen]\n"
            "runpy.run_module('critic.dialogue', run_name='__main__')"
        )

        def send(text, fail=False, **env):
            p = subprocess.run(
                [sys.executable, "-c", script, str(folder), "--message-critic", text],
                env=dict(os.environ, VMA_CRITIC_IDLE_SECONDS="12", PYTHONUTF8="1", **env),
                capture_output=True, check=False, encoding="utf8", timeout=60,
            )
            if fail:
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("turn aborted", p.stderr)
                return None
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

        def wait_for_exit():
            end = time.monotonic() + 30
            while worker.active(folder) and time.monotonic() < end:
                time.sleep(0.1)
            self.assertFalse(worker.active(folder))

        self.addCleanup(wait_for_exit)
        self.assertEqual(send("问题一")["critic"], "回复一")
        self.assertEqual(send("问题二")["kind"], "pass")
        send("中断的问题", fail=True)
        self.assertEqual(send("问题四")["critic"], "回复四")
        wait_for_exit()
        self.assertEqual(send("闲置之后")["critic"], "回复五")
        changed = send("换了配置", VMA_CRITIC_CLAUDE_MODEL="sonnet")
        self.assertEqual(changed["critic"], "回复六")
        self.assertEqual(history(folder)[-1]["reviewer"], {
            "asked": "claude:sonnet", "service": "claude", "model": "claude-sonnet-5-5",
        })
        sent = self.log("message")[1:]
        pids = [entry["pid"] for entry in sent]
        self.assertNotIn(review, pids)
        self.assertEqual(pids[0], pids[1])
        self.assertNotIn("问题一", texts(sent[1]))
        self.assertEqual(pids[1], pids[2])
        self.assertEqual(len(set(pids[3:])), 3)
        self.assertNotIn(pids[0], pids[3:])
        self.assertIn("问题二", texts(sent[3]))
        self.assertNotIn("中断的问题", texts(sent[3]))
        self.assertEqual(
            [turn["director"] for turn in history(folder)],
            ["问题一", "问题二", "问题四", "闲置之后", "换了配置"],
        )
        self.assertEqual(read_review(folder), "sealed")

    def one(self, item):
        self.answers(item)
        folder = self.root / str(len(list(self.root.iterdir())))
        folder.mkdir()
        request = Request("role", [{"role": "human", "content": ["hi"], "calls": []}], [], [], 0)
        session = cc.ClaudeCode(self.command, "opus")
        try:
            answer = session.complete(request, {}, folder)
        except Exception:
            # A failed turn discards the whole session and its temporary directory.
            self.assertIsNone(session.process)
            raise
        else:
            self.assertIsNotNone(session.process)
            session.discard()
            return answer
        finally:
            self.assertFalse(Path(self.log("start")[-1]["cwd"]).exists())

    def test_violations_fail_closed_and_discard_the_session(self):
        self.root = self.batch / "calls"
        self.root.mkdir()
        tool = {"type": "tool_use", "id": "t", "name": "Read", "input": {}}

        def message(*blocks, ident="m1"):
            return {"type": "assistant", "parent_tool_use_id": None,
                    "message": {"id": ident, "model": "claude-opus-5-5", "role": "assistant",
                                "content": list(blocks)}}

        done = {"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
                "permission_denials": [], "result": "{}"}
        text = {"type": "text", "text": "{}"}
        cases = [
            ({"init": {"tools": ["Read"]}, "text": "{}"}, "tools"),
            ({"init": {"mcp_servers": [{"name": "x"}]}, "text": "{}"}, "servers"),
            ({"init": {"skills": ["x"]}, "text": "{}"}, "skills"),
            ({"init": {"apiKeySource": "ANTHROPIC_API_KEY"}, "text": "{}"}, "login"),
            ({"init": {"plugins": [{"name": "x", "path": "/home/me/x"}]}, "text": "{}"}, "plugin"),
            ({"init": {"model": "claude-sonnet-5-5"}, "text": "{}"}, "another model"),
            ({"init": {"cwd": "/elsewhere"}, "text": "{}"}, "outside"),
            ({"no_init": True, "text": "{}"}, "Missing"),
            ({"events": [message(tool), done]}, "native tool"),
            ({"events": [{"type": "system", "subtype": "compact_boundary"}, done]}, "Unexpected"),
            ({"events": [{"type": "user", "message": {}}, done]}, "Unexpected"),
            ({"events": [message(text), message(text, ident="m2"), done]}, "more than one"),
            ({"events": [{**message(text), "session_id": "other"}, done]}, "another session"),
            ({"text": "{}", "result": "{ }"}, "differs"),
            ({"raw": "not json"}, "Malformed"),
        ]
        for item, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(IsolationViolation, reason):
                self.one(item)
        for failed, reason in (({"result": "Not logged in · Please run /login"}, "did not answer: Not logged in · Please run /login"),
                               ({"subtype": "error_during_execution", "result": None}, "did not answer: error_during_execution")):
            with self.assertRaisesRegex(NoAnswer, reason):
                self.one({"events": [{**done, "is_error": True, **failed}]})
        with self.assertRaisesRegex(RuntimeError, "exited"):
            self.one({"exit": 1})
        other = {"type": "system", "subtype": "model_refusal_fallback", "api_refusal_category": "bio",
                 "original_model": "claude-opus-5-6", "fallback_model": "claude-opus-5-5"}
        with self.assertRaisesRegex(NoAnswer, "claude-opus-5-6 declined this request .*--critic claude:claude-opus-5-5"):
            self.one({"events": [other, done]})
        with patch.object(live, "TURN_SECONDS", 1), self.assertRaisesRegex(RuntimeError, "in time"):
            self.one({"sleep": 3, "text": "{}"})
        self.assertEqual(self.one({"text": "```json\n{}\n```"}), "{}")

        # With new settings Claude Code 2.1.358 tells a window to draw itself again, even before init.
        redraw = {"type": "system", "subtype": "ui_invalidate", "event": "ui.render"}
        self.assertEqual(self.one({"before": [redraw], "text": "{}"}), "{}")
        # A network hiccup is no violation. Claude Code sends the same request again by itself.
        retry = {"type": "system", "subtype": "api_retry", "attempt": 1, "max_retries": 10,
                 "retry_delay_ms": 599, "error_status": None, "error": "unknown"}
        self.assertEqual(self.one({"events": [retry, message(text), done]}), "{}")
        stream = cc.Stream(init={"session_id": "s", "model": "claude-opus-5-5"})
        for event in (retry, message(text), done):
            stream.feed({**event, "session_id": "s"})
        self.assertEqual(stream.finish()[1]["retries"], 1)

    def test_deadline_covers_a_request_the_cli_never_reads(self):
        (self.state / "stall").touch()
        history = [{"role": "human", "content": ["x" * 4_000_000], "calls": []}]
        request = Request("role", history, [], [], 0)
        session = cc.ClaudeCode(self.command, "opus")
        folder = self.batch / "blocked"
        folder.mkdir()
        started = time.monotonic()
        with patch.object(live, "TURN_SECONDS", 1), self.assertRaisesRegex(RuntimeError, "in time"):
            session.complete(request, {}, folder)
        self.assertLess(time.monotonic() - started, 20)
        self.assertIsNone(session.process)

    def test_session_identifier_is_required_and_kept(self):
        init = {
            "type": "system", "subtype": "init", "session_id": "s1", "tools": [],
            "mcp_servers": [], "model": "claude-opus-5-5", "permissionMode": "default",
            "slash_commands": [], "apiKeySource": "none", "skills": [], "plugins": [],
        }
        reply = {"type": "assistant", "parent_tool_use_id": None, "session_id": "s1",
                 "message": {"id": "m", "model": "claude-opus-5-5", "role": "assistant",
                             "content": [{"type": "text", "text": "{}"}]}}
        for changed in ({"session_id": None}, {"session_id": ""}, {"session_id": 7}):
            with self.subTest(init=changed), self.assertRaisesRegex(
                IsolationViolation, "without a session"
            ):
                cc.Stream().feed({**init, **changed})
        for changed in ({"session_id": "s2"}, {"session_id": None}):
            stream = cc.Stream()
            stream.feed(init)
            with self.subTest(event=changed), self.assertRaisesRegex(
                IsolationViolation, "another session"
            ):
                stream.feed({**reply, **changed})
        missing = {k: v for k, v in reply.items() if k != "session_id"}
        stream = cc.Stream()
        stream.feed(init)
        with self.assertRaisesRegex(IsolationViolation, "another session"):
            stream.feed(missing)
        later = cc.Stream(init=init)
        with self.assertRaisesRegex(IsolationViolation, "changed its session"):
            later.feed({**init, "session_id": "s3"})

    def test_login_location_changes_the_discussion_signature(self):
        home = self.batch / "claude-home"
        # Windows only accepts a native .exe, so the stand-in is named like one everywhere.
        which = patch("shutil.which", return_value=str(self.batch / "test-claude.exe"))
        with patch.object(cc, "settings", REAL_SETTINGS), which:
            before = worker.signature()
            with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(home)):
                moved = worker.signature()
                home.mkdir()
                (home / ".credentials.json").write_text("{}", encoding="utf-8")
                logged_in = worker.signature()
                # Whole seconds: some shared drives ignore sub-second times.
                os.utime(home / ".credentials.json", (1_000_000, 1_000_000))
                refreshed = worker.signature()
        self.assertEqual(len({before, moved, logged_in, refreshed}), 4)

    def test_output_between_turns_stops_the_review(self):
        stray = {"type": "assistant", "parent_tool_use_id": None,
                 "message": {"id": "late", "model": "claude-opus-5-5", "role": "assistant",
                             "content": [{"type": "text", "text": "late"}]}}
        self.answers({**act("inspect_frame", film="A", second=1), "after": [stray]}, final("x"))
        with self.assertRaisesRegex(IsolationViolation, "between turns"):
            screen(self.batch, self.video, self.drawn)
        self.assertFalse((self.batch / "discussion").exists())

    def test_images_only_and_explicit_selection(self):
        session = cc.ClaudeCode(self.command, None)
        self.assertEqual(capabilities(session), Playback(False, False))
        with patch.dict(os.environ, VMA_CRITIC_AUDIO="1"), self.assertRaisesRegex(
            ValueError, "does not support audio"
        ):
            capabilities(session)
        with self.assertRaises(ValueError):
            cc._block({"type": "input_audio", "input_audio": {}})
        exe = "claude.exe"
        with patch.object(cc, "settings", REAL_SETTINGS), patch("shutil.which", return_value=exe):
            login = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
            command = (str(Path(exe).absolute()),)
            expected = ("claude_isolated", (command, "opus", login / ".credentials.json"))
            self.assertEqual(settings(), expected)
            with patch("shutil.which", return_value=None), self.assertRaisesRegex(
                RuntimeError, "没有找到 Claude Code"
            ):
                settings()
        self.assertTrue(ROLE)
        self.assertEqual(self.log("start"), [])
