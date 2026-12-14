"""Loopback-only integration test with a deterministic, non-agent model endpoint."""

import importlib.util
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from PIL import ImageFont

    from critic.dialogue import discuss, history
    from critic.harness import run_agent
    from critic.inference import InferenceModel
    from critic.screening import Film, media_tools
    from experiments.critic_005.run import render
    from experiments.critic_007.audit import audit
    from experiments.critic_007.run import screen
    from tools.render_text import make_screen_lookup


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
        Path(".local").mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=".local")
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
        for body in self.server.requests:
            self.assertEqual(set(body), {"messages", "model", "stream"})
            self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
            self.assertNotIn(str(self.root.name), json.dumps(body))
            self.assertNotIn("test-only-secret", json.dumps(body))
            blocks = body["messages"][1]["content"]
            data = json.loads(blocks[0]["text"])
            self.assertEqual(
                {t["name"] for t in data["available_actions"]},
                {"inspect_clip", "inspect_frame", "find_screen_text"},
            )
            self.assertTrue(
                all(p["image_url"]["url"].startswith("data:image/jpeg;base64,") for p in blocks[1:])
            )
        self.assertIn("director answer", json.dumps(self.server.requests[-1]))
        self.assertNotIn("director answer", json.dumps(self.server.requests[0]))

    def test_deny_tools_and_extra_arguments(self):
        for name in ["apply_patch", "shell", "spawn_agent", "functions.exec", "read_file"]:
            self.respond(action=name, args={})
        self.respond(action="inspect_frame", args={"film": "A", "second": 1, "path": "other"})
        self.respond(action="find_screen_text", args={"film": "A", "query": {"file": "other"}})
        self.respond(action="inspect_frame", args={"film": "A", "second": float("nan")})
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
