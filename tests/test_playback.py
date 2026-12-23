"""Exercise actual decoding, graph serialization, provider blocks and sealed replay offline."""

import base64
import importlib.util
import io
import json
import os
import sqlite3
import tempfile
import unittest
import wave
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    import av
    import cv2
    import numpy as np
    from langchain_core.language_models.fake_chat_models import (
        FakeMessagesListChatModel,
    )
    from langchain_core.messages import AIMessage, ToolMessage
    from pydantic import Field

    from critic.dialogue import history, message_critic, read_review
    from critic.evidence import MediaStore, history_blocks
    from critic.playback import RATE, Playback
    from critic.providers import capabilities
    from critic.screening import Film, media_tools
    from experiments.critic_007.audit import audit
    from experiments.critic_007.calibration import render
    from experiments.critic_007.run import screen

    class Recorder(FakeMessagesListChatModel):
        seen: list = Field(default_factory=list)

        def _generate(self, messages, **kwargs):
            self.seen.append(messages)
            return super()._generate(messages, **kwargs)

        def blocks(self, kind, step=-1):
            return [block for block in self.seen[step][-1].content if block["type"] == kind]

        def context(self, step=-1):
            return json.loads(self.blocks("text", step)[-1]["text"])["context"]


def answer(**value):
    return AIMessage(content=json.dumps(value))


def clip(mode, start=0, end=3, **options):
    return answer(
        action="inspect_clip",
        args={"film": "A", "start": start, "end": end, "mode": mode, **options},
    )


def model(*actions, audio=True, video=False):
    return Recorder(profile={"audio_inputs": audio, "video_inputs": video}, responses=list(actions))


def wav_samples(blocks):
    (block,) = [p for p in blocks if p["type"] == "audio"]
    assert block["mime_type"] == "audio/wav"
    with wave.open(io.BytesIO(base64.b64decode(block["base64"]))) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, RATE)
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")


def frames(blocks):
    return [p["image_url"] for p in blocks if p["type"] == "image_url"]


