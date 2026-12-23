"""No agent changes the Creative Library without the user: drafts, confirmation, and the hooks of three hosts."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from creative_library import consent, gate
from creative_library.__main__ import parser, run
from creative_library.catalog import library
from creative_library.memory import recall

NOTE = ("remember", "preference", "成片保持 60 帧", "--scope", "*", "--source", "用户原话", "--level", "must")


class Consent(unittest.TestCase):
    def setUp(self):
        Path(".local/tmp").mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=".local/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "data"

    def cli(self, *args):
        return run(parser().parse_args(["--root", str(self.root), *map(str, args)]))

    def notes(self):
        if not (self.root / "catalog.sqlite").exists():
            return []
        with library(self.root, readonly=True) as db:
            return [n["body"] for n in recall(db, limit=50)]

    def seen(self, *numbers):
        return consent.digest(consent.waiting(self.root, numbers))

    def test_every_change_is_only_a_draft(self):
        result = self.cli(*NOTE)
        self.assertFalse(result["written"])
        self.assertIn("成片保持 60 帧", result["shown_to_user"])
        self.assertEqual(self.notes(), [])
        self.assertEqual(len(self.cli("drafts")), 1)
        choices = parser()._subparsers._group_actions[0].choices
        reading = {"survey", "search", "view", "tags", "recall", "page", "drafts", "confirm", "discard"}
        self.assertEqual(set(choices) - reading, set(consent.WRITES))  # a new command must be put on one side

    def test_an_agent_cannot_confirm(self):
        self.cli(*NOTE)
        with patch("sys.stdin", io.StringIO("y\n")), self.assertRaisesRegex(ValueError, "user has not been asked"):
            self.cli("confirm", 1)
        with self.assertRaisesRegex(ValueError, "not the drafts"):
            self.cli("confirm", 1, "--shown", "yes")
        self.assertEqual(self.notes(), [])

    def test_only_what_was_shown_is_written(self):
        self.cli(*NOTE)
        before, path = self.seen(1), self.root / "drafts/001.json"
        path.write_text(path.read_text(encoding="utf-8").replace("60", "30"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not the drafts"):
            self.cli("confirm", 1, "--shown", before)
        self.assertTrue(self.cli("confirm", 1, "--shown", self.seen(1))[0]["written"])
        self.assertEqual(self.notes(), ["成片保持 30 帧"])
        self.assertEqual(self.cli("drafts"), [])

    def test_a_revision_or_withdrawal_quotes_the_old_words(self):
        self.cli(*NOTE)
        self.cli("confirm", 1, "--shown", self.seen(1))
        withdrawn = self.cli("withdraw", 1, "--source", "用户改主意")["shown_to_user"]
        revised = self.cli("remember", "preference", "成片保持 30 帧", *NOTE[3:], "--supersedes", 1)["shown_to_user"]
        moved = self.cli("classify", 1, "may", "--source", "用户选定")["shown_to_user"]
        self.assertIn("原内容：成片保持 60 帧\n依据：用户改主意", withdrawn)
        self.assertIn("改写第 1 条偏好，定为底线（必须遵守）\n范围：所有作品\n原内容：成片保持 60 帧\n新内容：成片保持 30 帧", revised)
        self.assertIn("第 1 条偏好定为建议（可以不采纳，也不用解释）\n内容不变：成片保持 60 帧\n依据：用户选定", moved)
        self.assertEqual(self.notes(), ["成片保持 60 帧"])

    def test_the_page_shows_everything_and_changes_nothing(self):
        for note in (NOTE, ("remember", "experience", "先做小样 <b>&amp;</b>。以后都要这样。", "--scope", "demo", "--source", "草稿")):
            number = self.cli(*note)["draft"]
            self.cli("confirm", number, "--shown", self.seen(number))
        self.cli("withdraw", 1, "--source", "用户改主意")
        advice = {"1": {"choice": "底线", "why": "能直接核对"}, "2": {"drop": ["以后都要这样。"]}}
        (self.root / "page.json").write_text(json.dumps({"names": {"demo": "《样片》"}, "advice": advice}), encoding="utf-8")
        before = (self.root / "catalog.sqlite").read_bytes()
        html = Path(self.cli("page")["page"]).read_text(encoding="utf-8")
        self.assertEqual((self.root / "catalog.sqlite").read_bytes(), before)
        for shown in ("成片保持 60 帧", "我会归到<b>底线</b>。能直接核对", "先做小样 &lt;b&gt;&amp;amp;&lt;/b&gt;。<del>以后都要这样。</del>", "《样片》", "撤回第 1 条", "<h3>底线，1 条</h3>"):
            self.assertIn(shown, html)
        self.assertNotIn("<!--", html)
        advice["2"]["drop"] = ["没有的话"]
        (self.root / "page.json").write_text(json.dumps({"advice": advice}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "record 2"):
            self.cli("page")

    def test_the_user_may_also_decide_in_a_terminal(self):
        for body in ("甲", "乙"):
            self.cli("remember", "experience", body, "--scope", "cycle", "--source", "样片")
        yes = {"return_value": True, "create": True}
        with (
            patch("sys.stdin.isatty", **yes),
            patch.object(consent.sys.stdout, "isatty", **yes),
            patch("builtins.input", side_effect=["y", ""]),
            patch("builtins.print") as said,
        ):
            self.cli("confirm")
        self.assertIn("甲", str(said.call_args_list))
        self.assertEqual(self.notes(), ["甲"])
        self.assertEqual([d["args"]["body"] for d in consent.waiting(self.root)], ["乙"])
        self.cli("discard", 2)
        self.assertEqual(consent.waiting(self.root), [])

    def test_a_draft_that_cannot_be_carried_out_is_refused_at_once(self):
        for wrong in (
            ("remember", "experience", "x", "--scope", "*", "--source", "a"),
            ("withdraw", 9, "--source", "a"),
            ("remember", "feedback", "x", "--scope", "a", "--source", "b", "--confirmed"),
        ):
            with self.subTest(wrong), self.assertRaises(ValueError):
                self.cli(*wrong)
        self.assertEqual(consent.waiting(self.root), [])

    def ask(self, host, command, event="PreToolUse", tool="Bash", **given):
        """What the host's hook prints for a command, in the form each host documents."""
        given = given or {"command": command, "description": "d"}
        call = {"tool_name": tool, "tool_input": given, "hook_event_name": event}
        if host == "antigravity":
            call = {"toolCall": {"name": "run_command", "args": {"CommandLine": command, "WaitMsBeforeAsync": 5000}}}
        done = subprocess.run([sys.executable, gate.__file__, host], input=json.dumps(call), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return json.loads(done.stdout or "{}")

    def test_each_host_shows_the_drafts_word_for_word_and_asks(self):
        words = "内容：成片保持 60 帧\n来源：用户原话"
        for host in ("claude", "antigravity", "codex"):
            with self.subTest(host):
                number = self.cli(*NOTE)["draft"]
                command = f"cd . && {sys.executable} -B -m creative_library --root {self.root} confirm {number} 2>&1 | head -20"
                said = self.ask(host, command)
                if host == "claude":
                    said = said["hookSpecificOutput"]
                    self.assertEqual((said["permissionDecision"], said["updatedInput"]["description"]), ("ask", "d"))
                    reason, command = said["permissionDecisionReason"], said["updatedInput"]["command"]
                elif host == "antigravity":
                    self.assertEqual(said["decision"], "force_ask")
                    reason, command = said["reason"], said["overwrite"]["CommandLine"]
                else:
                    self.assertEqual(said, {})  # without its rule Codex does not ask, so there must be no proof either
                    refused = subprocess.run(command, shell=True, capture_output=True, text=True)
                    self.assertIn("has not been asked", refused.stdout + refused.stderr)
                    reason = self.ask(host, command, "PermissionRequest")["systemMessage"]
                self.assertIn(words, reason)
                done = subprocess.run(command, shell=True, capture_output=True, text=True)
                self.assertIn('"written": true', done.stdout, done.stderr)
        self.assertEqual(self.notes(), ["成片保持 60 帧"] * 3)
        self.assertFalse((self.root / "drafts" / consent.PROOF).exists())

    def test_a_refusal_in_codex_leaves_no_proof_behind(self):
        project = self.root.parent
        library_of_project = project / ".local/creative"
        run(parser().parse_args(["--root", str(library_of_project), *NOTE]))
        confirm = "python -m creative_library confirm 1"
        ask = lambda command, event: gate.reply("codex", {"tool_name": "Bash", "tool_input": {"command": command}, "hook_event_name": event})
        again = parser().parse_args(["--root", str(library_of_project), "confirm", "1"])
        with patch.object(gate, "PROJECT", project):
            for next_command in ("ls", confirm):
                with self.subTest(next_command):
                    self.assertIn("成片保持 60 帧", ask(confirm, "PermissionRequest")["systemMessage"])
                    self.assertTrue((library_of_project / "drafts" / consent.PROOF).is_file())
                    self.assertIsNone(ask(next_command, "PreToolUse"))  # the user said no, and the agent goes on
                    with self.assertRaisesRegex(ValueError, "user has not been asked"):
                        run(again)

    def test_what_the_hooks_let_through_and_what_not(self):
        self.cli(*NOTE)
        cli = f"python -m creative_library --root {self.root}"
        db = ".local/creative/catalog.sqlite"
        quiet = [
            "ls", f"{cli} recall", f"{cli} drafts", f"{cli} confirm --help", f"{cli} confirm 9",
            f"cp {db} /tmp/x.sqlite", f"sqlite3 {db} 'select * from memories'",
            "python -m creative_library remember experience 'x' --scope a --source b",
            "grep -n remember creative_library/memory.py",
            "python - <<'EOF'\nprint('python -m creative_library confirm 1')\nEOF",
            "cat > notes.md <<'EOF'\nfrom creative_library import consent\npython -m creative_library confirm 1\nEOF",
        ]
        deny = [
            f"{cli} confirm 1 --shown abc", f"{cli} confirm $N", f"{cli} confirm 1; {cli} confirm 1",
            f"rm {db}", f"cp x.sqlite {db}", f"echo 1 > .local/creative/drafts/{consent.PROOF}",
            f"sqlite3 {db} \"UPDATE memories SET body='x'\"",
            "python -c 'from creative_library.memory import remember; remember(db, 1)'",
            "python -c 'from creative_library.memory import classify; classify(db, 1, 2, 3)'",
            "python - <<'EOF'\nfrom creative_library.memory import withdraw\nwithdraw(db, 1, 'x')\nEOF",
            f"bash <<'EOF'\n{cli} confirm $N\nEOF",
        ]
        for command in quiet:
            with self.subTest(command):
                self.assertIsNone(gate.judge(command))
        for command in deny:
            with self.subTest(command):
                self.assertEqual(gate.judge(command)[0], "deny")
        edit = f"rm {db}"
        self.assertEqual(self.ask("antigravity", edit)["decision"], "deny")
        self.assertEqual(self.ask("codex", edit)["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(self.ask("codex", edit, "PermissionRequest")["hookSpecificOutput"]["decision"]["behavior"], "deny")
        touched = self.ask("claude", "", tool="Write", file_path="/x/.local/creative/drafts/001.json", content="")
        self.assertEqual(touched["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(self.ask("claude", "", tool="Write", file_path="/x/README.md", content="creative_library"), {})


if __name__ == "__main__":
    unittest.main()
