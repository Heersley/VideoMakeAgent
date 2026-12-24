"""The Director's library on small made-up films, in a project folder of its own. The real library is never opened."""

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from creative_library import __main__ as cli
from creative_library import films, meaning, notes
from tools import locate
from tools.history import keep
from tools.text_review import sha256


def movie(path, seconds, source="testsrc2"):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"{source}=size=320x180:rate=10", "-f", "lavfi", "-i", "sine=440",
                    "-t", str(seconds), "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("git"), "requires FFmpeg and Git")
class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.project = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.project / ".local/creative"
        for module in (locate, films, cli):
            self.enterContext(patch.object(module, "PROJECT", self.project))
        self.outside = movie(self.root / "media/ball/ball.mp4", 6)
        self.own = movie(self.project / "Film/12.23/片名_V1/own.mp4", 4, "smptebars")
        cues = [{"kind": "label", "text": f"速度 {n}.5 米/秒", "start": n / 4, "end": n / 4 + 0.2} for n in range(8)]
        cues.append({"kind": "subtitle", "text": "每填一个字，整盘都重新算过", "start": 2, "end": 3.5})
        cues += [{"kind": "label", "text": "低头思故乡"[:n], "start": 3 + n / 10, "end": 3.1 + n / 10} for n in (4, 5, 3)]  # typed letter by letter
        self.own.with_name("drawn.json").write_text(json.dumps({"video_sha256": sha256(self.own), "cues": cues}), encoding="utf-8")

    def do(self, *args):
        with contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")) as out:
            cli.main(["--root", str(self.root), *map(str, args)])
            out.seek(0)
            return out.read()

    def fill(self):
        self.do("add", self.outside, "--title", "运气的形状", "--about", "从骰子讲到概率分布", "--origin", "某作者，仅本机学习")
        self.do("add", self.own, "--title", "片名", "--about", "自己的片子", "--origin", "Director")
        self.do("describe", 1, "0:01-0:02.5 高尔顿板，落珠", "3-4 骰子特写")

    def test_find_open_and_look(self):
        self.fill()
        found = self.do("search", "落珠", "重新算过")
        self.assertIn("1　运气的形状　0:01–0:02.5　高尔顿板，落珠", found)
        self.assertIn("2　片名　0:02–0:03.5　每填一个字，整盘都重新算过", found)
        nothing = self.do("search", "不存在的东西")
        self.assertIn("没有找到", nothing)
        self.assertIn("只按字面找了，因为还没有放入模型", nothing)
        opened = self.do("open", 1)
        self.assertLess(opened.index("画面："), opened.index("镜头\n"))  # the picture comes before the words
        self.assertTrue((self.root / "封面/1.jpg").is_file())
        looked = self.do("view", 1, "0:01-0:03", "--frames", 4, "--clip")
        self.assertIn("0:01.25、0:01.75、0:02.25、0:02.75", looked)
        clip = self.project / ".local/tmp/library/1_1-3.mp4"
        streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(clip)], capture_output=True, text=True).stdout
        self.assertEqual(sorted(streams.split()), ["audio", "video"])
        with self.assertRaisesRegex(SystemExit, "ends at 0:06"):
            self.do("view", 1, "0:05-0:09")

    def test_other_words_with_a_similar_meaning_are_found_too(self):
        self.fill()
        self.do("describe", 1, "4-5 白鹭飞过湖面", "5-6 湖面，倒影变淡")
        self.do("note", "经验", "倒影要切成横条，水才像水。", "--source", "Director", "--film", "片名")
        given = []

        def model(folder):  # three things a text can be about, where the real model has 512 numbers
            def vectors(texts):
                import numpy as np
                given.extend(texts)
                rows = np.array([[0.1 + sum(c in t for c in group) for group in ("江湖水影", "骰珠", "填算")] for t in texts], np.float32)
                return rows / np.linalg.norm(rows, axis=1, keepdims=True)
            return vectors

        (self.root / meaning.FOLDER).mkdir()
        with patch.object(meaning, "missing", return_value=None), patch.object(meaning, "_model", model):
            found = self.do("search", "江面").split("意思相近的")
            self.assertEqual(found[0], "")  # nobody wrote 江面
            self.assertRegex(found[1], r"^镜头.*\n  1　运气的形状　0:0[45]–0:0[56]　.*湖面.*\n  1　运气的形状　0:0[45]–0:0[56]　.*湖面")
            self.assertIn("倒影要切成横条", found[3])
            self.assertGreater(len(given), 6)
            given.clear()
            again = self.do("search", "湖面")
            self.assertEqual(set(given), {"湖面"})  # everything else has its vector already
            self.assertEqual(again.count("湖面"), 2)  # found by word, so not repeated among the similar ones
            self.do("describe", 1, "0-1 水滴")
            given.clear()
            self.do("search", "江面")
            self.assertEqual(set(given), {"江面", "水滴"})
            with films.library(self.root) as db:
                everything, theirs = (films.search(self.root, db, ["江面"], external=only)[2] for only in (False, True))
            self.assertEqual(({s["film"] for s in everything}, {s["film"] for s in theirs}), ({1, 2}, {1}))

    def test_what_is_said_about_a_film_can_be_corrected(self):
        self.fill()
        self.do("describe", 1, "0:01-0:02.5 落珠", "3-4")
        self.do("add", self.outside, "--title", "运气", "--about", "概率", "--origin", "某作者")
        with films.library(self.root) as db:  # an early film of ours that is kept among the material
            db.execute("UPDATE films SET ours=1 WHERE id=1")
        self.do("add", self.outside, "--title", "运气", "--about", "概率", "--origin", "某作者")
        with films.library(self.root) as db:
            self.assertEqual([s["what"] for s in films.shots(db, 1)], ["落珠"])
            self.assertEqual([(f["id"], f["title"], f["ours"]) for f in films.films(db)], [(1, "运气", 1), (2, "片名", 1)])
            self.assertEqual([s["what"] for s in films.shots(db, 2, drawn=True)], ["速度 0.5 米/秒", "每填一个字，整盘都重新算过", "低头思故乡"])
            for wrong in ("4-3 x", "1:2:3:4-5 x", "0:07-0:08 x"):
                with self.subTest(wrong), self.assertRaises(ValueError):
                    films.describe(db, 1, [wrong])

    def test_a_film_is_hashed_once_and_found_after_it_was_moved(self):
        self.fill()
        shutil.move(self.own.parent, self.project / "Film/12.24_改名")
        self.outside.rename(self.root / "media/ball.mp4")
        with patch.object(locate, "sha256", side_effect=sha256) as hashed:
            self.assertIn("Film/12.24_改名/own.mp4", self.do("open", 2))
            self.assertEqual(hashed.call_count, 0)  # the render has written its hash down
            self.assertIn("media/ball.mp4", self.do("open", 1))
            self.do("open", 1)
            self.assertEqual(hashed.call_count, 1)  # the new place is remembered
        (self.root / "media/ball.mp4").write_bytes(b"another film")
        with self.assertRaisesRegex(SystemExit, "Error|error|Invalid"):
            self.do("view", 1, "1-2")
        with self.assertRaisesRegex(SystemExit, "ours belong in Film/"):
            self.do("add", movie(Path(self.enterContext(tempfile.TemporaryDirectory())) / "x.mp4", 1), "--title", "a", "--about", "b", "--origin", "c")

    def test_notes_keep_their_numbers_and_edits_by_hand(self):
        self.fill()
        self.do("note", "底线", "数字 0 中间不能有点。", "--source", "用户原话")
        self.do("note", "反馈", "整体很平淡", "--source", "用户原话", "--film", "片名")
        self.do("note", "建议", "可以用真实影像。", "--source", "用户原话", "--film", "科普")
        wishes = self.root / notes.WISHES
        wishes.write_text(wishes.read_text(encoding="utf-8").replace("不能有点", "不要有点"), encoding="utf-8")
        self.do("note", "推测", "也许开头太慢\n还没有验证", "--source", "Director", "--film", "片名")
        self.assertEqual([(n["number"], n["kind"], n["subject"]) for n in notes.read(self.root)],
                         [(1, "底线", "所有作品"), (3, "建议", "科普"), (2, "反馈", "片名"), (4, "推测", "片名")])
        self.assertIn("1　底线　所有作品　数字 0 中间不要有点。", self.do("search", "数字"))
        log = subprocess.run(["git", "-C", str(self.project / ".local"), "log", "--format=%s", "--reverse"], capture_output=True, encoding="utf-8").stdout.split("\n")
        self.assertEqual(log[:3], ["加入 运气的形状", "加入 片名", "写镜头 运气的形状"])
        self.assertEqual(log[3:], ["第 1 条 底线：数字 0 中间不能有点。", "第 2 条 反馈：整体很平淡", "第 3 条 建议：可以用真实影像。", "手工修改", "第 4 条 推测：也许开头太慢 还没有验证", ""])
        with self.assertRaisesRegex(SystemExit, "which film"):
            self.do("note", "经验", "x", "--source", "y")

    def test_the_list_and_the_page_repeat_what_is_stored(self):
        self.fill()
        self.do("note", "方向", "<b>面向观众</b>", "--source", "用户原话")
        listing = (self.root / "总片.md").read_text(encoding="utf-8")
        self.assertLess(listing.index("- 2　**片名**　自己的片子　0:04"), listing.index("- 1　**运气的形状**　从骰子讲到概率分布　0:06"))
        self.assertIn("&lt;b&gt;面向观众&lt;/b&gt;", (self.root / "创作库.html").read_text(encoding="utf-8"))

    def test_history_has_no_remote_and_takes_only_what_it_is_given(self):
        self.fill()
        note = self.root / "a.md"
        note.write_text("一", encoding="utf-8")
        self.assertTrue(keep("first", note, home=self.root.parent))
        self.assertFalse(keep("again", note, home=self.root.parent))
        for i in range(6):  # several commands may finish at the same moment
            (self.root / f"b{i}.md").write_text(str(i), encoding="utf-8")
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(list(pool.map(lambda i: keep(f"b{i}", self.root / f"b{i}.md", home=self.root.parent), range(6))), [True] * 6)
        git = lambda *a: subprocess.run(["git", "-C", str(self.root.parent), *a], capture_output=True, encoding="utf-8").stdout
        self.assertEqual(git("remote"), "")
        self.assertEqual(sorted(git("ls-files", "-z").split("\0")), ["", "creative/a.md", *(f"creative/b{i}.md" for i in range(6)), "creative/总片.md", "creative/片库.sqlite"])


