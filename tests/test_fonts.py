"""A dot inside the figure 0 is seen from the outline, and where the user does not want it, such a font never reaches a film."""

import contextlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from tools import fonts
from tools import render as chunked
from tools.locate import MARK

HAS_SKIA = importlib.util.find_spec("skia") is not None


class Numbers:
    """A film that sets its numbers in one of the fonts with a dot."""

    def __init__(self, trace, width):
        import skia

        self.font = skia.Font(skia.Typeface(fonts.dotted()[0]), 20)

    def render(self, t):
        return bytes(64 * 36 * 4)


@unittest.skipUnless(HAS_SKIA, "requires skia-python")
class FontTest(unittest.TestCase):
    def outline(self, *ovals):
        import skia

        path = skia.Path()
        path.setFillType(skia.PathFillType.kEvenOdd)
        for box in ovals:
            path.addOval(skia.Rect(*box))
        return path

    def test_shapes(self):
        import skia

        outer, hole = (0, 0, 60, 100), (12, 12, 48, 88)
        ring = self.outline(outer, hole)
        self.assertEqual(fonts.shape(ring), "plain")
        self.assertEqual(fonts.shape(self.outline(outer, hole, (24, 42, 36, 58))), "dot")
        self.assertEqual(fonts.shape(self.outline(outer, hole, (26, 30, 34, 70))), "dot")  # some draw it as a short bar
        bar = skia.Path().moveTo(40, 5).lineTo(48, 5).lineTo(20, 95).lineTo(12, 95).close()
        self.assertEqual(fonts.shape(skia.Op(ring, bar, skia.kUnion_PathOp)), "slash")
        self.assertIsNone(fonts.shape(skia.Path()))
        rosette = self.outline(outer, hole, (24, 42, 36, 58), (5, 45, 9, 55), (51, 45, 55, 55))
        self.assertNotEqual(fonts.shape(rosette), "dot")  # a picture font may put anything in the place of a 0

    def test_a_film_cannot_use_such_a_font_where_the_settings_say_so(self):
        if not fonts.dotted():
            self.skipTest("no font with a dotted 0 on this computer")
        for settings in ({"plain_zero": True}, {}):
            with self.subTest(settings), tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
                Path(MARK).write_text(json.dumps(settings), encoding="utf-8")
                refused = self.assertRaisesRegex(RuntimeError, "has a dot inside, and the user does not want that") if settings else contextlib.nullcontext()
                with refused:
                    chunked.render(Numbers, Path(tmp) / "film", duration=1.0, width=64, height=36, fps=10, name="numbers",
                                   work=Path(tmp) / "work", say=lambda *a: None)
                self.assertEqual((Path(tmp) / "film/numbers.mp4").exists(), not settings)


if __name__ == "__main__":
    unittest.main()
