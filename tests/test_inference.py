"""Offline inference checks with a loopback API."""

import base64
import importlib.util
import json
import os
import re
import tempfile
import threading
import tomllib
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest.mock import patch

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from PIL import ImageFont

    from creative_library import films, meaning, notes
    from critic import codex_isolated as cli
    from critic.dialogue import (
        INVITATION,
        _exchange,
        discuss,
        history,
        message_critic,
        read_review,
    )
    from critic.harness import run_agent
    from critic.inference import InferenceModel, settings
    from critic.references import looked_at, screening_tools, shelf
    from critic.screening import Film, media_tools
    from critic.selection import SelectionError
    from critic.skills import CORE, SPECIALTIES
    from experiments.critic_005.run import render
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
    def endpoint(self):
        server = HTTPServer(("127.0.0.1", 0), Endpoint)
        server.requests = []
        server.answers = []
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        Path(".local/tmp").mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=".local/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / "media/clip.mp4"
        self.drawn = self.video.with_name("drawn.json")
        render(self.video.parent, False, ImageFont.load_default(size=32))
        self.server = self.endpoint()
        env = patch.dict(
            os.environ,
            VMA_CRITIC_BACKEND="api",
            VMA_CRITIC_URL=f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions",
            VMA_CRITIC_MODEL="loopback",
            VMA_CRITIC_API_KEY="test-only-secret",
        )
        env.start()
        self.addCleanup(env.stop)
        self.model = InferenceModel(work=self.root / "calls")
        self.tools = media_tools(
            {"A": Film(self.video, make_screen_lookup(self.drawn))}
        )

    def respond(self, **data):
        self.server.answers.append({"content": json.dumps(data)})

    def test_a_review_written_in_paragraphs_is_read_even_when_its_line_breaks_are_not_escaped(self):
        from critic.protocol import decode, parse_answer

        answer, = decode('{"final":"总体判断：好。\n\n问题：节奏偏慢。\t其余见上。"}')
        self.assertEqual(parse_answer(answer, []).content, "总体判断：好。\n\n问题：节奏偏慢。\t其余见上。")

    def test_a_word_before_the_request_does_not_end_the_review(self):
        from critic.protocol import decode

        self.assertEqual(decode('Check the middle density.\n\n{"action":"x","args":{}}'), [{"action": "x", "args": {}}])
        with self.assertRaises(ValueError):
            decode("Only prose.")

    def test_chat_completions_carries_wav_and_ordered_images(self):
        v, d = render_av(self.root / "playback")
        self.respond(
            action="inspect_clip", args={"film": "A", "start": 0, "end": 3, "fps": 4, "mode": "av"}
        )
        self.respond(final="ok")
        with patch.dict(os.environ, VMA_CRITIC_AUDIO="1", VMA_CRITIC_VIDEO="auto"):
            screen(self.root, v, d)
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
                {"inspect_clip", "inspect_frame", "find_screen_text", "read_skill"}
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

    def test_changing_api_address_never_moves_an_existing_discussion_implicitly(self):
        self.enterContext(patch("critic.selection.written", return_value={}))
        self.enterContext(patch("critic.selection.kept", return_value={}))
        self.enterContext(patch("critic.dialogue.kept", return_value={}))
        folder = self.root / "discussion"
        self.respond(action="inspect_frame", args={"film": "A", "second": 1})
        self.respond(final="first verdict")
        screen(self.root, self.video, self.drawn)
        other = self.endpoint()
        other.answers = [{"content": '{"final":"second reply"}'}, {"content": '{"final":"more"}'}]
        url = f"http://127.0.0.1:{other.server_port}/v1/chat/completions"
        new = dict(VMA_CRITIC_URL=url, VMA_CRITIC_MODEL="new-model", VMA_CRITIC_API_KEY="new-test-key")

        # Both endpoints are configured with their own key. Neither may get a turn by accident.
        for backend in ("", "api"):
            with patch.dict(os.environ, VMA_CRITIC_BACKEND=backend, **new):
                with self.assertRaisesRegex(SelectionError, "--critic api"):
                    discuss(folder, "not sent")
                self.assertEqual(history(folder), [])
                self.assertEqual(other.requests, [])
        self.assertEqual(len(self.server.requests), 2)
        self.respond(final="first reply")
        self.assertEqual(discuss(folder, "old question")["critic"], "first reply")
        with patch.dict(os.environ, VMA_CRITIC_BACKEND="", **new):
            self.assertEqual(discuss(folder, "transfer", critic="api")["critic"], "second reply")
            self.assertEqual(discuss(folder, "continue")["critic"], "more")
        self.assertEqual([req["model"] for req in other.requests], ["new-model", "new-model"])
        self.assertIn("old question", str(other.requests[0]))
        self.assertIn("first verdict", str(other.requests[0]))
        self.assertNotIn("not sent", str(other.requests))
        self.assertEqual(history(folder)[-1]["reviewer"]["service"], f"api@{url}")
        with self.assertRaisesRegex(SelectionError, "--critic api"):
            discuss(folder, "do not go back")
        self.assertEqual(len(self.server.requests), 3)
        self.assertEqual(len(history(folder)), 3)
        self.assertEqual(read_review(folder), "first verdict")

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

    def test_an_escaped_project_path_stops_before_the_discussion_is_sent(self):
        self.respond(final="sealed")
        screen(self.root, self.video, self.drawn)
        folder = self.root / "discussion"
        project = PureWindowsPath("D:/作品/试映")
        self.respond(final="received")
        with patch.object(cli, "OURS", {project}):
            message = json.dumps({"file": str(project / "clip.mp4")})
            with self.assertRaises(cli.IsolationViolation):
                discuss(folder, message)
            self.assertEqual(len(self.server.requests), 1)
            self.assertEqual(history(folder), [])
            self.assertEqual(discuss(folder, "请再看一遍试映片")["critic"], "received")
        self.assertEqual(len(self.server.requests), 2)
        self.assertEqual(read_review(folder), "sealed")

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
        self.assertEqual(discuss(self.root / "discussion", "explain")["critic"], "discussion")
        for offset in (0, 11):
            for i in range(11):
                messages = self.server.requests[offset + i]["messages"]
                packet = packet_from(messages[1]["content"])
                self.assertIn(f"动作上限 {10 - i}。", packet["budget"])
                names = set(packet["available_actions"])
                self.assertEqual("message_director" in names, offset > 0)
                self.assertIn("read_skill", names)
                self.assertEqual(bool(names - {"message_director", "read_skill"}), i < 10)
                if offset == 0:
                    self.assertNotIn("explain", str(packet))

    def test_a_verdict_never_comes_before_the_looks_asked_for_with_it(self):
        look = {"action": "find_screen_text", "args": {"film": "A", "query": "%"}}
        skill = {"action": "read_skill", "args": {"name": "review-visual"}}
        lines = [look, {"action": "delete_film", "args": {}}, {"final": "too early"}, skill, skill, look]
        self.server.answers.append({"content": "\n".join(map(json.dumps, lines))})
        self.respond(final="seen both")
        screen(self.root, self.video, self.drawn)
        self.assertEqual((self.root / "trial/raw.md").read_text(encoding="utf-8"), "seen both")
        result = json.loads((self.root / "trial/result.json").read_bytes())
        self.assertEqual([a["name"] for a in result["actions"]], ["find_screen_text", "read_skill", "find_screen_text"])
        self.assertEqual(len(self.server.requests), 2)

    def test_core_before_the_first_look_and_specialties_on_demand(self):
        self.respond(action="read_skill", args={"name": "review-explanation"})
        self.respond(action="inspect_frame", args={"film": "A", "second": 1})
        self.respond(final="first")
        screen(self.root, self.video, self.drawn, brief="给初学者讲清回声。", library=self.shelf())
        self.respond(action="read_skill", args={"name": "review-story"})
        self.respond(**{"pass": True})
        discuss(self.root / "discussion", "continue", limit=0)
        first, read, look, resumed, other = self.states()
        system = self.server.requests[0]["messages"][0]["content"]
        self.assertEqual(list(CORE), ["review-film", "review-concept"])
        self.assertEqual(first["history"][-1]["content"][3:5], list(CORE.values()))
        for name, (question, body) in SPECIALTIES.items():
            self.assertEqual(question in system, name != "review-sound")
            self.assertNotIn(body, system)
            self.assertNotIn(body, str(first))
        self.assertEqual(read["history"][-1]["content"], [SPECIALTIES["review-explanation"][1]])
        self.assertNotIn("evidence", read["history"][-1])
        for key in ("budget", "reference_budget"):
            self.assertEqual(first[key], read[key])
        self.assertEqual(read["context"]["text_chars"], 0)
        self.assertEqual(read["context"]["management_remaining"], 10)
        self.assertEqual(system, self.server.requests[2]["messages"][0]["content"])
        self.assertIn("evidence", look["history"][-1])
        self.assertEqual(resumed["history"].count(read["history"][-1]), 1)
        self.assertNotIn("review-explanation", resumed["context"]["unread_skills"])
        self.assertEqual(other["history"][-1]["content"], [SPECIALTIES["review-story"][1]])
        result = json.loads((self.root / "trial/result.json").read_bytes())
        self.assertEqual(result["skills"], [*CORE, "review-explanation"])
        self.assertEqual(read_review(self.root / "discussion"), "first")

    def test_can_read_all_five_specialties_after_the_last_look_with_audio(self):
        for _ in range(10):
            self.respond(action="find_screen_text", args={"film": "A", "query": "%"})
        for name in SPECIALTIES:
            self.respond(action="read_skill", args={"name": name})
        self.respond(final="done")
        with patch.dict(os.environ, VMA_CRITIC_AUDIO="1"):
            screen(self.root, self.video, self.drawn)
        states = self.states()
        self.assertIn(SPECIALTIES["review-sound"][0], self.server.requests[0]["messages"][0]["content"])
        self.assertEqual(states[10]["available_actions"], ["read_skill"])
        self.assertEqual(states[-1]["available_actions"], [])
        self.assertEqual(states[-1]["context"]["text_chars"], states[10]["context"]["text_chars"])

    def test_only_unread_and_available_specialties_can_be_requested(self):
        self.respond(action="read_skill", args={"name": "review-story"})
        self.respond(final="first")
        screen(self.root, self.video, self.drawn)
        for name in ("review-story", "review-sound", *CORE, "render-film", "../README.md"):
            self.respond(action="read_skill", args={"name": name})
            with self.assertRaisesRegex(ValueError, "Unavailable tool option"):
                discuss(self.root / "discussion", "next")
        self.assertEqual(history(self.root / "discussion"), [])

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


    def shelf(self):
        """A library with one film by somebody else, one of our own and a word from the user."""
        ref, library = self.root / "private-name", self.root / "library"
        render(ref, True, ImageFont.load_default(size=32))
        (ref / "drawn.json").unlink()
        with films.library(library, new=True) as db:
            db.execute("INSERT INTO films VALUES (1, '参考片名', '一句话', 'HOST_ORIGIN', 0, ?, '1', 3)", (str(ref / "clip.mp4"),))
            films.describe(db, 1, ["0:01-0:02 圆点移动〔HOST_DEVICE〕"])
            db.execute("INSERT INTO films VALUES (2, '丢失的片', 'x', 'x', 0, 'gone.mp4', '2', 3)")
            db.execute("INSERT INTO shots VALUES (2, 0, 1, '圆点', 0, '')")
            db.execute("INSERT INTO films VALUES (9, 'OUR_FILM', '圆点', 'x', 1, 'gone too.mp4', '9', 3)")
            db.execute("INSERT INTO shots VALUES (9, 0, 1, 'OUR_SHOT 圆点', 0, '')")
        notes.write(library, "反馈", "HOST_REVIEW 圆点", "HOST_EVIDENCE", "OUR_FILM")
        return library

    def states(self):
        return [packet_from(r["messages"][1]["content"]) for r in self.server.requests]

    def test_the_shelf_is_open_to_every_review_and_holds_only_other_peoples_films(self):
        library = self.shelf()
        self.respond(action="search_reference", args={"query": "圆点 没有的词"})
        self.respond(action="open_reference", args={"film": "R1"})
        self.respond(action="inspect_clip", args={"film": "R1", "start": 1, "end": 2})
        self.respond(action="inspect_frame", args={"film": "A", "second": 1})
        self.respond(final="done")
        screen(self.root, self.video, self.drawn, library=library)
        states, sent = self.states(), json.dumps(self.server.requests, ensure_ascii=False)
        self.assertIn("R1 参考片名：一句话，0:03", states[0]["history"][-1]["content"][-1])
        found = json.loads(states[1]["history"][-1]["content"][0])
        self.assertEqual(found, {"films": [], "shots": [{"film": "R1", "start": 1.0, "end": 2.0, "what": "开场：圆点移动"}], "total": 1, "similar": []})
        self.assertEqual([len(attachments(r["messages"][1]["content"])) for r in self.server.requests], [0, 0, 2, 3, 4])
        for hidden in ("OUR_", "HOST_", "private-name", "gone", "丢失的片"):
            self.assertNotIn(hidden, sent)
        self.assertEqual([s["budget"] for s in states], ["剩余观察动作上限 10。"] * 4 + ["剩余观察动作上限 9。"])
        self.assertEqual([re.findall(r"\d+", s["reference_budget"]) for s in states], [["10"], ["9"], ["8"], ["7"], ["7"]])
        actions = json.loads((self.root / "trial/result.json").read_bytes())["actions"]
        self.assertEqual(looked_at(actions), {"seen": {"R1": ["全片概览", "1–2 秒"]}, "searched": ["圆点 没有的词"]})

    def test_the_names_that_the_director_gives_change_nothing_on_the_shelf(self):
        """What the Critic is told, what it finds and in which order: the same without names, with names and with quite other names."""
        import numpy as np

        def model(folder):  # what a text is about, in four numbers, so that any word added to it would move it
            def vectors(texts):
                rows = np.array([[0.1 + sum(c in t for c in group) for group in ("圆点", "猜问", "红蓝", "光线")] for t in texts], np.float32)
                return rows / np.linalg.norm(rows, axis=1, keepdims=True)
            return vectors

        render(self.root / "ref", True, ImageFont.load_default(size=32))
        seen = [a + b for a in ("圆形", "问题", "蓝色", "光") for b in ("移动", "变红", "出现", "连成线")]
        answers = []
        for names in ([""], ["让人猜", "红圆点", "光线", "问蓝点"], ["光线猜", "蓝", "圆点圆点"]):
            library = self.root / f"library{len(answers)}"
            (library / meaning.FOLDER).mkdir(parents=True)
            with films.library(library, new=True) as db:
                db.execute("INSERT INTO films VALUES (1, '参考片名', '一句话', 'x', 0, ?, '1', 3)", (str(self.root / "ref/clip.mp4"),))
                films.describe(db, 1, [f"{i / 6:.2f}-{(i + 1) / 6:.2f} {what}〔{names[i % len(names)]}〕".replace("〔〕", "") for i, what in enumerate(seen)])
            with patch.object(meaning, "missing", return_value=None), patch.object(meaning, "_model", model):
                tools = {tool.__name__: tool for tool in screening_tools(Film(self.video, None), library)}
                found = [tools["search_reference"](query) for query in ("猜", "圆点", "红", "光线", "让人猜 移动", "什么都没有")]
                with films.library(library) as db:
                    mine = [s["what"] for s in films.search(library, db, ["猜"])[1]]
            self.assertEqual(bool(mine), len(names) > 1)  # to the Director the names do matter
            answers.append([shelf(library), found, tools["open_reference"]("R1")[0]])
        self.assertEqual(answers[1], answers[0])
        self.assertEqual(answers[2], answers[0])

    def test_a_used_up_quota_ends_that_kind_of_look_only(self):
        library = self.shelf()
        for _ in range(11):
            self.respond(action="inspect_frame", args={"film": "R1", "second": 1})
        for _ in range(10):
            self.respond(action="find_screen_text", args={"film": "A", "query": "%"})
        self.respond(final="done")
        screen(self.root, self.video, self.drawn, library=library)
        states = self.states()
        self.assertNotIn("search_reference", states[10]["available_actions"])
        self.assertEqual(states[11]["history"][-1]["content"], ["查参考片的次数用完了，这次没有返回内容。"])
        self.assertIn("100%", str(states[12]["history"][-1]))
        self.assertEqual(states[21]["available_actions"], ["read_skill"])

    def test_a_film_can_be_out_of_looks_while_the_shelf_is_not(self):
        library = self.shelf()
        for _ in range(11):
            self.respond(action="find_screen_text", args={"film": "A", "query": "%"})
        self.respond(action="open_reference", args={"film": "R1"})
        self.respond(final="done")
        screen(self.root, self.video, self.drawn, library=library)
        states = self.states()
        self.assertEqual(states[11]["history"][-1]["content"], ["看本片的次数用完了，这次没有返回内容。"])
        self.assertIn("圆点移动", str(states[12]["history"][-1]["content"]))

    def test_the_discussion_has_the_same_shelf(self):
        library = self.shelf()
        self.respond(final="done")
        screen(self.root, self.video, self.drawn, library=library)
        self.respond(action="open_reference", args={"film": "R9"})
        self.respond(action="inspect_frame", args={"film": "R1", "second": 0})
        self.respond(final="ok")
        model = InferenceModel(work=self.root / "calls", discussion=True)
        self.assertEqual(_exchange(self.root / "discussion", "比较一下", 10, model, library)["critic"], "ok")
        self.assertIn("没有这部参考片", str(self.states()[2]))
        self.assertEqual(len(attachments(self.server.requests[-1]["messages"][1]["content"])), 1)

    def test_a_record_of_another_version_is_refused(self):
        record = json.loads(self.drawn.read_bytes())
        self.drawn.write_text(json.dumps({**record, "frames": record["frames"] * 2}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "lengths differ"):
            screen(self.root, self.video, self.drawn)
        self.assertFalse((self.root / "trial").exists())


class CodexHomeTest(unittest.TestCase):
    """What a Codex session is given to start with. The session itself is tested in test_sessions.py."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.auth = self.root / "auth.json"
        self.auth.write_text('{"auth_mode":"chatgpt","tokens":{"id_token":"fake"}}')
        self.enterContext(patch.dict(os.environ, VMA_CRITIC_BACKEND="codex_isolated", VMA_CRITIC_API_KEY="private",
                                     OPENAI_API_KEY="private", CODEX_THREAD_ID="private", CODEX_HOME=str(self.root)))
        self.which = self.enterContext(patch("shutil.which", return_value="codex.exe"))

    def test_an_empty_home_with_everything_switched_off(self):
        with cli._temporary_root() as root:
            self.assertFalse(root.resolve().is_relative_to(cli.REPO))
            env = cli._environment(root, self.auth)
            home = Path(env["CODEX_HOME"])
            self.assertEqual({p.name for p in home.iterdir()}, {"config.toml", "auth.json"})
            config = tomllib.loads((home / "config.toml").read_text(encoding="utf8"))
        self.assertFalse(root.exists())
        self.assertNotIn("private", env.values())
        self.assertEqual((config["mcp_servers"], config["approval_policy"], config["web_search"]), ({}, "never", "disabled"))
        for key in ("apps", "hooks", "plugins", "memories", "shell_tool", "unified_exec", "multi_agent_v2", "code_mode_host"):
            self.assertFalse(config["features"][key])

    def test_no_project_path_may_reach_the_model(self):
        for path in (str(cli.REPO), cli.REPO.as_posix().upper(), json.dumps(str(cli.REPO))):
            with self.assertRaises(cli.IsolationViolation):
                cli._check_prompt("protocol\n" + json.dumps({"history": [{"role": "tool", "content": [path]}]}))

    def test_unicode_paths_in_raw_and_nested_tool_results(self):
        # Exercise both roots even on a machine where the checkout has an ASCII name.
        program = PurePosixPath("/opt/工具/放映")
        project = PureWindowsPath("D:/Users/User/作品 𠮷/试映")
        with patch.object(cli, "OURS", {program, project}):
            for root in (program, project):
                for path in (str(root), root.as_posix().upper()):
                    content = path + "/clip.mp4"
                    for depth in range(4):
                        with self.subTest(path=path, depth=depth), self.assertRaises(cli.IsolationViolation):
                            cli._check_prompt("protocol\n" + content)
                        content = json.dumps({"content": content})
            cli._check_prompt(r"普通字幕：放映、试映。D:\Users\User\其他作品\u123 \uZZZZ")

    def test_a_missing_program_or_login_stops(self):
        self.which.return_value = None
        with self.assertRaisesRegex(RuntimeError, "没有找到 Codex"):
            settings()
        self.which.return_value = "codex.exe"
        self.auth.write_text('{"auth_mode":"apikey","OPENAI_API_KEY":"private"}')
        with self.assertRaisesRegex(RuntimeError, "ChatGPT"), cli._temporary_root() as root:
            cli._environment(root, self.auth)
        self.auth.unlink()
        with self.assertRaisesRegex(RuntimeError, "auth.json"):
            settings()
        for backend in ("auto", "codex"):
            with patch.dict(os.environ, VMA_CRITIC_BACKEND=backend), self.assertRaisesRegex(RuntimeError, "VMA_CRITIC_BACKEND"):
                settings()

    def test_the_temporary_home_is_never_inside_the_project(self):
        with patch("tempfile.gettempdir", return_value=str(cli.REPO)), self.assertRaisesRegex(RuntimeError, "outside the repo"):
            with cli._temporary_root():
                pass