class MeaningTest(unittest.TestCase):
    def test_a_text_is_cut_the_way_the_model_learnt_it(self):
        known = {p: i for i, p in enumerate(("[CLS]", "[SEP]", "[UNK]", "江", "面", "，", "v", "##4", "20", "##2", "##6"))}
        cut = lambda text: [list(known)[i] for i in meaning.pieces(text, known)]
        self.assertEqual(cut("江面 V4，2026"), ["[CLS]", "江", "面", "v", "##4", "，", "20", "##2", "##6", "[SEP]"])
        self.assertEqual(cut("vx江"), ["[CLS]", "[UNK]", "江", "[SEP]"])
        self.assertEqual(len(cut("江" * 900)), meaning.LONGEST)

    @unittest.skipIf(meaning.missing(films.ROOT), "the model is not on this computer")
    def test_the_real_model_knows_that_a_river_is_like_a_lake(self):
        texts = ["骰子特写，在空中翻滚落下", "白鹭飞过湖面，大楼的倒影", "三条公理逐条写出", "V4 的 O(n) 不变"]
        with tempfile.TemporaryDirectory() as root:
            shutil.copytree(films.ROOT / meaning.FOLDER, Path(root) / meaning.FOLDER, ignore=shutil.ignore_patterns("*.sqlite*"))
            self.assertEqual(meaning.nearest(root, "江面", texts, str)[0], texts[1])
            self.assertEqual(meaning.nearest(root, "赌博用的东西", texts, str, 1), texts[:1])


if __name__ == "__main__":
    unittest.main()
