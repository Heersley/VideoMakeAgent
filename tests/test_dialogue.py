"""Exercise the actual review and post-review graphs with offline models."""

import importlib.util
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path, PurePosixPath, PureWindowsPath

HAS_CHAIN = importlib.util.find_spec("langchain") is not None
if HAS_CHAIN:
    from langchain_core.language_models.fake_chat_models import (
        FakeMessagesListChatModel,
    )
    from langchain_core.messages import AIMessage
    from PIL import ImageFont
    from pydantic import Field

    from critic.dialogue import (
        DIALOGUE,
        discuss,
        history,
        read_review,
        seal,
    )
    from critic.harness import ROLE
    from experiments.critic_005.run import render
    from experiments.critic_007.run import TASK, screen
    from tools.text_review import sha256

    class Observer(FakeMessagesListChatModel):
        seen: list = Field(default_factory=list)

        def bind_tools(self, tools, **kwargs):
            raise AssertionError("Native provider tools must stay unbound")

        def _generate(self, messages, **kwargs):
            self.seen.append(messages)
            return super()._generate(messages, **kwargs)


def rows(messages):
    return [json.loads(b["text"]) for b in messages[-1].content[:-1] if b["type"] == "text"]


def review_row(folder):
    with closing(sqlite3.connect(folder / "dialogue.sqlite")) as db:
        return db.execute("SELECT * FROM review").fetchone()


def store_review(folder, *row):
    with closing(sqlite3.connect(folder / "dialogue.sqlite")) as db, db:
        db.execute("UPDATE review SET trial=?,video=?,drawn=?,hashes=?", row)


def as_older_seal(folder, old_root):
    """Rewrite a seal the way earlier versions stored it on another machine or checkout."""
    trial, video, drawn, saved = review_row(folder)

    def old(text):
        return str(old_root.joinpath(*PurePosixPath(text).parts))

    keys = {"video": old(video), "drawn": old(drawn), "references_sha256": "references_sha256"}
    hashes = {keys.get(r) or old(f"{trial}/{r}"): d for r, d in json.loads(saved).items()}
    store_review(folder, old(trial), old(video), old(drawn), json.dumps(hashes))
    return review_row(folder)


