"""Synthetic media through the installed Codex binary and an offline Responses fixture."""

import importlib.util
import io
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
    from langchain_core.language_models.fake_chat_models import (
        FakeMessagesListChatModel,
    )
    from langchain_core.messages import AIMessage
    from PIL import ImageFont

    from critic import app_server, codex_isolated, worker
    from critic.dialogue import _exchange, history, message_critic
    from critic.evidence import evidence_id
    from critic.inference import InferenceModel
    from experiments.critic_005.run import render
    from experiments.critic_007.calibration import render as render_av
    from experiments.critic_007.run import screen


def loopback_config(port):
    return codex_isolated.CONFIG.replace(
        'forced_login_method = "chatgpt"',
        f"""
model_provider = "loopback"
check_for_update_on_startup = false
analytics.enabled = false
model_providers.loopback.name = "Loopback"
model_providers.loopback.base_url = "http://127.0.0.1:{port}/v1"
model_providers.loopback.wire_api = "responses"
model_providers.loopback.requires_openai_auth = false
model_providers.loopback.request_max_retries = 0
model_providers.loopback.stream_max_retries = 0""",
    )


class Responses(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        if not self.path.endswith("/responses") or not self.server.answers:
            self.send_error(400)
            return
        obj = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(obj)
        answer = self.server.answers.pop(0)
        n = len(self.server.requests)
        if answer is None:
            self.send_error(400)
            return
        msg = {
            "type": "message",
            "id": f"msg_{n}",
            "role": "assistant",
            "status": "completed",
            "phase": "final_answer",
            "content": [{"type": "output_text", "text": json.dumps(answer), "annotations": []}],
        }
        events = [
            {"type": "response.created", "response": {"id": f"resp_{n}"}},
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {**msg, "content": [], "status": "in_progress"},
            },
            {"type": "response.output_item.done", "output_index": 0, "item": msg},
            {
                "type": "response.completed",
                "response": {
                    "id": f"resp_{n}",
                    "status": "completed",
                    "output": [msg],
                    "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
                },
            },
        ]
        if getattr(self.server, "emit_opaque_item", False):
            item = {
                "type": "reasoning",
                "id": f"rs_{n}",
                "summary": [{"type": "summary_text", "text": "SYNTHETIC_ONLY"}],
            }
            events[1]["output_index"] = events[2]["output_index"] = 1
            events[3]["response"]["output"].insert(0, item)
            events[1:1] = [
                {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {**item, "summary": []},
                },
                {"type": "response.output_item.done", "output_index": 0, "item": item},
            ]
        body = b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def records(root):
    return sorted(
        (json.loads(p.read_bytes()) for p in root.glob("calls/*/response/run.json")),
        key=lambda row: row["started"],
    )


