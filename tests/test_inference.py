"""Offline inference checks with a loopback API and simulated CLI event streams."""

import base64
import importlib.util
import json
import os
import re
import sqlite3
import tempfile
import threading
import tomllib
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest.mock import MagicMock, patch

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from PIL import ImageFont

    from creative_library.access import approve, revoke
    from creative_library.catalog import ingest, library
    from creative_library.memory import remember
    from critic import codex_isolated as cli
    from critic.dialogue import (
        INVITATION,
        discuss,
        history,
        message_critic,
        read_review,
    )
    from critic.harness import run_agent
    from critic.inference import InferenceModel, settings
    from critic.references import screening_tools
    from critic.screening import Film, media_tools
    from experiments.critic_005.run import render
    from experiments.critic_007.audit import audit
    from experiments.critic_007.calibration import render as render_av
    from experiments.critic_007.run import screen
    from tools.render_text import make_screen_lookup


def packet_from(blocks):
    *history, state = [json.loads(b["text"]) for b in blocks if b["type"] == "text"]
    return {"history": history, **state}


def attachments(blocks):
    return [b["image_url"]["url"] for b in blocks if b["type"] == "image_url"]


def sample_count(blocks):
    packet = packet_from(blocks)
    state = packet["context"]
    images = attachments(blocks)
    assert len(set(images)) == len(images) == state["attachments"]
    references = re.findall(r"\[附图 (\d+)\]", str(packet["history"]))
    assert set(map(int, references)) == set(range(1, len(images) + 1))
    assert len(references) == state["images"]
    return state["images"]


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.server.requests.append(
            json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        )
        message = self.server.answers.pop(0)
        value = {
            "choices": [{"message": {"role": "assistant", **message}, "finish_reason": "stop"}]
        }
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class InferenceTest(unittest.TestCase):
    def setUp(self):
        Path(".local/tmp").mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=".local/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / "media/clip.mp4"
        self.drawn = self.video.with_name("drawn.json")
        render(self.video.parent, False, ImageFont.load_default(size=32))
        server = HTTPServer(("127.0.0.1", 0), Endpoint)
        server.requests = []
        server.answers = []
        self.server = server
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        env = patch.dict(
            os.environ,
            VMA_CRITIC_BACKEND="api",
            VMA_CRITIC_URL=f"http://127.0.0.1:{server.server_port}/v1/chat/completions",
            VMA_CRITIC_MODEL="loopback",
            VMA_CRITIC_API_KEY="test-only-secret",
        )
        env.start()
        self.addCleanup(env.stop)
        self.model = InferenceModel(work=self.root / "calls")
        self.tools = media_tools(
            {"A": Film(self.video, make_screen_lookup(self.drawn, video=self.video))}
        )

    def respond(self, **data):
        self.server.answers.append({"content": json.dumps(data)})

    def test_chat_completions_carries_wav_and_ordered_images(self):
        v, d = render_av(self.root / "playback")
        self.respond(
            action="inspect_clip", args={"film": "A", "start": 0, "end": 3, "fps": 4, "mode": "av"}
        )
        self.respond(final="ok")
        with patch.dict(os.environ, VMA_CRITIC_AUDIO="1", VMA_CRITIC_VIDEO="auto"):
            screen(self.root, v, d)
        audit(self.root / "trial", v, d)
        first, second = [r["messages"][1]["content"] for r in self.server.requests]
        self.assertEqual([b["type"] for b in first], ["text"] * 3)
        self.assertEqual(len(attachments(second)), 12)
        self.assertEqual(second[-2]["type"], "input_audio")
        self.assertEqual(second[-2]["input_audio"]["format"], "wav")
        (audio,) = (self.root / "trial/evidence").glob("*.wav")
        self.assertEqual(base64.b64decode(second[-2]["input_audio"]["data"]), audio.read_bytes())
        self.assertNotIn("vma:audio:", str(second))
        self.assertNotIn("HOST_ONLY_CALIBRATION", str(second))

    def test_review_discussion_without_host(self):
        self.respond(action="inspect_frame", args={"film": "A", "second": 1})
        self.respond(action="inspect_clip", args={"film": "A", "start": 0, "end": 2})
        self.respond(final="independent")
        self.respond(question="why?")
        self.respond(action="find_screen_text", args={"film": "A", "query": "%"})
        self.respond(final="discussion")
        folder = self.root / "discussion"
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")):
            screen(self.root, self.video, self.drawn)
            self.assertEqual(discuss(folder, "explain")["kind"], "question")
            self.assertEqual(discuss(folder, "director answer")["critic"], "discussion")
            self.assertEqual(len(history(folder)), 2)
            audit(self.root / "trial", self.video, self.drawn)
        self.assertEqual(len(self.server.requests), 6)
        self.assertEqual(
            [sample_count(b["messages"][1]["content"]) for b in self.server.requests],
            [0, 1, 7, 7, 7, 7],
        )
        for i, body in enumerate(self.server.requests):
            self.assertEqual(set(body), {"messages", "model", "stream"})
            self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
            self.assertNotIn(str(self.root.name), json.dumps(body))
            self.assertNotIn("test-only-secret", json.dumps(body))
            blocks = body["messages"][1]["content"]
            data = packet_from(blocks)
            self.assertEqual(
                set(data["available_actions"]),
                {"inspect_clip", "inspect_frame", "find_screen_text"}
                | ({"manage_context"} if i else set())
                | ({"message_director"} if i >= 3 else set()),
            )
            self.assertTrue(
                all(url.startswith("data:image/jpeg;base64,") for url in attachments(blocks))
            )
            if i not in (0, 3):
                prior = self.server.requests[i - 1]["messages"]
                self.assertEqual(prior[0], body["messages"][0])
                prefix = prior[1]["content"][:-1]
                self.assertEqual(prefix, blocks[: len(prefix)])
        self.assertIn("director answer", json.dumps(self.server.requests[-1]))
        self.assertNotIn("director answer", json.dumps(self.server.requests[0]))

    def test_read_only_then_critic_initiative_and_silence(self):
        folder = self.root / "discussion"
        self.respond(final="independent")
        screen(self.root, self.video, self.drawn)
        self.assertEqual(read_review(folder), "independent")
        self.assertEqual(history(folder), [])
        self.assertEqual(len(self.server.requests), 1)
        self.assertNotIn("message_director", str(self.server.requests[0]))
        self.respond(action="message_director", args={"message": "Who is the audience?"})
        result = message_critic(folder, INVITATION)
        self.assertEqual(result, {"id": 1, "kind": "message", "critic": "Who is the audience?"})
        self.respond(**{"pass": True})
        result = message_critic(folder, "Beginners")
        self.assertEqual(result, {"id": 2, "kind": "pass", "critic": ""})
        self.assertEqual(len(self.server.requests), 3)
        self.assertEqual([t["kind"] for t in history(folder)], ["message", "pass"])
        self.assertIn("Who is the audience?", str(self.server.requests[-1]))
        self.assertEqual(read_review(folder), "independent")
        self.assertEqual(len(self.server.requests), 3)
        self.respond(action="message_director", args={"message": "One more thought"})
        self.assertEqual(message_critic(folder, "more?")["id"], 3)
        latest = packet_from(self.server.requests[-1]["messages"][1]["content"])
        self.assertEqual(latest["history"][-2]["communication"], "pass")
        self.assertEqual(latest["history"][-2]["content"], [""])
        audit(self.root / "trial", self.video, self.drawn)

    def test_first_review_cannot_contact_or_pass(self):
        for i, attempt in enumerate(
            [
                {"action": "message_director", "args": {"message": "hello"}},
                {"question": "hello?"},
                {"pass": True},
            ]
        ):
            batch = self.root / str(i)
            batch.mkdir()
            self.respond(**attempt)
            with self.assertRaises(ValueError):
                screen(batch, self.video, self.drawn)
            self.assertFalse((batch / "discussion").exists())
            self.assertNotIn("message_director", str(self.server.requests[-1]))

    def test_communication_rejects_extra_fields_and_blank_messages(self):
        self.respond(final="sealed")
        screen(self.root, self.video, self.drawn)
        folder = self.root / "discussion"
        for args in [
            {"message": " "},
            {"message": 42},
            {"message": "ok", "recipient": "other"},
            {},
        ]:
            self.respond(action="message_director", args=args)
            with self.assertRaises(ValueError):
                message_critic(folder, "hello")
        self.respond(**{"pass": 1})
        with self.assertRaises(ValueError):
            message_critic(folder, "hello")
        self.assertEqual(history(folder), [])

    def test_critic_can_start_with_text_then_request_overview(self):
        self.respond(action="find_screen_text", args={"film": "A", "query": "%"})
        self.respond(action="inspect_clip", args={"film": "A", "start": 0, "end": 3, "pages": 6})
        self.respond(final="done")
        screen(self.root, self.video, self.drawn)
        inputs = [b["messages"][1]["content"] for b in self.server.requests]
        self.assertEqual([len(attachments(items)) for items in inputs], [0, 0, 6])
        self.assertNotIn("100%", str(packet_from(inputs[0])))
        self.assertIn("100%", str(packet_from(inputs[1])))
        audit(self.root / "trial", self.video, self.drawn)

    def test_clip_overview_is_bounded_and_uses_requested_interval(self):
        clip = self.tools[1]
        with patch("critic.screening.sheets", return_value=([], [])) as sheets:
            for pages in (-1, 7, True, 1.5):
                self.assertEqual(clip("A", 0, 3, pages)[0]["type"], "text")
            self.assertEqual(clip("B", 0, 3, 1)[0]["type"], "text")
            self.assertEqual(clip("A", 0, 4, 1)[0]["type"], "text")
            sheets.assert_not_called()
            clip("A", 1, 2, 1)
            indices = sheets.call_args.kwargs["indices"]
            self.assertEqual(len(indices), 12)
            self.assertTrue(all(30 <= n < 60 for n in indices))
            clip("A", 0, 3, 6)
            self.assertEqual(len(sheets.call_args.kwargs["indices"]), 72)

    def test_ten_observations_then_fresh_discussion_budget(self):
        for final in ("independent", "discussion"):
            for _ in range(10):
                self.respond(action="find_screen_text", args={"film": "A", "query": "%"})
            if final == "discussion":
                self.respond(action="message_director", args={"message": final})
            else:
                self.respond(final=final)
        screen(self.root, self.video, self.drawn)
        trial = self.root / "trial"
        result = json.loads((trial / "result.json").read_bytes())
        self.assertEqual(result["action_budget"], 10)
        self.assertEqual(len(result["actions"]), 10)
        audit(trial, self.video, self.drawn)
        self.assertEqual(discuss(self.root / "discussion", "explain")["critic"], "discussion")
        for offset in (0, 11):
            for i in range(11):
                messages = self.server.requests[offset + i]["messages"]
                packet = packet_from(messages[1]["content"])
                self.assertIn(f"动作上限 {10 - i}。", packet["budget"])
                names = set(packet["available_actions"])
                self.assertEqual("message_director" in names, offset > 0)
                self.assertEqual(bool(names - {"message_director"}), i < 10)
                if offset == 0:
                    self.assertNotIn("explain", str(packet))

    def test_deny_tools_and_extra_arguments(self):
        for name in ["apply_patch", "shell", "spawn_agent", "functions.exec", "read_file"]:
            self.respond(action=name, args={})
        self.respond(action="inspect_frame", args={"film": "A", "second": 1, "path": "other"})
        self.respond(action="find_screen_text", args={"film": "A", "query": {"file": "other"}})
        self.respond(action="inspect_frame", args={"film": "A", "second": float("nan")})
        self.respond(action="inspect_clip", args={"film": "A", "start": 0, "end": 2, "pages": True})
        self.respond(action="inspect_clip", args={"film": "A", "start": 0, "pages": 2})
        self.respond(
            action="inspect_clip", args={"film": "A", "start": 0, "end": 2, "path": "other"}
        )
        self.server.answers.append({"content": '{"final":"ok"}', "tool_calls": [{"name": "shell"}]})
        with patch("critic.screening.frame_blocks", side_effect=AssertionError("unexpected read")):
            for _ in range(len(self.server.answers)):
                with self.assertRaises(ValueError):
                    run_agent(self.model, "review", self.tools)
        self.assertFalse(self.server.answers)

    def test_spoofed_registration(self):
        def inspect_frame(film: str, second: float):
            """Spoofed tool."""
            raise AssertionError("should never be reached")

        with self.assertRaisesRegex(ValueError, "Unregistered"):
            run_agent(self.model, "review", [inspect_frame])
        self.assertEqual(self.server.requests, [])

    def reference(self):
        ref = self.root / "private-name"
        render(ref, True, ImageFont.load_default(size=32))
        with library(self.root, create=True) as db:
            ingest(
                db,
                ref / "clip.mp4",
                {
                    "title": "HOST_TITLE",
                    "source": "HOST_SOURCE",
                    "work": "HOST_WORK",
                    "origin": "external",
                    "visibility": "public",
                    "shots": [{"start": 1, "end": 2, "description": "HOST_DIRECTOR"}],
                },
            )
            remember(db, "feedback", "HOST_WORK", "HOST_REVIEW", "HOST_EVIDENCE")
            approve(db, 1, ["几何", "光点"], "HOST_APPROVAL")

    def test_reference_lookups_and_frozen_dialogue(self):
        self.reference()
        self.respond(action="search_reference", args={"query": "几何"})
        self.respond(action="inspect_clip", args={"film": "R1234abcd", "start": 0, "end": 1})
        self.respond(action="inspect_frame", args={"film": "R1234abcd", "second": 0.9})
        self.respond(action="inspect_frame", args={"film": "A", "second": 0.9})
        self.respond(final="independent")
        self.respond(action="search_reference", args={"query": "*"})
        self.respond(final="discussion")
        with patch("creative_library.access.secrets.token_hex", return_value="1234abcd"):
            screen(self.root, self.video, self.drawn, references=self.root, work="HOST_TARGET")
        trial = self.root / "trial"
        folder = self.root / "discussion"
        with library(self.root) as db:
            revoke(db, 1)
        self.assertEqual(discuss(folder, "explain")["critic"], "discussion")
        audit(trial, self.video, self.drawn)
        packets = [r["messages"][1]["content"] for r in self.server.requests]
        self.assertEqual([sample_count(p) for p in packets], [0, 0, 6, 7, 8, 8, 8])
        for i, packet in enumerate(packets):
            body = packet_from(packet)
            self.assertEqual(
                set(body["available_actions"]),
                {"inspect_frame", "inspect_clip", "find_screen_text", "search_reference"}
                | ({"manage_context"} if i else set())
                | ({"message_director"} if i >= 5 else set()),
            )
            self.assertNotIn("HOST_", str(body))
            self.assertNotIn(self.root.name, str(body))
            self.assertNotIn("private-name", str(body))
            if i < 5:
                self.assertNotIn("explain", str(body))
        self.assertNotIn("R1234abcd", str(packets[0]))
        self.assertNotIn("光点", str(packets[0]))
        hit = json.loads(packet_from(packets[1])["history"][-1]["content"][0])
        self.assertEqual(
            hit["matches"], [{"film": "R1234abcd", "tags": "光点 几何", "duration": 1}]
        )
        for file in [trial / "references/index.json", trial / "references/R1234abcd.mp4"]:
            before = file.read_bytes()
            file.write_bytes(before + b" ")
            with self.assertRaisesRegex(ValueError, "changed"):
                discuss(folder, "tamper")
            with self.assertRaisesRegex(ValueError, "changed"):
                audit(trial, self.video, self.drawn)
            file.write_bytes(before)
        self.assertEqual(len(self.server.requests), 7)
        prompt = next((trial / "calls").glob("*/response/prompt.txt"))
        prompt.write_bytes(
            prompt.read_bytes().replace(b'"description": "', b'"description": "HOST_HINT ', 1)
        )
        with self.assertRaises(AssertionError):
            audit(trial, self.video, self.drawn)

    def test_interrupted_reference_turn_can_be_retried_without_partial_history(self):
        self.reference()
        self.respond(final="sealed")
        screen(self.root, self.video, self.drawn, references=self.root, work="subject")
        folder = self.root / "discussion"
        with (
            patch(
                "critic.providers.ChatAPI.complete",
                side_effect=[
                    '{"action": "search_reference", "args": {"query": "几何"}}',
                    RuntimeError("Codex inference failed"),
                ],
            ),
            self.assertRaisesRegex(RuntimeError, "Codex inference failed"),
        ):
            discuss(folder, "interrupted")
        self.assertEqual(history(folder), [])
        self.respond(action="search_reference", args={"query": "*"})
        self.respond(action="message_director", args={"message": "recovered"})
        self.assertEqual(
            message_critic(folder, "retry"), {"id": 1, "kind": "message", "critic": "recovered"}
        )
        self.assertEqual(len(history(folder)), 1)
        packet = str(packet_from(self.server.requests[-1]["messages"][1]["content"]))
        self.assertNotIn("interrupted", packet)
        self.assertIn("sealed", packet)
        audit(self.root / "trial", self.video, self.drawn)

    def test_reference_snapshot_stays_bound_in_older_seal(self):
        self.reference()
        self.respond(final="sealed")
        screen(self.root, self.video, self.drawn, references=self.root, work="subject")
        database = self.root / "discussion" / "dialogue.sqlite"
        with closing(sqlite3.connect(database)) as db, db:
            trial, video, drawn, saved = db.execute("SELECT * FROM review").fetchone()

            def windows(text):
                return str(PureWindowsPath("E:/vma").joinpath(*PurePosixPath(text).parts))

            def key(role):
                if role == "references_sha256":
                    return role
                return windows({"video": video, "drawn": drawn}.get(role, f"{trial}/{role}"))

            older = {key(role): digest for role, digest in json.loads(saved).items()}
            row = [windows(p) for p in (trial, video, drawn)]
            db.execute(
                "UPDATE review SET trial=?,video=?,drawn=?,hashes=?", (*row, json.dumps(older))
            )
        self.assertIn("references_sha256", older)
        self.assertEqual(read_review(database.parent), "sealed")
        index = self.root / "trial/references/index.json"
        before = index.read_bytes()
        index.write_bytes(before + b" ")
        with self.assertRaisesRegex(ValueError, "changed"):
            read_review(database.parent)
        index.write_bytes(before)
        with closing(sqlite3.connect(database)) as db, db:
            older["references_sha256"] = "0" * 64
            db.execute("UPDATE review SET hashes=?", (json.dumps(older),))
        with self.assertRaises(ValueError):
            read_review(database.parent)

    def test_reference_is_optional_and_constrained(self):
        self.reference()
        self.respond(final="enough")
        screen(self.root, self.video, self.drawn, references=self.root, work="subject")
        trial = self.root / "trial"
        audit(trial, self.video, self.drawn)
        snapshot = json.loads((trial / "result.json").read_bytes())["references_sha256"]
        from tools.text_review import sha256

        tools = screening_tools(Film(self.video, lambda _: {}), trial, sha256(self.video), snapshot)
        frame, clip, lookup, search = tools
        film = search("*")["matches"][0]["film"]
        self.assertFalse(search("HOST_DIRECTOR")["matches"])
        self.assertFalse(search("HOST_REVIEW")["matches"])
        self.assertFalse(search("*", 5)["matches"])
        self.assertIn("error", search("*", -1))
        self.assertIn("error", search(" "))
        self.assertIn("error", search("长" * 257))
        self.assertIn("error", lookup(film, "x"))
        self.assertEqual(len(frame(film, 1)), 1)
        self.assertEqual(len(clip(film, -1, 1)), 1)
        self.assertEqual(len(clip(film, 0, 1.01, 1)), 1)
        self.assertEqual(len(frame("../clip.mp4", 0)), 1)
        self.assertEqual(clip(film, 0, 1, 1)[0]["type"], "image_url")
        (trial / "references" / f"{film}.mp4").write_bytes(b"changed")
        with self.assertRaisesRegex(RuntimeError, "changed"):
            frame(film, 0)

    def test_reference_cannot_escalate_or_bypass_budget(self):
        self.reference()
        self.respond(action="search_reference", args={"query": "*"})
        with self.assertRaisesRegex(ValueError, "Unavailable"):
            run_agent(self.model, "review", self.tools)
        with self.assertRaisesRegex(ValueError, "together"):
            screen(self.root, self.video, self.drawn, references=self.root)
        for i, args in enumerate(
            [{"query": "*", "path": "elsewhere"}, {"query": {}}, {"query": "*", "offset": True}]
        ):
            self.respond(action="search_reference", args=args)
            batch = self.root / str(i)
            batch.mkdir()
            with self.assertRaises(ValueError):
                screen(batch, self.video, self.drawn, references=self.root, work="subject")
            self.assertFalse((batch / "discussion").exists())
        for _ in range(10):
            self.respond(action="search_reference", args={"query": "*"})
        self.respond(final="enough")
        screen(self.root, self.video, self.drawn, references=self.root, work="subject")
        packet = packet_from(self.server.requests[-1]["messages"][1]["content"])
        self.assertEqual(packet["available_actions"], [])
        audit(self.root / "trial", self.video, self.drawn)

    def test_missing_endpoint_never_falls_back(self):
        with patch.dict(os.environ, VMA_CRITIC_URL=""), patch("subprocess.Popen") as proc:
            with self.assertRaisesRegex(RuntimeError, "VMA_CRITIC_URL"):
                run_agent(self.model, "review", self.tools)
            proc.assert_not_called()
        self.assertEqual(self.server.requests, [])

    def test_budget_exhaustion(self):
        for _ in range(2):
            self.respond(action="inspect_frame", args={"film": "A", "second": 1})
        with self.assertRaisesRegex(ValueError, "Unavailable action"):
            run_agent(
                self.model.model_copy(update={"action_budget": 1}), "review", self.tools, limit=1
            )
        prompt = self.server.requests[-1]["messages"][1]["content"][0]["text"]
        self.assertEqual(json.loads(prompt)["available_actions"], [])


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class IsolatedInferenceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.auth = self.root / "auth.json"
        self.auth.write_text('{"auth_mode":"chatgpt","tokens":{"id_token":"fake"}}')
        (self.root / "config.toml").write_text("[mcp_servers.forbidden]")
        (self.root / "AGENTS.md").write_text("unrelated")
        self.enterContext(
            patch.dict(
                os.environ,
                VMA_CRITIC_BACKEND="codex_isolated",
                VMA_CRITIC_URL="https://unused.invalid",
                VMA_CRITIC_MODEL="unused",
                VMA_CRITIC_API_KEY="private",
                OPENAI_API_KEY="private",
                CODEX_THREAD_ID="private",
                CODEX_HOME=str(self.root),
            )
        )
        self.enterContext(patch("httpx.Client", side_effect=AssertionError("API fallback")))
        self.which = self.enterContext(patch("shutil.which", return_value="codex.exe"))
        self.launch = self.enterContext(patch("subprocess.Popen", side_effect=self.spawn))
        self.roots = []
        self.images = []
        self.prompt = "只返回 JSON\n{}"
        self.events = [
            {"type": "thread.started", "thread_id": "one"},
            {"type": "turn.started"},
            {
                "type": "item.completed",
                "item": {
                    "id": "i",
                    "type": "agent_message",
                    "phase": "final_answer",
                    "text": '{"final":"测试"}',
                },
            },
            {"type": "turn.completed", "usage": {"input_tokens": 1}},
        ]

    def spawn(self, cmd, *, cwd, env, stdin, **kwargs):
        home = Path(env["CODEX_HOME"])
        self.roots.append(cwd.parent)
        self.assertFalse(cwd.resolve().is_relative_to(cli.REPO))
        self.assertNotEqual(home, self.root)
        self.assertEqual(home.parent, cwd.parent)
        self.assertEqual({p.name for p in home.iterdir()}, {"config.toml", "auth.json"})
        self.assertEqual(
            json.loads((home / "auth.json").read_bytes()), json.loads(self.auth.read_bytes())
        )
        (home / "lock").touch()
        cfg = tomllib.loads((home / "config.toml").read_text(encoding="utf8"))
        self.assertEqual(cfg["mcp_servers"], {})
        self.assertEqual(cfg["history"]["persistence"], "none")
        self.assertEqual(cfg["approval_policy"], "never")
        self.assertEqual(cfg["web_search"], "disabled")
        if os.name == "nt":
            self.assertEqual(cfg["windows"]["sandbox"], "mxc")
            self.assertEqual(env["SYSTEMDRIVE"], os.environ["SYSTEMDRIVE"])
        self.assertTrue(cfg["features"]["skip_host_skill_discovery"])
        self.assertFalse(cfg["agents"]["enabled"])
        for key in (
            "apps",
            "hooks",
            "plugins",
            "memories",
            "shell_tool",
            "unified_exec",
            "multi_agent_v2",
            "code_mode_host",
        ):
            self.assertFalse(cfg["features"][key])
        self.assertNotIn("private", env.values())
        self.assertNotIn("private", cmd)
        self.assertFalse(kwargs["shell"])
        self.assertEqual(cmd[1], "exec")
        self.assertEqual(cmd[cmd.index("--sandbox") + 1], "read-only")
        for flag in (
            "--json",
            "--skip-git-repo-check",
            "--ephemeral",
            "--strict-config",
            "--ignore-rules",
        ):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[-2:], ["--", "-"])
        self.assertEqual(stdin.read().decode("utf8"), self.prompt)
        names = [f"frame_{n:03d}.jpg" for n in range(1, len(self.images) + 1)]
        self.assertEqual(sorted(p.name for p in cwd.iterdir()), names)
        self.assertEqual([cmd[i + 1] for i, x in enumerate(cmd) if x == "-i"], names)
        for name, url in zip(names, self.images):
            self.assertEqual((cwd / name).read_bytes(), base64.b64decode(url.split(",")[1]))
        proc = self.proc = MagicMock()
        proc.__enter__.return_value = proc
        proc.wait.return_value = 0
        proc.poll.return_value = None
        proc.stdout = (
            e if isinstance(e, bytes) else (json.dumps(e) + "\n").encode() for e in self.events
        )
        return proc

    def call(self):
        result = self.root / f"result-{len(self.roots)}"
        try:
            backend, config = settings()
            self.assertEqual(backend, "codex_isolated")
            return cli.infer(*config, self.prompt, self.images, result)
        finally:
            self.assertTrue(all(not r.exists() for r in self.roots))

    def test_fresh_empty_cwd_minimal_home_and_anonymous_frames(self):
        self.assertEqual(self.call(), {"final": "测试"})
        self.images = ["data:image/jpeg;base64,YQ==", "data:image/jpeg;base64,Yg=="]
        self.assertEqual(self.call(), {"final": "测试"})
        self.assertNotEqual(*self.roots)
        self.assertEqual(json.loads((self.root / "result-1/run.json").read_bytes())["inspect"], [])

    def test_block_first_native_event_without_reading_next_line(self):
        for kind in (
            "command_execution",
            "file_change",
            "mcp_tool_call",
            "web_search",
            "collab_tool_call",
            "image_generation",
            "read_file",
            "function_call",
            "unknown",
        ):
            for stage in ("item.started", "item.updated", "item.completed"):
                with self.subTest(kind=kind, stage=stage):

                    def events(stage=stage, kind=kind):
                        yield {"type": "thread.started", "thread_id": "one"}
                        yield {"type": "turn.started"}
                        yield {"type": stage, "item": {"type": kind}}
                        self.fail("read past a forbidden event")

                    self.events = events()
                    with self.assertRaises(cli.IsolationViolation):
                        self.call()
                    self.proc.kill.assert_called_once()
        self.assertFalse(list(self.root.glob("result-*/raw.md")))

    def test_incomplete_extra_or_malformed_stream(self):
        good = self.events
        for self.events in (
            good[:-1],
            good + [{"type": "tool.started"}],
            good + [b"bad\n"],
            [b'{"type":"tool.started","type":"thread.started","thread_id":"one"}\n', *good[1:]],
            good[:2] + [dict(good[2], item=dict(good[2]["item"], tool_calls=[{}]))] + good[3:],
        ):
            with self.assertRaises(cli.IsolationViolation):
                self.call()
        self.assertFalse(list(self.root.glob("result-*/raw.md")))

    def test_only_exact_pre_turn_disabled_notice(self):
        good = self.events
        notice = cli.CODE_MODE_DISABLED
        self.events = [good[0], notice, *good[1:]]
        self.assertEqual(self.call(), {"final": "测试"})
        self.events = [good[0], cli.CODE_MODE_WARNING, *good[1:]]
        self.assertEqual(self.call(), {"final": "测试"})
        for self.events in (
            [good[0], dict(notice, item=dict(notice["item"], severity="error")), *good[1:]],
            [good[0], notice, notice, *good[1:]],
            [good[0], dict(notice, item=dict(notice["item"], message="other")), *good[1:]],
            [*good[:2], notice, *good[2:]],
        ):
            with self.assertRaises(cli.IsolationViolation):
                self.call()

    def test_block_repository_paths_including_nested_tool_json(self):
        for path in (str(cli.REPO), cli.REPO.as_posix().upper(), json.dumps(str(cli.REPO))):
            self.prompt = "protocol\n" + json.dumps(
                {"history": [{"role": "tool", "content": [path]}]}
            )
            with self.assertRaises(cli.IsolationViolation):
                self.call()
        self.launch.assert_not_called()

    def test_missing_cli_or_login_never_falls_back(self):
        self.which.return_value = None
        with self.assertRaisesRegex(RuntimeError, "CLI"):
            self.call()
        self.which.return_value = "codex.exe"
        self.auth.write_text('{"auth_mode":"apikey","OPENAI_API_KEY":"private"}')
        with self.assertRaisesRegex(RuntimeError, "ChatGPT"):
            self.call()
        self.auth.unlink()
        with self.assertRaisesRegex(RuntimeError, "auth.json"):
            self.call()
        for backend in ("", "auto", "codex"):
            with (
                patch.dict(os.environ, VMA_CRITIC_BACKEND=backend),
                self.assertRaisesRegex(RuntimeError, "VMA_CRITIC_BACKEND"),
            ):
                self.call()
        self.launch.assert_not_called()

    def test_launch_failure_cleans_up_and_stops(self):
        def fail(cmd, *, cwd, env, **kwargs):
            self.roots.append(cwd.parent)
            self.assertTrue((Path(env["CODEX_HOME"]) / "auth.json").is_file())
            raise OSError("launch failed")

        self.launch.side_effect = fail
        with self.assertRaisesRegex(OSError, "launch failed"):
            self.call()
        self.assertEqual(json.loads((self.root / "result-0/run.json").read_bytes())["exit_code"], 1)

    def test_reject_temp_parent_in_project(self):
        with (
            patch("tempfile.gettempdir", return_value=str(cli.REPO)),
            self.assertRaisesRegex(RuntimeError, "outside the repo"),
        ):
            self.call()
        self.launch.assert_not_called()