def description(blocks):
    return " ".join(b["text"] for b in blocks if b["type"] == "text")


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class PlaybackTest(unittest.TestCase):
    def setUp(self):
        Path(".local/tmp").mkdir(parents=True, exist_ok=True)
        self.batch = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".local/tmp"))).resolve()
        self.trial = self.batch / "trial"
        self.discussion = self.batch / "discussion"
        self.enterContext(
            patch.dict(
                os.environ,
                VMA_CRITIC_AUDIO="auto",
                VMA_CRITIC_VIDEO="auto",
                VMA_CRITIC_SECONDS="30",
                VMA_CRITIC_IMAGES="60",
                VMA_CRITIC_TEXT="65536",
            )
        )

    def tool(self, *, audio=True, video=False, limit=60, **options):
        self.video, self.drawn = render(self.batch / "film", **options)
        film = Film(self.video, lambda q: {})
        return media_tools(
            {"A": film, "R1": film}, playback=Playback(audio, video), image_limit=limit
        )[1]

    def first_review(self, critic):
        self.video, self.drawn = render(self.batch / "film")
        screen(self.batch, self.video, self.drawn, model=critic)
        return json.loads((self.trial / "evidence.json").read_bytes())

    def audit(self):
        audit(self.trial, self.video, self.drawn)

    def test_ordered_motion_preserves_change_of_direction_and_sample_mode(self):
        inspect = self.tool()
        self.assertEqual(len(frames(inspect("A", 0, 3))), 6)
        self.assertEqual(len(frames(inspect("A", 0, 3, pages=1))), 1)
        result = frames(inspect("A", 1.25, 2.25, mode="motion"))
        self.assertEqual([p["sample_seconds"][0] for p in result], [i / 24 for i in range(30, 54)])

        def frame(i):
            raw = base64.b64decode(result[i]["url"].split(",")[1])
            return cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)

        # Blue dominates at the dot's centre just before the turn, red after.
        self.assertGreater(int(frame(5)[108, 346, 0]), 180)
        self.assertGreater(int(frame(6)[108, 346, 2]), 180)
        self.assertLess(np.where(frame(-1)[:, :, 2] > 180)[1].mean(), 220)
        sampled = frames(inspect("A", 0, 3, mode="motion", fps=4))
        self.assertEqual([p["sample_seconds"][0] for p in sampled], [i / 4 for i in range(12)])
        self.assertEqual(len(frames(inspect("A", 1.5, 2, mode="motion", fps=120))), 12)
        self.assertIn("60 帧", description(inspect("A", 0, 3, mode="av")))

    def test_sound_is_aligned_to_the_video_time_base(self):
        inspect = self.tool(lossless=True, delay=0.25)
        blocks = inspect("A", 0, 3, mode="av", fps=4)
        samples = wav_samples(blocks)
        self.assertEqual(samples.size, 3 * RATE)
        self.assertEqual(blocks[-1]["extras"]["missing_samples"], 12000)
        self.assertEqual(len(frames(blocks)), 12)
        for start, hz in ((0.75, 440), (2, 880)):
            part = samples[int(RATE * start) : int(RATE * (start + 0.25))]
            self.assertEqual(np.argmax(np.abs(np.fft.rfft(part))) * 4, hz)
        self.assertIn("没有音轨采样", description(inspect("A", 0, 0.25, mode="audio")))
        for left, right in ((0.25, 0.75), (1, 2), (2.25, 3)):
            quiet = wav_samples(inspect("A", left, right, mode="audio"))
            self.assertEqual(quiet.size, int((right - left) * RATE))
            self.assertFalse(quiet.any())
        short = wav_samples(inspect("A", 2, 2.05, mode="audio"))
        self.assertEqual(len(short), 1200)
        self.assertTrue(short.any())

    def test_no_track_returns_no_fabricated_sound(self):
        inspect = self.tool(sound=False)
        blocks = inspect("A", 0, 1, mode="av")
        self.assertEqual(len(frames(blocks)), 24)
        self.assertIn("没有音轨", description(blocks))
        self.assertNotIn("audio", [b["type"] for b in blocks])

    def test_fractional_cuts_do_not_add_missing_audio_or_a_long_last_frame(self):
        inspect = self.tool(video=True)
        for start, end, fps in ((0, 3, 0.02), (0.1, 1.65, 4), (1.11513, 1.54743, 7.3)):
            blocks = inspect("A", start, end, mode="av", fps=fps)
            self.assertEqual(blocks[-1]["extras"]["missing_samples"], 0)
            (mp4,) = [p for p in blocks if p["type"] == "video"]
            times = mp4["extras"]["sample_seconds"]
            with av.open(io.BytesIO(base64.b64decode(mp4["base64"]))) as container:
                self.assertAlmostEqual(container.duration / av.time_base + times[0], end, places=4)
                decoded = [float(f.pts * f.time_base) + times[0] for f in container.decode(video=0)]
            for got, expected in zip(decoded, times, strict=True):
                self.assertAlmostEqual(got, expected, places=4)

    def test_unavailable_sources_modes_and_limits(self):
        inspect = self.tool(limit=6)
        with patch("critic.playback._open", side_effect=AssertionError("unexpected read")):
            for film, mode, start, end, options in [
                ("R1", "av", 0, 1, {}),
                ("R1", "audio", 0, 1, {}),
                ("../A", "motion", 0, 1, {}),
                ("A", "av", -1, 1, {}),
                ("A", "av", 0, 3.1, {}),
                ("A", "av", 1, 1, {}),
                ("A", "av", 0, 1, {"fps": float("nan")}),
                ("A", "motion", 0, 1, {"fps": 121}),
                ("A", "av", 0, 1, {"pages": 1}),
                ("A", "audio", 0, 1, {"fps": 2}),
            ]:
                blocks = inspect(film, start, end, mode=mode, **options)
                self.assertEqual([p["type"] for p in blocks], ["text"])
        self.assertIn("6 帧", description(inspect("A", 0, 1, mode="av")))
        self.assertEqual(len(frames(inspect("R1", 0, 1, mode="motion", fps=4))), 4)

    def test_capability_detection_and_host_overrides(self):
        server = SimpleNamespace(
            transport="codex_app_server", input_modalities=lambda: ("text", "image", "audio")
        )
        chat = SimpleNamespace(transport="chat-completions")
        other = SimpleNamespace(
            transport="langchain", model=SimpleNamespace(profile={"video_inputs": True})
        )
        self.assertEqual(capabilities(server), Playback(True, False))
        self.assertEqual(capabilities(chat), Playback())
        self.assertEqual(capabilities(other), Playback(False, True))
        with patch.dict(os.environ, VMA_CRITIC_AUDIO="0"):
            self.assertEqual(capabilities(server), Playback())
        with patch.dict(os.environ, VMA_CRITIC_AUDIO="1"):
            self.assertEqual(capabilities(chat), Playback(True, False))
            server.input_modalities = lambda: ("text", "image")
            with self.assertRaises(ValueError):
                capabilities(server)
        for setting in ("1", "maybe"):
            with patch.dict(os.environ, VMA_CRITIC_VIDEO=setting), self.assertRaises(ValueError):
                capabilities(chat)

    def test_unsupported_audio_cannot_be_requested_or_silently_added(self):
        critic = model(clip("audio"), audio=False)
        with self.assertRaisesRegex(ValueError, "Unavailable tool option"):
            self.first_review(critic)
        self.assertNotIn('"audio"', critic.seen[0][0].content)
        self.assertFalse((self.trial / "evidence").exists())
        self.assertFalse(self.discussion.exists())

    def test_native_video_and_audio_are_typed_replayable_and_bound(self):
        critic = model(clip("av", 0.25, 1.1), answer(final="ok"), video=True)
        (row,) = self.first_review(critic)
        self.audit()
        self.assertEqual([m["type"] for m in row["media"]], ["video", "audio"])
        self.assertFalse(row["images"])
        self.assertEqual(critic.context()["media_seconds"], 0.85)
        self.assertFalse(critic.blocks("video", 0))
        self.assertFalse(critic.blocks("audio", 0))
        self.assertEqual(len(wav_samples(critic.blocks("audio"))), 20400)
        (mp4,) = critic.blocks("video")
        self.assertEqual(mp4["mime_type"], "video/mp4")
        data = base64.b64decode(mp4["base64"])
        self.assertNotIn(b"HOST_ONLY_CALIBRATION", data)
        with av.open(io.BytesIO(data)) as container:
            self.assertEqual([s.type for s in container.streams], ["video"])
            times = [float(frame.pts * frame.time_base) for frame in container.decode(video=0)]
            self.assertEqual(times, [i / 24 for i in range(21)])
        self.assertEqual(
            row["media"][0]["timing"]["sample_seconds"], [i / 24 for i in range(6, 27)]
        )
        text = "".join(p["text"] for p in critic.blocks("text"))
        for private in (str(self.batch), self.video.name, "vma:", row["media"][0]["sha256"]):
            self.assertNotIn(private, text)
        self.assertNotIn(mp4["base64"], (self.trial / "messages.json").read_text(encoding="utf8"))
        # Changing transports must not discard visible evidence.
        incompatible = model(answer(**{"pass": True}))
        with self.assertRaisesRegex(ValueError, "active video"):
            message_critic(self.discussion, "q", model=incompatible)
        self.assertEqual(incompatible.seen, [])
        self.assertEqual(history(self.discussion), [])
        other = model(answer(**{"pass": True}), video=True)
        message_critic(self.discussion, "q", model=other)
        self.assertEqual(other.blocks("video"), critic.blocks("video"))
        self.assertEqual(other.blocks("audio"), critic.blocks("audio"))
        packets = list(self.trial.glob("calls/*/packet/media.json"))
        packet = next(p for p in packets if json.loads(p.read_bytes()))
        packet.write_bytes(b"[]")
        with self.assertRaises(AssertionError):
            self.audit()
        next((self.trial / "evidence").glob("*.mp4")).write_bytes(b"swapped")
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            read_review(self.discussion)

    def test_audio_is_deduplicated_folded_and_restored_in_another_exchange(self):
        critic = model(clip("audio"), clip("audio"), answer(final="original"))
        first, second = self.first_review(critic)
        self.audit()
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(first["media"], second["media"])
        self.assertEqual(len(critic.blocks("audio")), 1)
        self.assertEqual(len(list((self.trial / "evidence").glob("*.wav"))), 1)
        unsupported = model(answer(**{"pass": True}), audio=False)
        with self.assertRaisesRegex(ValueError, "active audio"):
            message_critic(self.discussion, "q", model=unsupported)
        self.assertEqual(unsupported.seen, [])

        def edit(operation, row, **options):
            return answer(
                action="manage_context",
                args={"operation": operation, "evidence": row["id"], **options},
            )

        fold = model(
            edit("collapse", first, summary="one"),
            edit("collapse", second, summary="two"),
            answer(**{"pass": True}),
        )
        message_critic(self.discussion, "q", model=fold)
        self.assertEqual([len(fold.blocks("audio", i)) for i in range(3)], [1, 1, 0])
        message_critic(self.discussion, "q2", model=unsupported)
        self.assertEqual(unsupported.blocks("audio"), [])
        restore = model(edit("restore", first), clip("audio", 1.5, 1.9), answer(**{"pass": True}))
        message_critic(self.discussion, "q3", model=restore)
        self.assertEqual(restore.blocks("audio", 1), critic.blocks("audio"))
        self.assertEqual(len(restore.blocks("audio")), 2)
        self.assertEqual(read_review(self.discussion), "original")
        with closing(sqlite3.connect(self.discussion / "dialogue.sqlite")) as db:
            saved = db.execute("SELECT messages FROM turns ORDER BY id DESC LIMIT 1").fetchone()[0]
            self.assertIn("vma:audio:", saved)
            self.assertNotIn(restore.blocks("audio")[-1]["base64"], saved)
        (extra,) = list((self.discussion / "evidence").glob("*.wav"))
        extra.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            message_critic(self.discussion, "q4", model=critic)
        self.assertEqual(len(history(self.discussion)), 3)
        self.assertEqual(read_review(self.discussion), "original")

    def test_active_seconds_fold_old_observations_without_dropping_files(self):
        with patch.dict(os.environ, VMA_CRITIC_SECONDS="10"):
            critic = model(
                *(clip("audio", 0, end) for end in (2.5, 2.7, 2.9, 3)), answer(final="ok")
            )
            rows = self.first_review(critic)
        self.assertEqual(critic.context()["media_seconds"], 8.6)
        self.assertEqual(critic.context()["folded"], {rows[0]["id"]: "capacity"})
        self.assertEqual(len(critic.blocks("audio")), 3)
        self.assertEqual(len(list((self.trial / "evidence").glob("*.wav"))), 4)
        self.audit()
        first = rows[0]["media"][0]["sha256"]
        (self.trial / "evidence" / (first + ".wav")).unlink()
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            read_review(self.discussion)

    def test_forbid_stringified_tool_result(self):
        msg = ToolMessage(
            content='[{"type":"file","url":"vma:audio:placeholder"}]',
            name="inspect_clip",
            tool_call_id="a",
        )
        with self.assertRaisesRegex(ValueError, "structured clip"):
            history_blocks([msg], MediaStore(self.batch))

    def test_first_review_audio_opt_out_also_bounds_the_discussion(self):
        with patch.dict(os.environ, VMA_CRITIC_AUDIO="0"):
            self.first_review(model(answer(final="ok")))
        self.audit()
        critic = model(clip("audio"))
        with self.assertRaisesRegex(ValueError, "Unavailable tool option"):
            message_critic(self.discussion, "q", model=critic)
        self.assertNotIn('"audio"', critic.seen[0][0].content)
        self.assertEqual(history(self.discussion), [])