@unittest.skipUnless(HAS_CHAIN and shutil.which("codex"), "requires local Codex CLI and LangChain")
class AppServerTest(unittest.TestCase):
    def setUp(self):
        Path(".local/tmp").mkdir(parents=True, exist_ok=True)
        self.batch = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".local/tmp"))).resolve()
        self.video = self.batch / "media/clip.mp4"
        self.drawn = self.video.with_name("drawn.json")
        render(self.video.parent, False, ImageFont.load_default(size=32))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Responses)
        self.server.answers = []
        self.server.requests = []
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        home = self.batch / "synthetic"
        home.mkdir()
        (home / "auth.json").write_text('{"auth_mode":"chatgpt","tokens":{"id_token":"fixture"}}')
        self.enterContext(
            patch.dict(
                os.environ,
                CODEX_HOME=str(home),
                VMA_CRITIC_BACKEND="codex_isolated",
                VMA_CRITIC_CODEX_MODEL="",
                VMA_CRITIC_AUDIO="auto",
                VMA_CRITIC_VIDEO="auto",
                NO_PROXY="127.0.0.1,localhost",
                HTTP_PROXY="http://127.0.0.1:1",
                HTTPS_PROXY="http://127.0.0.1:1",
            )
        )
        self.enterContext(patch.object(app_server, "PROVIDER", "loopback"))
        self.enterContext(
            patch.object(codex_isolated, "CONFIG", loopback_config(self.server.server_port))
        )

    def test_ten_observations_and_two_separate_exchanges(self):
        frame = {"action": "inspect_frame", "args": {"film": "A", "second": 1}}
        lookup = {"action": "find_screen_text", "args": {"film": "A", "query": "%"}}
        self.server.answers.extend(
            [
                frame,
                frame,
                *([lookup] * 8),
                {"final": "sealed"},
                {"pass": True},
                {"action": "message_director", "args": {"message": "ok"}},
            ]
        )
        screen(self.batch, self.video, self.drawn)
        trial = self.batch / "trial"
        rows = records(trial)
        self.assertEqual(len(rows), 11)
        self.assertEqual(len({r["pid"] for r in rows}), 1)
        self.assertEqual(len({r["thread_id"] for r in rows}), 1)
        self.assertEqual(len({r["turn_id"] for r in rows}), 11)
        self.assertEqual([r["images_sent"] for r in rows], [0, 1] + [0] * 9)
        self.assertEqual(rows[2]["context"]["images"], 2)
        self.assertEqual(rows[2]["context"]["attachments"], 1)
        self.assertEqual([r["start"] for r in rows], [0, *range(3, 22, 2)])
        self.assertNotIn("message_director", str(self.server.requests))
        self.assertNotIn(str(self.batch.name), str(self.server.requests))
        self.assertNotIn("You are Codex", str(self.server.requests[0]["input"]))
        folder = self.batch / "discussion"
        model = InferenceModel(work=folder / "calls", discussion=True)
        with model.session():
            self.assertEqual(_exchange(folder, "first", 10, model)["kind"], "pass")
            self.assertEqual(_exchange(folder, "second", 10, model)["critic"], "ok")
        a, b = records(folder)
        self.assertNotEqual(a["thread_id"], rows[0]["thread_id"])
        self.assertEqual(a["thread_id"], b["thread_id"])
        self.assertEqual(b["images_sent"], 0)
        self.assertEqual(len(self.server.requests), 13)
        self.assertIn("sealed", str(self.server.requests[-1]))

    def test_collapsed_view_replaces_thread_only_and_replays_restored_image(self):
        keys = [SimpleNamespace(hex=f"{i:032x}") for i in range(3)]
        key = evidence_id({"id": keys[0].hex})
        self.server.answers.extend(
            [
                {"action": "inspect_frame", "args": {"film": "A", "second": 1}},
                {
                    "action": "manage_context",
                    "args": {"operation": "collapse", "evidence": key, "summary": "glyph"},
                },
                {"action": "manage_context", "args": {"operation": "restore", "evidence": key}},
                {"final": "ok"},
            ]
        )
        with patch("critic.protocol.uuid4", side_effect=keys):
            screen(self.batch, self.video, self.drawn)
        trial = self.batch / "trial"
        rows = records(trial)
        self.assertEqual(len({r["pid"] for r in rows}), 1)
        self.assertEqual(len({r["thread_id"] for r in rows}), 2)
        self.assertEqual([r["images_sent"] for r in rows], [0, 1, 0, 1])
        self.assertEqual([r["start"] for r in rows], [0, 3, 0, 7])
        self.assertIn(key, str(self.server.requests[1]))
        self.assertIn("glyph", str(self.server.requests[2]))
        self.assertNotIn("data:image", str(self.server.requests[2]))
        self.assertIn("data:image", str(self.server.requests[3]))

    def test_real_binary_audio_echo_delta_fold_and_discussion(self):
        from base64 import b64encode

        self.server.emit_opaque_item = True
        video, drawn = render_av(self.batch / "playback")
        keys = [SimpleNamespace(hex=f"{i:032x}") for i in range(4)]
        key = evidence_id({"id": keys[0].hex})
        self.server.answers.extend(
            [
                {
                    "action": "inspect_clip",
                    "args": {"film": "A", "start": 0, "end": 1, "mode": "av", "fps": 4},
                },
                {"action": "find_screen_text", "args": {"film": "A", "query": "Q"}},
                {
                    "action": "manage_context",
                    "args": {"operation": "collapse", "evidence": key, "summary": "clip"},
                },
                {"action": "manage_context", "args": {"operation": "restore", "evidence": key}},
                {"final": "sealed"},
                {"pass": True},
                {"final": "reply"},
            ]
        )
        with patch("critic.protocol.uuid4", side_effect=keys):
            screen(self.batch, video, drawn)
        trial = self.batch / "trial"
        rows = records(trial)
        self.assertEqual([r["media_sent"] for r in rows], [0, 1, 0, 0, 1])
        self.assertEqual([r["images_sent"] for r in rows], [0, 4, 0, 0, 4])
        self.assertEqual(len({r["pid"] for r in rows}), 1)
        self.assertEqual(len({r["thread_id"] for r in rows}), 2)
        (wav,) = (trial / "evidence").glob("*.wav")
        url = "data:audio/wav;base64," + b64encode(wav.read_bytes()).decode()
        self.assertNotIn("data:audio/", str(self.server.requests[0]["input"]))
        self.assertIn(url, str(self.server.requests[1]["input"]))
        self.assertNotIn(url, str(self.server.requests[3]["input"]))
        self.assertIn(url, str(self.server.requests[4]["input"]))
        self.assertNotIn("vma:audio:", str(self.server.requests))
        for path in trial.glob("calls/*/response/events.jsonl"):
            self.assertNotIn("SYNTHETIC_ONLY", path.read_text(encoding="utf8"))
        folder = self.batch / "discussion"
        model = InferenceModel(work=folder / "calls", discussion=True)
        with model.session():
            _exchange(folder, "first", 10, model)
            _exchange(folder, "second", 10, model)
        a, b = records(folder)
        self.assertEqual((a["media_sent"], b["media_sent"]), (1, 0))
        self.assertEqual(a["thread_id"], b["thread_id"])
        self.assertNotIn(a["thread_id"], {r["thread_id"] for r in rows})
        self.assertIn(url, str(self.server.requests[5]["input"]))

    def test_worker_between_clients_and_recovery(self):
        self.server.answers.extend(
            [
                {"final": "original"},
                {"pass": True},
                {"action": "message_director", "args": {"message": "second reply"}},
                {"action": "inspect_frame", "args": {"film": "A", "second": 0.5}},
                None,
                {"action": "message_director", "args": {"message": "after failure"}},
                {"pass": True},
            ]
        )
        screen(self.batch, self.video, self.drawn)
        folder = self.batch / "discussion"
        # Inject the localhost fixture only into this test's worker subprocess.
        # No test-specific provider switch or unauthenticated mode in the product.
        boot = (
            "from critic import app_server,codex_isolated; "
            f"codex_isolated.CONFIG={codex_isolated.CONFIG!r}; app_server.PROVIDER='loopback'; "
            "from critic.worker import serve; import sys; from pathlib import Path; "
            "serve(Path(sys.argv[1]),sys.argv[2])"
        )
        script = (
            "from creative_library import films; films.ROOT=None\n"
            "from critic import worker; import subprocess,sys,runpy\n"
            f"worker._command=lambda folder,gen:[sys.executable,'-c',{boot!r},str(folder),gen]\n"
            "runpy.run_module('critic.dialogue',run_name='__main__')"
        )

        def send(text, fail=False):
            p = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    script,
                    str(folder),
                    "--message-critic",
                    text,
                ],
                env=dict(os.environ, VMA_CRITIC_IDLE_SECONDS="12", PYTHONUTF8="1"),
                capture_output=True,
                check=False,
                encoding="utf8",
                timeout=60,
            )
            if fail:
                self.assertNotEqual(p.returncode, 0)
                self.assertRegex(p.stderr, "Codex did not answer: .*400(.|\n)*由用户选")  # why, and what the user can do
            else:
                self.assertEqual(p.returncode, 0, p.stderr)
                return json.loads(p.stdout)

        def wait_for_exit():
            end = time.monotonic() + 20
            while worker.active(folder) and time.monotonic() < end:
                time.sleep(0.1)
            self.assertFalse(worker.active(folder))

        self.addCleanup(wait_for_exit)
        self.assertEqual(send("first")["kind"], "pass")
        self.assertEqual(send("second")["critic"], "second reply")
        a, b = records(folder)
        self.assertEqual((a["pid"], a["thread_id"]), (b["pid"], b["thread_id"]))
        send("interrupted", True)
        self.assertEqual(send("recover")["id"], 3)
        self.assertIn("second reply", str(self.server.requests[-1]))
        self.assertNotIn("interrupted", str(self.server.requests[-1]))
        self.assertNotEqual(records(folder)[-1]["thread_id"], a["thread_id"])
        wait_for_exit()
        self.assertEqual(send("idle recovery")["id"], 4)
        self.assertIn("after failure", str(self.server.requests[-1]))
        self.assertFalse(self.server.answers)


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class BoundaryTest(unittest.TestCase):
    def test_turn_notification_can_precede_rpc_response_but_never_change_its_id(self):
        start = ("turn/started", {"turn": {"id": "u", "items": []}})
        ack = ("result", {"turn": {"id": "u", "status": "inProgress", "items": []}})
        user = {"type": "userMessage", "id": "first", "content": []}
        answer = {"type": "agentMessage", "id": "last", "text": "ok"}
        events = [
            start,
            ("item/started", {"turnId": "u", "item": user}),
            ("item/completed", {"turnId": "u", "item": user}),
            ("item/started", {"turnId": "u", "item": answer}),
            ("item/completed", {"turnId": "u", "item": answer}),
            ("turn/completed", {"turn": {"id": "u", "status": "completed", "items": [answer]}}),
        ]
        for i in range(4):
            srv = app_server.AppServer("unused", None)
            srv.thread = "t"
            with (
                patch.object(srv, "_send"),
                patch.object(srv, "_receive", side_effect=[*events[:i], ack, *events[i:]]),
            ):
                log = io.StringIO()
                info = {"thread_id": "t"}
                self.assertEqual(srv._turn({"input": []}, info, log), "ok")
                self.assertEqual(len(log.getvalue().splitlines()), 6)
        for bad in [
            [("turn/started", {"turn": {"id": "wrong", "items": []}}), ack],
            [start, ("item/started", {"turnId": "u", "item": {"type": "commandExecution"}})],
            [start, start],
        ]:
            with (
                patch.object(srv, "_send"),
                patch.object(srv, "_receive", side_effect=bad),
                self.assertRaises(codex_isolated.IsolationViolation),
            ):
                srv._turn({"input": []}, {}, io.StringIO())

    def test_opaque_provider_events_are_paired_but_never_stored(self):
        srv = app_server.AppServer("unused", None)
        srv.thread = "t"
        user = {"type": "userMessage", "id": "first", "content": []}
        opaque = {"type": "reasoning", "id": "middle", "summary": ["PRIVATE"], "content": []}
        answer = {"type": "agentMessage", "id": "last", "text": "ok"}

        def item_events(item):
            return [
                (method, {"turnId": "u", "item": item})
                for method in ("item/started", "item/completed")
            ]

        def run(item=opaque, delta_id="middle", completed=None):
            opened, closed = item_events(item)
            events = [
                ("turn/started", {"turn": {"id": "u", "items": []}}),
                *item_events(user),
                opened,
                (
                    "item/reasoning/summaryTextDelta",
                    {"turnId": "u", "itemId": delta_id, "delta": "PRIVATE"},
                ),
                closed,
                *item_events(answer),
                (
                    "turn/completed",
                    {
                        "turn": {
                            "id": "u",
                            "status": "completed",
                            "items": completed or [item, answer],
                        }
                    },
                ),
            ]
            info = {"thread_id": "t"}
            log = io.StringIO()
            with (
                patch.object(
                    srv,
                    "_rpc",
                    return_value={"turn": {"id": "u", "status": "inProgress", "items": []}},
                ),
                patch.object(srv, "_receive", side_effect=events),
            ):
                result = srv._turn({"input": []}, info, log)
            self.assertNotIn("PRIVATE", log.getvalue())
            return result, info, [json.loads(line) for line in log.getvalue().splitlines()]

        answer_text, info, events = run()
        self.assertEqual(answer_text, "ok")
        self.assertEqual(len(events), 8)
        for changes in (
            {"delta_id": "foreign"},
            {"completed": [dict(opaque, id="different"), answer]},
            {"item": dict(opaque, tool_calls=[{}])},
            {"item": dict(opaque, type="commandExecution")},
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaises(codex_isolated.IsolationViolation),
            ):
                run(**changes)

    def test_forbidden_rpc_and_cross_thread_input(self):
        for event in (
            {"id": 1, "method": "item/tool/call", "params": {}},
            {"method": "unknown", "params": {}},
            {"method": "warning", "params": {"threadId": "t", "message": "other"}},
            {"method": "thread/started", "params": {"thread": {"id": "other", "ephemeral": True}}},
            {"method": "account/updated", "params": {"authMode": "apikey"}},
            {"method": "item/started", "params": {"threadId": "foreign", "turnId": "u"}},
            {"method": "remoteControl/status/changed", "params": {"status": "connected"}},
            {"id": 2, "result": {}},
        ):
            srv = app_server.AppServer("unused", None)
            srv.thread = "t"
            srv.proc = SimpleNamespace(stdout=io.BytesIO(json.dumps(event).encode() + b"\n"))
            with self.assertRaises(codex_isolated.IsolationViolation):
                srv._receive()

    def test_a_quota_that_is_used_up_is_told_in_the_services_own_words(self):
        # As the real App Server 0.178.0-alpha.5 answers an HTTP 429: first the state of the thread, then the reason.
        srv = app_server.AppServer("unused", None)
        srv.thread = "t"
        events = [
            {"method": "thread/status/changed", "params": {"threadId": "t", "status": {"type": "systemError"}}},
            {"method": "error", "params": {"threadId": "t", "error": {"message": "You've hit your usage limit."}}},
        ]
        srv.proc = SimpleNamespace(stdout=io.BytesIO(b"".join(json.dumps(e).encode() + b"\n" for e in events)))
        with self.assertRaisesRegex(codex_isolated.NoAnswer, "did not answer: You've hit your usage limit"):
            srv._receive()

    def test_out_of_order_or_native_items_do_not_reach_graph(self):
        srv = app_server.AppServer("unused", None)
        srv.thread = "t"
        first = ("turn/started", {"turn": {"id": "u", "items": []}})
        with patch.object(
            srv, "_rpc", return_value={"turn": {"status": "inProgress", "id": "u", "items": []}}
        ):
            for method, turn, kind in [
                ("item/started", "u", "commandExecution"),
                ("item/started", "u", "mcpToolCall"),
                ("item/started", "u", "agentMessage"),
                ("item/started", "stale", "userMessage"),
                ("item/completed", "u", "userMessage"),
                ("item/started", "u", "contextCompaction"),
                ("other", "u", "userMessage"),
            ]:
                item = {"type": kind, "id": "id"}
                event = (method, {"turnId": turn, "item": item})
                with (
                    patch.object(srv, "_receive", side_effect=[first, event]),
                    self.assertRaises(codex_isolated.IsolationViolation),
                ):
                    srv._turn({"input": []}, {}, io.StringIO())

    def test_another_provider_goes_on_and_a_bad_answer_is_not_written_down(self):
        Path(".local/tmp").mkdir(parents=True, exist_ok=True)
        batch = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".local/tmp"))).resolve()
        video = batch / "media/clip.mp4"
        drawn = video.with_name("drawn.json")
        folder = batch / "discussion"
        render(video.parent, False, ImageFont.load_default(size=32))
        fake = FakeMessagesListChatModel(
            responses=[
                AIMessage(content='{"action":"inspect_frame","args":{"film":"A","second":1}}'),
                AIMessage(content=[{"type": "text", "text": '{"final":"ok"}'}]),
            ]
        )
        with (
            patch.dict(
                os.environ, VMA_CRITIC_BACKEND="langchain", VMA_CRITIC_MODEL="vendor:choice"
            ),
            patch("critic.providers.init_chat_model", return_value=fake) as init,
        ):
            screen(batch, video, drawn)
            init.assert_called_once_with("choice", model_provider="vendor", max_retries=0)
        alt = FakeMessagesListChatModel(
            responses=[
                AIMessage(content='{"pass":true}'),
                AIMessage(content='{"action":"message_director","args":{"message":"ok"}}'),
            ]
        )
        self.assertEqual(message_critic(folder, "one", model=alt)["kind"], "pass")
        self.assertEqual(message_critic(folder, "two", model=alt)["kind"], "message")
        self.assertEqual(len(records(folder)), 2)
        for answer in (
            AIMessage(content='{"pass":true,"pass":true}'),
            AIMessage(content="{}", tool_calls=[{"name": "read_file", "args": {}, "id": "x"}]),
        ):
            with self.assertRaises(ValueError):
                message_critic(folder, "bad", model=FakeMessagesListChatModel(responses=[answer]))
        self.assertEqual(len(history(folder)), 2)
