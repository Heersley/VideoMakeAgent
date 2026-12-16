"""Claude Code as an isolated Critic host, driven through a recorded fake CLI."""

import base64
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from PIL import ImageFont

    from critic import claude_isolated as cc
    from critic.codex_isolated import REPO, IsolationViolation
    from critic.dialogue import message_critic, read_review
    from critic.harness import ROLE
    from critic.inference import Request
    from critic.playback import Playback
    from critic.providers import capabilities, settings
    from experiments.critic_005.run import render
    from experiments.critic_007.audit import audit
    from experiments.critic_007.run import screen

EXE = "claude.exe"
REAL_POPEN = subprocess.Popen


def init(**changes):
    event = {
        "type": "system",
        "subtype": "init",
        "cwd": None,
        "session_id": "session",
        "tools": [],
        "mcp_servers": [],
        "model": "claude-opus-5-5",
        "permissionMode": "default",
        "slash_commands": [],
        "apiKeySource": "none",
        "claude_code_version": "2.1.348",
        "skills": [],
        "agents": ["general-purpose"],
        "plugins": [{"name": "cc-plugin-sec-default", "path": "builtin"}],
        "additional_directories": [],
    }
    return {**event, **changes}


def reply(text, *, blocks=None, result=None):
    content = blocks or [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}]
    return [
        {"type": "system", "subtype": "thinking_tokens", "estimated_tokens": 1},
        {
            "type": "assistant",
            "parent_tool_use_id": None,
            "message": {"role": "assistant", "content": content},
        },
        {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}},
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "num_turns": 1,
            "permission_denials": [],
            "result": text if result is None else result,
            "usage": {"input_tokens": 3, "output_tokens": 2},
            "total_cost_usd": 0.01,
        },
    ]


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class ClaudeHostTest(unittest.TestCase):
    def setUp(self):
        Path(".local").mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=".local")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / "media/clip.mp4"
        self.drawn = self.video.with_name("drawn.json")
        render(self.video.parent, False, ImageFont.load_default(size=32))
        self.enterContext(
            patch.dict(
                os.environ,
                VMA_CRITIC_BACKEND="claude_isolated",
                VMA_CRITIC_CLAUDE_MODEL="opus",
                ANTHROPIC_API_KEY="private",
                CLAUDECODE="1",
                CLAUDE_CODE_SESSION_ID="private",
                VMA_CRITIC_API_KEY="private",
            )
        )
        self.enterContext(patch("shutil.which", return_value=EXE))
        self.enterContext(patch("httpx.Client", side_effect=AssertionError("API fallback")))
        self.enterContext(patch("subprocess.Popen", side_effect=self.spawn))
        self.answers, self.calls, self.roots = [], [], []
        self.exit_code = 0
        self.count = 0

    def respond(self, text=None, events=None, **answer):
        self.answers.append(events or reply(text if text is not None else json.dumps(answer)))

    def spawn(self, cmd, **kwargs):
        if cmd[0] != str(Path(EXE).absolute()):
            return REAL_POPEN(cmd, **kwargs)
        cwd, env = Path(kwargs["cwd"]), kwargs["env"]
        self.roots.append(cwd.parent)
        self.assertFalse(cwd.resolve().is_relative_to(REPO))
        self.assertEqual(list(cwd.iterdir()), [])
        self.assertFalse(kwargs["shell"])
        for flag in cc.FLAGS:
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(cmd[cmd.index("--model") + 1], "opus")
        self.assertNotIn("private", env.values())
        self.assertFalse(any(k.startswith(("ANTHROPIC_", "CLAUDECODE", "VMA_")) for k in env))
        system = Path(cmd[cmd.index("--system-prompt-file") + 1]).read_text(encoding="utf-8")
        (line,) = kwargs["stdin"].read().decode("utf-8").splitlines()
        message = json.loads(line)
        self.assertEqual(message["type"], "user")
        self.calls.append({"system": system, "content": message["message"]["content"]})
        events = self.answers.pop(0)
        proc = MagicMock()
        proc.__enter__.return_value = proc
        proc.wait.return_value = self.exit_code
        proc.poll.return_value = None
        proc.stdout = [
            e if isinstance(e, bytes) else (json.dumps(e) + "\n").encode()
            for e in [self.expand(e, cwd) for e in events]
        ]
        return proc

    @staticmethod
    def expand(event, cwd):
        if event == "init":
            return init(cwd=str(cwd))
        if isinstance(event, tuple):
            return init(**{"cwd": str(cwd), **event[1]})
        return event

    def tearDown(self):
        self.assertTrue(all(not root.exists() for root in self.roots))

    def test_review_discussion_and_offline_audit(self):
        self.respond(events=["init", *reply('{"action":"inspect_frame","args":{"film":"A","second":1}}')])
        self.respond(events=["init", *reply('```json\n{"final":"独立结论"}\n```')])
        screen(self.root, self.video, self.drawn)
        trial = self.root / "trial"
        self.assertTrue(self.calls[0]["system"].startswith(ROLE))
        self.assertTrue(all(b["type"] == "text" for b in self.calls[0]["content"]))
        images = [b for b in self.calls[1]["content"] if b["type"] == "image"]
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]["source"]["media_type"], "image/jpeg")
        self.assertTrue(base64.b64decode(images[0]["source"]["data"]).startswith(b"\xff\xd8"))
        self.assertEqual((trial / "raw.md").read_text(encoding="utf-8"), "独立结论")
        runs = [json.loads(p.read_bytes()) for p in trial.glob("calls/*/response/run.json")]
        self.assertEqual({r["transport"] for r in runs}, {"claude_code"})
        self.assertEqual(sorted(r["fenced"] for r in runs), [False, True])
        audit(trial, self.video, self.drawn)
        folder = self.root / "discussion"
        self.assertEqual(read_review(folder), "独立结论")
        self.respond(events=["init", *reply('{"final":"可以缩短开场"}')])
        self.assertEqual(message_critic(folder, "开场是否太长")["critic"], "可以缩短开场")
        log = next(trial.glob("calls/*/response/events.jsonl"))
        edited = log.read_bytes().replace(b"claude-opus-5-5", b"claude-opus-5-4")
        log.write_bytes(edited)
        with self.assertRaises((AssertionError, IsolationViolation)):
            audit(trial, self.video, self.drawn)

    def one(self, events, *, exit_code=0):
        self.exit_code = exit_code
        self.answers.append(events)
        self.count += 1
        folder = self.root / f"call-{self.count}"
        folder.mkdir()
        request = Request("role", [{"role": "human", "content": ["hi"], "calls": []}], [], [], 0)
        command = (str(Path(EXE).absolute()),)
        return cc.ClaudeCode(command, "opus").complete(request, {}, folder)

    def test_violations_fail_closed(self):
        tool = {"type": "tool_use", "id": "t", "name": "Read", "input": {}}
        cases = [
            ([("init", {"tools": ["Read"]}), *reply("{}")], "tools"),
            ([("init", {"mcp_servers": [{"name": "x"}]}), *reply("{}")], "servers"),
            ([("init", {"skills": ["x"]}), *reply("{}")], "skills"),
            ([("init", {"apiKeySource": "ANTHROPIC_API_KEY"}), *reply("{}")], "login"),
            ([("init", {"plugins": [{"name": "x", "path": "/home/me/x"}]}), *reply("{}")], "plugin"),
            ([("init", {"model": "claude-sonnet-5-5"}), *reply("{}")], "another model"),
            ([("init", {"cwd": "/elsewhere"}), *reply("{}")], "outside"),
            (["init", *reply("{}", blocks=[tool])], "native tool"),
            (["init", {"type": "user", "message": {}}, *reply("{}")], "Unexpected"),
            (["init", *reply("{}"), {"type": "assistant", "message": {}}], "after the final"),
            (["init", *reply("{}")[:-1]], "Incomplete"),
            (["init", *reply("{}", result="{ }")], "differs"),
            (["init", b"not json\n"], "Malformed"),
            (reply("{}"), "Missing"),
        ]
        for events, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(IsolationViolation, message):
                self.one(events)
        failed = {**reply("{}")[-1], "subtype": "error_during_execution", "is_error": True}
        with self.assertRaisesRegex(RuntimeError, "login, quota"):
            self.one(["init", failed])
        with self.assertRaisesRegex(RuntimeError, "no events"):
            self.one([])
        with self.assertRaisesRegex(RuntimeError, "failed"):
            self.one(["init", *reply("{}")], exit_code=1)
        self.assertEqual(self.one(["init", *reply("```\n{}\n```")]), "{}")

    def test_images_only_and_explicit_selection(self):
        session = cc.ClaudeCode((EXE,), None)
        self.assertEqual(capabilities(session), Playback(False, False))
        with patch.dict(os.environ, VMA_CRITIC_AUDIO="1"), self.assertRaisesRegex(
            ValueError, "does not support audio"
        ):
            capabilities(session)
        with self.assertRaises(ValueError):
            cc._block({"type": "input_audio", "input_audio": {}})
        self.assertEqual(settings(), ("claude_isolated", ((str(Path(EXE).absolute()),), "opus")))
        with patch("shutil.which", return_value=None), self.assertRaisesRegex(
            RuntimeError, "Claude Code CLI"
        ):
            settings()
        with patch.dict(os.environ, VMA_CRITIC_BACKEND="antigravity_isolated"):
            with self.assertRaisesRegex(RuntimeError, "reserved"):
                settings()
        self.assertEqual(self.calls, [])