@unittest.skipUnless(HAS_CHAIN, "requires LangChain")
class DialogueTest(unittest.TestCase):
    def setUp(self):
        local = Path(".local/tmp")
        local.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=local)
        self.addCleanup(tmp.cleanup)
        self.batch = Path(tmp.name)
        self.session = self.batch / "discussion"
        self.trial = self.batch / "trial"
        self.video = self.batch / "media/clip.mp4"
        self.drawn = self.video.with_name("drawn.json")
        render(self.video.parent, False, ImageFont.load_default(size=32))

    def first_review(self):
        model = Observer(responses=[AIMessage(content='{"final":"independent finding"}')])
        screen(self.batch, self.video, self.drawn, model=model)
        self.assertEqual([m.type for m in model.seen[0]], ["system", "human"])
        self.assertTrue(model.seen[0][0].content.startswith(ROLE))
        packet = rows(model.seen[0])
        self.assertEqual(packet[-1]["content"], [TASK, "作品编号 A，时长 3.0 秒。"])
        self.assertEqual(len(model.seen), 1)
        self.assertFalse((self.trial / "overview.json").exists())
        self.assertEqual(history(self.session), [])

    def test_gate_and_tamper(self):
        with self.assertRaises(ValueError):
            read_review(self.session)
        with self.assertRaises(ValueError):
            discuss(self.session, "before")
        self.assertFalse(self.session.exists())
        self.first_review()
        with self.assertRaises(FileExistsError):
            seal(self.session, self.trial, self.video, self.drawn)
        for path in [
            self.video,
            self.drawn,
            self.trial / "raw.md",
            self.trial / "messages.json",
            self.trial / "result.json",
            self.trial / "evidence.json",
        ]:
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            with self.assertRaisesRegex(ValueError, "changed"):
                read_review(self.session)
            with self.assertRaisesRegex(ValueError, "changed"):
                discuss(self.session, "after", model=Observer(responses=[]))
            path.write_bytes(original)
        self.assertEqual(history(self.session), [])

    def test_question_answer_and_new_budget(self):
        self.first_review()
        before = {p: sha256(p) for p in self.trial.rglob("*") if p.is_file()}
        model = Observer(
            responses=[
                AIMessage(content='{"action":"inspect_frame","args":{"film":"A","second":1}}'),
                AIMessage(content='{"question":"which audience?"}'),
            ]
        )
        result = discuss(self.session, "explain", model=model, limit=1)
        self.assertEqual(result["kind"], "question")
        self.assertTrue(model.seen[0][0].content.startswith(DIALOGUE))
        messages = rows(model.seen[0])
        self.assertEqual(messages[-2]["content"], ["independent finding"])
        other = Observer(
            responses=[
                AIMessage(content='{"action":"find_screen_text","args":{"film":"A","query":"%"}}'),
                AIMessage(content='{"final":"answer"}'),
            ]
        )
        result = discuss(self.session, "beginners", model=other, limit=1)
        self.assertEqual(result, {"id": 2, "kind": "reply", "critic": "answer"})
        self.assertEqual(sum(b["type"] == "image_url" for b in other.seen[0][-1].content), 1)
        request = rows(other.seen[0])
        self.assertEqual(request[-2]["content"], ["which audience?"])
        self.assertEqual(request[-1]["content"], ["beginners"])
        output = rows(other.seen[-1])[-1]
        self.assertEqual(json.loads(output["content"][0])["total"], 1)
        self.assertEqual([m["director"] for m in history(self.session)], ["explain", "beginners"])
        self.assertEqual(before, {p: sha256(p) for p in self.trial.rglob("*") if p.is_file()})

    def test_failed_turn_rolls_back(self):
        self.first_review()
        with self.assertRaises(ValueError):
            discuss(self.session, " ", model=Observer(responses=[]))
        with self.assertRaises(ValueError):
            discuss(self.session, "failed", model=Observer(responses=[AIMessage(content="")]))
        self.assertEqual(history(self.session), [])
        model = Observer(responses=[AIMessage(content='{"final":"ok"}')])
        self.assertEqual(discuss(self.session, "retry", model=model)["id"], 1)
        self.assertNotIn("failed", str(model.seen[0]))

    def test_seal_stores_project_paths_and_material_roles(self):
        self.first_review()
        trial, video, drawn, saved = review_row(self.session)
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(trial, self.trial.resolve().relative_to(root).as_posix())
        self.assertEqual(video, self.video.resolve().relative_to(root).as_posix())
        self.assertEqual(drawn, self.drawn.resolve().relative_to(root).as_posix())
        self.assertEqual(
            set(json.loads(saved)),
            {"messages.json", "raw.md", "result.json", "evidence.json", "video", "drawn"},
        )

    def test_older_seals_from_windows_linux_and_moved_checkouts(self):
        self.first_review()
        for i, old_root in enumerate(
            [PureWindowsPath("C:/Users/me/vma"), PurePosixPath("/srv/old checkout/vma")]
        ):
            with self.subTest(old_root=str(old_root)):
                folder = self.batch / f"older-{i}"
                shutil.copytree(self.session, folder)
                row = as_older_seal(folder, old_root)
                database = (folder / "dialogue.sqlite").read_bytes()
                self.assertEqual(read_review(folder), "independent finding")
                self.assertEqual((folder / "dialogue.sqlite").read_bytes(), database)
                model = Observer(responses=[AIMessage(content='{"final":"still here"}')])
                self.assertEqual(discuss(folder, "next", model=model)["critic"], "still here")
                self.assertEqual(review_row(folder), row)
                original = self.drawn.read_bytes()
                self.drawn.write_bytes(original + b" ")
                with self.assertRaisesRegex(ValueError, "changed"):
                    read_review(folder)
                self.drawn.write_bytes(original)

    def test_material_roles_cannot_be_exchanged(self):
        self.first_review()
        new_row = review_row(self.session)
        older = self.batch / "older"
        shutil.copytree(self.session, older)
        old_row = as_older_seal(older, PureWindowsPath("D:/Old/vma"))
        for folder, (trial, video, drawn, saved) in [(self.session, new_row), (older, old_row)]:
            hashes = json.loads(saved)
            keys = list(hashes)
            swapped = dict(hashes, **{keys[1]: hashes[keys[2]], keys[2]: hashes[keys[1]]})
            unknown = dict(hashes, extra=hashes[keys[0]])
            missing = {k: v for k, v in hashes.items() if k != keys[3]}
            cases = [
                (trial, drawn, video, saved),
                (trial, video, drawn, json.dumps(swapped)),
                (trial, video, drawn, json.dumps(unknown)),
                (trial, video, drawn, json.dumps(missing)),
                (trial, video, trial + "/raw.md", saved),
            ]
            for case in cases:
                with self.subTest(folder=folder.name, case=case[1:]):
                    store_review(folder, *case)
                    with self.assertRaises(ValueError):
                        read_review(folder)
            store_review(folder, trial, video, drawn, saved)
            self.assertEqual(read_review(folder), "independent finding")

    def test_missing_material_and_paths_outside_the_project(self):
        self.first_review()
        trial, video, drawn, saved = review_row(self.session)
        foreign = "/nowhere/clip.mp4" if isinstance(Path(), PureWindowsPath) else r"Q:\nowhere\clip.mp4"
        store_review(self.session, trial, "../outside.mp4", drawn, saved)
        with self.assertRaises(ValueError):
            read_review(self.session)
        self.trial.rename(self.batch / "elsewhere")
        for recorded, error in [(trial, FileNotFoundError), (foreign, ValueError)]:
            with self.subTest(recorded=recorded):
                store_review(self.session, recorded, video, drawn, saved)
                with self.assertRaises(error):
                    read_review(self.session)
        (self.batch / "elsewhere").rename(self.trial)
        store_review(self.session, trial, video, drawn, saved)
        self.assertEqual(read_review(self.session), "independent finding")

    def test_batch_can_be_renamed(self):
        self.first_review()
        database = (self.session / "dialogue.sqlite").read_bytes()
        renamed = self.batch / "12.23" / "title_V1"
        renamed.mkdir(parents=True)
        self.trial.rename(renamed / "trial")
        self.session.rename(renamed / "discussion")
        self.assertEqual(read_review(renamed / "discussion"), "independent finding")
        self.assertEqual((renamed / "discussion/dialogue.sqlite").read_bytes(), database)
        model = Observer(responses=[AIMessage(content='{"final":"still here"}')])
        self.assertEqual(discuss(renamed / "discussion", "next", model=model)["critic"], "still here")
        raw = renamed / "trial/raw.md"
        raw.write_bytes(raw.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "changed"):
            read_review(renamed / "discussion")

    def test_verdict_outlives_its_film_but_a_discussion_does_not(self):
        self.first_review()
        self.video.rename(self.video.with_name("clip_1080p.mp4"))
        self.assertEqual(read_review(self.session), "independent finding")
        with self.assertRaises(FileNotFoundError):
            discuss(self.session, "after", model=Observer(responses=[]))
        self.assertEqual(history(self.session), [])
        for name in ("raw.md", "messages.json", "result.json", "evidence.json"):
            original = (self.trial / name).read_bytes()
            (self.trial / name).write_bytes(original + b" ")
            with self.subTest(name), self.assertRaisesRegex(ValueError, "changed"):
                read_review(self.session)
            (self.trial / name).write_bytes(original)

    def test_reject_inconsistent_verdict(self):
        self.first_review()
        (self.trial / "raw.md").write_text("different")
        with self.assertRaises(ValueError):
            seal(self.batch / "other", self.trial, self.video, self.drawn)
        self.assertFalse((self.batch / "other").exists())
