"""Exercise evidence storage, active inputs, and rollback through the real LangChain graphs."""

import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from langchain_core.language_models.fake_chat_models import (
        FakeMessagesListChatModel,
    )
    from langchain_core.messages import AIMessage
    from PIL import ImageFont
    from pydantic import Field

    from critic.context import CapacityError, Limits
    from critic.dialogue import history, message_critic, read_review
    from critic.evidence import MediaStore, history_blocks
    from experiments.critic_005.run import render
    from experiments.critic_007.audit import audit
    from experiments.critic_007.run import screen
    from tools.text_review import sha256

    class Recorder(FakeMessagesListChatModel):
        responses: list
        seen: list = Field(default_factory=list)

        def _generate(self, messages, **kwargs):
            blocks = messages[-1].content
            *rows, state = [json.loads(b["text"]) for b in blocks if b["type"] == "text"]
            images = [b["image_url"]["url"] for b in blocks if b["type"] == "image_url"]
            self.seen.append((rows, state, images))
            planned = self.responses[self.i]
            if callable(planned):
                self.responses[self.i] = planned(rows, state)
            return super()._generate(messages, **kwargs)


def answer(**data):
    return AIMessage(content=json.dumps(data))


def frame(second=1):
    return answer(action="inspect_frame", args={"film": "A", "second": second})


def clip(start=0, end=3, pages=0):
    return answer(
        action="inspect_clip", args={"film": "A", "start": start, "end": end, "pages": pages}
    )


