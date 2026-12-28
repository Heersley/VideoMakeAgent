"""The Director's library on small made-up films, in a project folder of its own. The real library is never opened."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from creative_library import __main__ as cli
from creative_library import films, look, meaning, notes, page
from tools import locate
from tools.history import keep
from tools.text_review import sha256


def movie(path, seconds, source="testsrc2"):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([locate.media_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", f"{source}=size=320x180:rate=10", "-f", "lavfi", "-i", "sine=440",
                    "-t", str(seconds), "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


class MediaToolsTest(unittest.TestCase):
    def test_windows_skips_an_incomplete_ffmpeg_and_keeps_the_pair_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, full = Path(tmp) / "old", Path(tmp) / "full"
            for folder in (old, full):
                folder.mkdir()
                for name in ("ffmpeg.exe", "ffprobe.exe"):
                    (folder / name).touch()
            with patch("os.get_exec_path", return_value=[str(old), str(full)]), patch("subprocess.run") as run:
                run.side_effect = [subprocess.CompletedProcess([], 0, b"scale"), subprocess.CompletedProcess([], 0, b"tile drawtext")]
                self.assertEqual(locate._windows_ffmpeg.__wrapped__(), full)
            with patch.dict(os.environ, FFMPEG_BIN=str(old)):
                self.assertEqual(locate.media_tool("ffprobe"), str(old / "ffprobe"))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("git"), "requires FFmpeg and Git")
class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.project = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.project / ".local/creative"
        for module in (locate, films, look):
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
        self.assertIn("1　运气的形状　0:01–0:02.5　开场：高尔顿板，落珠", found)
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

    def test_a_film_that_was_just_rendered_can_be_seen_and_heard_without_a_library(self):
        looked = self.do("view", "Film/12.23/片名_V1/own.mp4", "0:01-0:03", "--frames", 2, "--clip")
        self.assertIn("0:01.5、0:02.5", looked)
        picture = self.project / ".local/tmp/library/片名_V1_own_1-3.jpg"
        self.assertIn(str(picture), looked)
        self.assertTrue(picture.is_file() and picture.with_suffix(".mp4").is_file())
        self.assertIn("从左到右", self.do("view", "Film/12.23/片名_V1/own.mp4"))
        self.assertEqual(len(self.do("listen", "Film/12.23/片名_V1/own.mp4").splitlines()), 1)
        for action in ("view", "listen"):
            with self.assertRaisesRegex(SystemExit, "neither the number"):
                self.do(action, "Film/nowhere.mp4")
        self.assertFalse((self.root / films.NAME).exists())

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
            self.assertEqual(set(given), {"江面", "开场：水滴", "高尔顿板，落珠"})  # what used to open the film no longer does
            with films.library(self.root) as db:
                everything, theirs = (films.search(self.root, db, ["江面"], external=only)[2] for only in (False, True))
            self.assertEqual(({s["film"] for s in everything}, {s["film"] for s in theirs}), ({1, 2}, {1}))
            self.assertIn("第一次出现的做法：水面倒影。", self.do("describe", 1, "4-5 白鹭飞过湖面〔水面倒影〕", "5-6 湖面，倒影变淡〔水面倒影〕"))
            self.assertEqual(self.do("search", "江面").count("〔水面倒影〕2 处，1 部片"), 1)
            self.assertEqual(self.do("search", "江面", "--film", 1).count("〔水面倒影〕"), 2)

    def test_looking_never_starts_an_empty_library(self):
        for args in (("search", "落珠"), ("open", 1), ("view", 1, "0-1"), ("describe", 1, "0-1 落珠")):
            with self.subTest(args), self.assertRaisesRegex(SystemExit, "There is no library"):
                self.do(*args)
        self.assertFalse((self.root / films.NAME).exists())
        self.do("note", "底线", "2K 60 fps", "--source", "用户")
        self.assertIn("2K 60 fps", self.do("search", "2K"))

    def test_ten_looks_at_once_do_not_start_forty_ffmpegs(self):
        running, most, lock = 0, 0, threading.Lock()

        def slow(*args, **options):
            nonlocal running, most
            with lock:
                running += 1
                most = max(most, running)
            time.sleep(0.01)
            with lock:
                running -= 1
            return subprocess.CompletedProcess(args, 0, b"", b"")

        with patch.object(subprocess, "run", slow), ThreadPoolExecutor(10) as looks:
            list(looks.map(lambda n: films.sheet("film.mp4", 0, 12, self.root / f"{n}.jpg"), range(10)))
        self.assertEqual(most, 4)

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

    def test_an_observation_and_a_counterexample_use_the_existing_note_command(self):
        self.do("note", "经验", "观众能否看清", "--source", "试映", "--film", "甲", "--condition", "小屏",
                "--design", "镜头推近", "--reason", "字更大", "--outcome", "认出了号码")
        self.do("note", "反馈", "看不出在哪", "--source", "用户原话", "--film", "乙", "--counter-to", "1")
        for part in ("反例 #2", "小屏", "镜头推近", "原因推测", "认出了号码"):
            self.assertIn(part, self.do("search", "#1"))
        self.assertIn("反例 #1", self.do("search", "#2"))
        self.assertFalse((self.root / notes.WISHES).exists())
        html = (self.root / page.PAGE).read_text(encoding="utf-8")
        for i in (1, 2):
            self.assertIn(f"href='#note-{i}'", html)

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
        self.assertNotIn("用过的做法", (self.root / "总片.md").read_text(encoding="utf-8"))
        self.do("describe", 1, "0-1 掷骰子〔让观众猜〕", "4-5 弹珠堆成曲线〔随机累积成形〕", "5-6 再掷一次〔让观众猜〕")
        self.assertNotIn("第一次出现", self.do("describe", 2, "0-1 彩条〔让观众猜〕"))
        self.do("note", "方向", "<b>面向观众</b>", "--source", "用户原话")
        listing = (self.root / "总片.md").read_text(encoding="utf-8")
        for text in (listing, (self.root / "创作库.html").read_text(encoding="utf-8")):
            self.assertIn("让观众猜 2 部、随机累积成形", text)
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
        run, dropped = subprocess.run, []

        def interrupted(args, **options):  # another commit forgets what was just added, as it happens when two are made at once
            done = run(args, **options)
            if "add" in args and not dropped:
                dropped.append(run([*args[: args.index("add")], "rm", "-q", "--cached", args[-1]], **options).returncode)
            return done

        (self.root / "c.md").write_text("二", encoding="utf-8")
        with patch.object(subprocess, "run", interrupted):
            self.assertTrue(keep("c", self.root / "c.md", home=self.root.parent))
        self.assertEqual(dropped, [0])
        git = lambda *a: subprocess.run(["git", "-C", str(self.root.parent), *a], capture_output=True, encoding="utf-8").stdout
        self.assertEqual(git("remote"), "")
        self.assertEqual(sorted(git("ls-files", "-z").split("\0")), ["", "creative/a.md", *(f"creative/b{i}.md" for i in range(6)), "creative/c.md", "creative/总片.md", "creative/片库.sqlite"])


class DirectorSearchTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "creative"

    def test_rules_only_show_explicit_constraints_and_scope_without_opening_history(self):
        def rules():
            with contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")) as out:
                cli.main(["--root", str(self.root), "rules"])
                out.seek(0)
                return out.read()

        self.assertEqual(rules(), "")
        self.assertFalse(self.root.exists())
        notes.write(self.root, "底线", "第一行\n第二行", "私人出处")
        self.assertEqual(rules(), "#1 · 所有作品\n第一行\n第二行\n")
        notes.write(self.root, "建议", "参考过去的设计", "用户")
        notes.write(self.root, "方向", "全景", "用户")
        notes.write(self.root, "底线", "局部约束", "用户", "片甲")
        (self.root / notes.STORY).write_bytes(b"\xff")
        with patch.object(films, "library", side_effect=AssertionError), patch.object(meaning, "nearest", side_effect=AssertionError):
            *hard, others = rules().splitlines()
        self.assertEqual(hard, ["#1 · 所有作品", "第一行", "第二行", "#4 · 片甲", "局部约束"])
        self.assertRegex(others, "方向与建议 2 条.*" + notes.WISHES)  # it learns that there are more, and decides itself whether to read them
        self.assertFalse((self.root / films.NAME).exists())

    def test_conditions_sources_and_contrasts_survive_in_both_directions(self):
        notes.write(self.root, "底线", "通用约束", "用户")
        notes.write(self.root, "经验", "潮汐的节奏", "导演记录", "片甲", condition="缓慢移动",
                    design="具体镜头脚本", reason="推断原因", outcome="观众认出时间变化")
        notes.write(self.root, "评语", "观众可能分心", "独立审片", "片乙", counter_to=2)
        with films.library(self.root, new=True) as db:
            full = look.search(self.root, db, ["#2"])
            for word in ("缓慢移动", "具体镜头脚本", "原因推测", "观众认出", "导演记录", "反例 #3"):
                self.assertIn(word, full)
            self.assertIn("反例 #2", look.search(self.root, db, ["#3"]))
            both = look.search(self.root, db, ["#3", "#1", "#99"])
            self.assertIn("通用约束", both)
            self.assertIn("观众可能分心", both)
            self.assertEqual(look.search(self.root, db, ["#99"]), "此范围内没有这条记录。")
            self.assertIn("观众可能分心", look.search(self.root, db, ["潮汐"]))

    def test_no_promoting_film_evidence_or_linking_unknown_records(self):
        notes.write(self.root, "方向", "受众优先", "用户")
        for target in (1, 999):
            with self.assertRaises(ValueError):
                notes.write(self.root, "经验", "片头", "现场", "片甲", counter_to=target)
        with self.assertRaises(ValueError):
            notes.write(self.root, "方向", "例子", "现场", design="任意")
        self.assertEqual(len(notes.read(self.root)), 1)

    def test_every_device_gets_one_line_and_its_name_finds_all_of_it(self):
        with films.library(self.root, new=True) as db:
            for film in (1, 2, 3):
                db.execute("INSERT INTO films VALUES(?,?,'介绍','作者',1,?,?,90)", (film, f"片{film}", str(film), str(film)))
            films.describe(db, 1, ["0-1 退潮〔首尾呼应〕", "1-2 退潮特写〔推近细节〕", "2-3 退潮，没有写做法"])
            films.describe(db, 2, ["0-1 又一次退潮〔首尾呼应〕", "1-2 退潮的声音 〔 首尾呼应 〕"])
            films.describe(db, 3, ["0-1 灯塔〔首尾呼应〕"])
            text = look.search(self.root, db, ["退潮"])
            self.assertIn("  1　片1　0:00–0:01　开场：退潮〔首尾呼应〕4 处，3 部片\n", text + "\n")
            self.assertEqual(text.count("首尾呼应"), 1)
            self.assertIn("退潮特写〔推近细节〕\n", text + "\n")  # used once, so there is nothing to count
            self.assertIn("没有写做法", text)
            self.assertEqual(look.search(self.root, db, ["首尾呼应"]).count("4 处，3 部片"), 4)
            self.assertEqual(look.search(self.root, db, ["首尾"]).count("4 处，3 部片"), 1)  # a part of the name asks for nothing in particular
            self.assertEqual(look.search(self.root, db, ["退潮"], film=2).count("首尾呼应"), 2)  # whoever studies one film sees all of it

    def test_a_library_that_was_started_earlier_takes_names_too(self):
        with films.library(self.root, new=True) as db:
            db.execute("INSERT INTO films VALUES(1,'片','介绍','作者',1,'1','1',90)")
            db.execute("ALTER TABLE shots DROP COLUMN device")  # as it was before there were names
            db.execute("INSERT INTO shots VALUES(1,0,1,'退潮',0)")
        with films.library(self.root) as db:
            self.assertEqual([tuple(s) for s in films.shots(db, 1)], [(1, 0, 1, "退潮", 0, "")])
            films.describe(db, 1, ["1-2 涨潮〔重复累积〕"])
            self.assertEqual(films.devices(db), {"重复累积": (1, 1)})

    def test_how_films_begin_and_end_is_found_though_nobody_wrote_it_down(self):
        with films.library(self.root, new=True) as db:
            for film in (1, 2):
                db.execute("INSERT INTO films VALUES(?,?,'介绍','作者',?,?,?,90)", (film, f"片{film}", film == 1, str(film), str(film)))
                db.execute("INSERT INTO shots VALUES(?,0,1,'画面上的字',1,'')", (film,))
            films.describe(db, 1, ["0-5 日出", "5-80 赶路", "80-90 日落"])
            films.describe(db, 2, ["3-90 雨"])
            scenes = lambda *words, **scope: [s["what"] for s in films.search(self.root, db, words, **scope)[1]]
            self.assertEqual(sorted(scenes("开场")), ["开场：日出", "开场：雨"])
            self.assertEqual(scenes("结尾"), ["结尾：日落"])
            self.assertEqual(scenes("开场", external=True), ["开场：雨"])
            self.assertEqual(scenes("赶路"), ["赶路"])
            self.assertEqual([s["what"] for s in films.shots(db, 1)], ["日出", "赶路", "日落"])  # the description itself stays as it was written

    def test_no_film_goes_on_and_on_while_others_have_something_to_show(self):
        with films.library(self.root, new=True) as db:
            for film in (1, 2):
                db.execute("INSERT INTO films VALUES(?,?,'介绍','作者',1,?,?,90)", (film, f"片{film}", str(film), str(film)))
            films.describe(db, 1, [f"{n}-{n + 1} 夜里退潮" for n in range(5)])
            films.describe(db, 2, ["0-1 退潮"])
            text = look.search(self.root, db, ["夜里", "退潮"])  # by the words alone, film 2 would come last
            self.assertEqual([line.split("　")[1] for line in text.splitlines() if line.startswith("  ")], ["片1"] * 3 + ["片2"] + ["片1"] * 2)

    def test_notes_that_use_a_shorter_name_belong_to_the_film(self):
        notes.write(self.root, "经验", "倒影要切成横条", "Director", "湖边")
        notes.write(self.root, "反馈", "倒影太亮", "用户", "示例")
        with films.library(self.root, new=True) as db:
            for i, title in enumerate(("夏天的湖边", "示例", "示例 V1"), 1):
                db.execute("INSERT INTO films VALUES(?,?,'介绍','作者',1,?,?,9)", (i, title, title, title))
            for film, (mine, other) in {1: (1, 2), 2: (2, 1), 3: (2, 1)}.items():
                with self.subTest(film):
                    found = look.search(self.root, db, ["倒影"], film=film)
                    self.assertIn(f"  {mine}　", found)
                    self.assertNotIn(f"  {other}　", found)
                    self.assertIn("出处：", look.search(self.root, db, [f"#{mine}"], film=film))

    def test_film_filter_preserves_focus_and_external_scope(self):
        with films.library(self.root, new=True) as db:
            for i, title in enumerate(("甲", "乙"), 1):
                db.execute("INSERT INTO films VALUES(?,?,'介绍','作者',?,?,?,9)", (i, title, i == 1, title, title))
                db.executemany("INSERT INTO shots VALUES(?,?,?,'潮汐',0,'')", [(i, j, j+1) for j in range(3)])
            notes.write(self.root, "反馈", "潮汐太暗", "用户", "乙")
            text = look.search(self.root, db, ["潮汐"])
            self.assertEqual([line.split("　")[1] for line in text.splitlines()[1:4]], ["乙", "甲", "乙"])
            self.assertNotIn("乙", look.search(self.root, db, ["潮汐"], film=1))
            self.assertEqual(films.search(self.root, db, ["潮汐"], external=True, film_id=1), ([], [], []))
            with self.assertRaises(ValueError):
                look.search(self.root, db, ["潮汐"], film=4)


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