def edit(operation, index, **kwargs):
    def apply(rows, state):
        key = [r["evidence"] for r in rows if "evidence" in r][index]
        return answer(
            action="manage_context", args={"operation": operation, "evidence": key, **kwargs}
        )

    return apply


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class ContextTest(unittest.TestCase):
    def setUp(self):
        Path(".local/tmp").mkdir(parents=True, exist_ok=True)
        self.batch = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".local/tmp"))).resolve()
        self.trial = self.batch / "trial"
        self.folder = self.batch / "discussion"
        self.video = self.batch / "media/clip.mp4"
        self.drawn = self.video.with_name("drawn.json")
        render(self.video.parent, False, ImageFont.load_default(size=32))

    def review(self, *plan):
        model = Recorder(responses=[*plan, answer(final="sealed")])
        screen(self.batch, self.video, self.drawn, model=model)
        self.assertEqual(len(model.seen), len(plan) + 1)
        self.assertEqual(read_review(self.folder), "sealed")
        audit(self.trial, self.video, self.drawn)
        return model.seen

    def test_lossless_fold_pins_and_restore_without_duplicate_pixels(self):
        seen = self.review(
            frame(1),
            frame(1.01),
            edit("pin", 0),
            edit("collapse", 1, summary="repeated"),
            edit("unpin", 0),
            edit("restore", 1),
        )
        index = json.loads((self.trial / "evidence.json").read_bytes())
        a, b = index
        self.assertNotEqual(a["id"], b["id"])
        self.assertNotEqual(a["args"], b["args"])
        self.assertEqual(a["sample_seconds"], b["sample_seconds"])
        self.assertEqual(a["images"], b["images"])
        self.assertEqual([sha256(p) for p in self.trial.rglob("*.jpg")], a["images"])
        self.assertEqual([len(images) for _, _, images in seen], [0, 1, 1, 1, 1, 1, 1])
        self.assertEqual([s["context"]["images"] for _, s, _ in seen], [0, 1, 2, 2, 1, 1, 2])
        self.assertEqual(str(seen[2][0]).count("[附图 1]"), 2)
        self.assertEqual(seen[2][-1], seen[-1][-1])
        self.assertEqual(seen[4][1]["context"]["pinned"], [a["id"]])
        self.assertEqual(seen[4][1]["context"]["folded"], {b["id"]: "critic"})
        self.assertIn("repeated", str(seen[4][0]))
        self.assertEqual(seen[-1][1]["context"]["pinned"], [])
        self.assertEqual(seen[-1][1]["context"]["folded"], {})
        self.assertEqual(seen[-1][1]["context"]["management_remaining"], 7)
        self.assertIn("上限 7。", seen[-1][1]["budget"])
        for path in self.trial.rglob("*"):
            if path.is_file() and path.suffix != ".jpg":
                self.assertNotIn(b"data:image", path.read_bytes())
        self.assertNotIn("vma:jpeg:", str(seen))
        self.assertNotIn(a["images"][0], str(seen))

    def test_capacity_folds_oldest_unpinned_and_restore_displaces_recent(self):
        with patch.dict(os.environ, VMA_CRITIC_IMAGES="6"):
            seen = self.review(clip(0, 1), clip(1, 3), edit("restore", 0))
        self.assertEqual([s["context"]["images"] for _, s, _ in seen], [0, 6, 6, 6])
        self.assertTrue(all(len(imgs) == len(set(imgs)) for _, _, imgs in seen))
        self.assertEqual(seen[1][-1], seen[-1][-1])
        a, b = json.loads((self.trial / "evidence.json").read_bytes())
        self.assertEqual(len(a["sample_seconds"]), 6)
        self.assertEqual(seen[2][1]["context"]["folded"], {a["id"]: "capacity"})
        self.assertEqual(seen[3][1]["context"]["folded"], {b["id"]: "capacity"})
        self.assertEqual(seen[3][1]["context"]["image_limit"], 6)
        model = Recorder(responses=[edit("restore", 1), answer(**{"pass": True})])
        message_critic(self.folder, "again", model=model, limit=1)
        self.assertEqual(model.seen[-1][-1], seen[2][-1])
        self.assertEqual(model.seen[-1][1]["available_actions"], ["message_director"])
        self.assertEqual(model.seen[-1][1]["context"]["image_limit"], 6)

    def test_restore_across_providers_and_discussion_is_scoped(self):
        seen = self.review(clip(pages=2), edit("collapse", 0, summary="overview"))
        (source,) = json.loads((self.trial / "evidence.json").read_bytes())
        self.assertEqual([len(t) for t in source["sample_seconds"]], [12, 12])
        before = {p: sha256(p) for p in self.trial.rglob("*") if p.is_file()}
        a = Recorder(responses=[edit("restore", 0), answer(**{"pass": True})])
        message_critic(self.folder, "look", model=a)
        self.assertEqual(a.seen[0][-1], [])
        self.assertEqual(a.seen[1][-1], seen[1][-1])
        b = Recorder(responses=[clip(pages=2), answer(final="appeared again")])
        message_critic(self.folder, "next", model=b)
        self.assertEqual(b.seen[0][-1], seen[1][-1])
        self.assertEqual(b.seen[1][-1], seen[1][-1])
        self.assertEqual(b.seen[1][1]["context"]["images"], 4)
        self.assertEqual(len(list(self.folder.rglob("*.jpg"))), 0)
        with closing(sqlite3.connect(self.folder / "dialogue.sqlite")) as db:
            saved = db.execute("SELECT messages FROM turns ORDER BY id").fetchall()
        self.assertNotIn("data:image", str(saved))
        self.assertIn("vma:jpeg:", str(saved))
        self.assertEqual({p: sha256(p) for p in self.trial.rglob("*") if p.is_file()}, before)

    def test_reject_foreign_expired_or_invalid_edits_and_rollback(self):
        self.review(frame())
        key = json.loads((self.trial / "evidence.json").read_bytes())[0]["id"]
        for args in [
            {"operation": "pin", "evidence": "E000000000000"},
            {"operation": "pin", "evidence": "../trial"},
            {"operation": "pin", "evidence": key, "path": "foreign"},
            {"operation": "restore", "evidence": key},
            {"operation": "unpin", "evidence": key},
            {"operation": "collapse", "evidence": key, "summary": "  "},
            {"operation": "collapse", "evidence": key, "summary": "x" * 601},
            {"operation": "other", "evidence": key},
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                message_critic(
                    self.folder,
                    "invalid",
                    model=Recorder(responses=[answer(action="manage_context", args=args)]),
                )
        for limit, cmds in (
            (10, [edit("pin", 0), edit("collapse", 0, summary="not allowed")]),
            (1, [edit("pin", 0), edit("unpin", 0)]),
        ):
            with self.assertRaises(ValueError):
                message_critic(self.folder, "failed", model=Recorder(responses=cmds), limit=limit)
        self.assertEqual(history(self.folder), [])
        ok = Recorder(responses=[answer(**{"pass": True})])
        message_critic(self.folder, "now", model=ok)
        self.assertEqual(ok.seen[0][1]["context"]["pinned"], [])
        self.assertNotIn("failed", str(ok.seen))
        for outside in ("..", "0" * 63, "0" * 63 + "/", "A" * 64):
            with self.assertRaises(ValueError):
                MediaStore(self.trial).verify(outside)

    def test_pins_cannot_be_discarded_silently(self):
        with patch.dict(os.environ, VMA_CRITIC_IMAGES="6"):
            seen = self.review(clip(), edit("pin", 0))
        model = Recorder(responses=[frame()])
        with self.assertRaises(CapacityError):
            message_critic(self.folder, "over capacity", model=model)
        self.assertEqual(len(model.seen), 1)
        self.assertEqual(history(self.folder), [])
        (note,) = (self.folder / "calls").glob("interrupted-*.json")
        self.assertEqual(json.loads(note.read_bytes())["reason"], "evidence_capacity")
        after = Recorder(responses=[edit("unpin", 0), frame(), answer(final="ok")])
        message_critic(self.folder, "retry", model=after)
        self.assertEqual(after.seen[0][-1], seen[-1][-1])
        self.assertEqual(len(after.seen[-1][-1]), 1)
        self.assertNotIn("over capacity", str(after.seen))

    def test_reject_tampered_pixels_index_and_request(self):
        self.review(frame())
        (image,) = (self.trial / "evidence").glob("*.jpg")
        for path in (image, self.trial / "evidence.json"):
            original = path.read_bytes()
            path.write_bytes(original + b"!" if path == image else b"[]")
            with self.assertRaises(ValueError):
                read_review(self.folder)
            with self.assertRaises(ValueError):
                audit(self.trial, self.video, self.drawn)
            path.write_bytes(original)
        path = next(
            p for p in self.trial.glob("calls/*/packet/images.json") if json.loads(p.read_bytes())
        )
        path.write_bytes(b"[]")
        with self.assertRaises(AssertionError):
            audit(self.trial, self.video, self.drawn)

    def test_folded_discussion_evidence_is_verified_before_inference(self):
        self.review()
        model = Recorder(
            responses=[frame(), edit("collapse", 0, summary="folded"), answer(final="ok")]
        )
        message_critic(self.folder, "start", model=model, request_id="first")
        self.assertEqual(model.seen[-1][-1], [])
        (original,) = (self.folder / "evidence").glob("*.jpg")
        blob = original.read_bytes()
        original.write_bytes(blob + b"x")
        empty = Recorder(responses=[])
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            message_critic(self.folder, "resume", model=empty)
        original.write_bytes(blob)
        with closing(sqlite3.connect(self.folder / "dialogue.sqlite")) as db, db:
            db.execute("UPDATE turn_evidence SET observations='[]'")
        with self.assertRaisesRegex(ValueError, "Discussion record changed"):
            message_critic(self.folder, "resume", model=empty)
        with closing(sqlite3.connect(self.folder / "dialogue.sqlite")) as db, db:
            db.execute("UPDATE turns SET critic='changed'")
        with self.assertRaisesRegex(ValueError, "Discussion record changed"):
            message_critic(self.folder, "start", model=empty, request_id="first")
        self.assertFalse(empty.seen)
        self.assertEqual(read_review(self.folder), "sealed")

    def test_restore_text_and_reject_new_observation_when_quota_is_spent(self):
        lookup = answer(action="find_screen_text", args={"film": "A", "query": "%"})
        seen = self.review(lookup, edit("collapse", 0, summary="glyph"))
        self.assertIn("100%", str(seen[1]))
        self.assertNotIn("100%", str(seen[2]))
        model = Recorder(responses=[edit("restore", 0), frame()])
        with self.assertRaisesRegex(ValueError, "Unavailable action"):
            message_critic(self.folder, "one", model=model, limit=1)
        self.assertIn("100%", str(model.seen[1]))
        self.assertEqual(history(self.folder), [])
        other = Recorder(responses=[answer(**{"pass": True})])
        message_critic(self.folder, "no tools", model=other, limit=0)
        self.assertEqual(other.seen[0][1]["available_actions"], ["message_director"])
        self.assertNotIn("100%", str(other.seen))

    def test_other_review_of_same_video_cannot_resolve_previous_id(self):
        self.review(frame())
        key = json.loads((self.trial / "evidence.json").read_bytes())[0]["id"]
        other = self.batch / "same"
        other.mkdir()
        model = Recorder(
            responses=[
                frame(),
                answer(action="manage_context", args={"operation": "pin", "evidence": key}),
            ]
        )
        with self.assertRaisesRegex(ValueError, "Unknown evidence"):
            screen(other, self.video, self.drawn, model=model)
        self.assertNotIn(key, str(model.seen))
        self.assertFalse((other / "discussion").exists())
        self.assertEqual(read_review(self.folder), "sealed")

    def test_host_answer_cache_cannot_reuse_another_independent_verdict(self):
        from langchain_core.caches import InMemoryCache
        from langchain_core.globals import get_llm_cache, set_llm_cache

        self.addCleanup(set_llm_cache, get_llm_cache())
        cache = InMemoryCache()
        set_llm_cache(cache)
        self.review()
        other = self.batch / "new"
        other.mkdir()
        model = Recorder(responses=[answer(final="fresh")], cache=cache)
        screen(other, self.video, self.drawn, model=model)
        self.assertEqual(len(model.seen), 1)
        self.assertEqual(read_review(other / "discussion"), "fresh")
        audit(other / "trial", self.video, self.drawn)

    def test_text_pressure_preserves_original_and_latest_result(self):
        from critic.context import Window

        rows = []
        for key in ("a", "b"):
            rows.extend(
                [
                    {"role": "ai", "calls": [{"name": "find_screen_text", "id": key, "args": {}}]},
                    {"role": "tool", "name": "find_screen_text", "content": [key * 600]},
                ]
            )
        view = Window(rows, [], Limits(text=1024))
        self.assertEqual(view.rows[1]["folded"], "capacity")
        self.assertEqual(view.rows[3]["content"], ["b" * 600])
        self.assertEqual(rows[1]["content"], ["a" * 600])
        self.assertEqual(view.status(1)["text_chars"], 600)

    def test_budget_and_portable_tool_blocks(self):
        for overrides in ({"images": 5}, {"images": True}, {"text": 0}, {"text": 1000001}):
            with self.assertRaises(ValueError):
                Limits(**overrides)
        block = {
            "type": "tool_use",
            "id": "a",
            "name": "inspect_frame",
            "input": {"film": "A", "second": 1},
        }
        msg = AIMessage(
            content=[block],
            response_metadata={"model_provider": "anthropic"},
            tool_calls=[{"id": "a", "name": "inspect_frame", "args": block["input"]}],
        )
        rows, images = history_blocks([msg])
        self.assertEqual(images, [])
        self.assertEqual(rows[0]["calls"], msg.tool_calls)
        self.assertEqual(rows[0]["content"], [""])
