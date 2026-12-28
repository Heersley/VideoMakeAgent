"""For users who do not want a dot inside the figure 0. Programmers' fonts have one: JetBrains Mono, Cascadia, Source Code Pro,
IBM Plex Mono, DejaVu Sans Mono, Liberation Mono and more.

It is seen from the outline a font draws, not from a list of names, so a font nobody thought of is found as well.

    python -m tools.fonts              # the fonts on this computer whose 0 has a dot
    python -m tools.fonts FILE...      # what the 0 of these font files looks like: plain, dot or slash

`refuse_dotted` keeps such fonts out of a film. tools/render.py calls it before it builds one, in a folder of works whose
settings, .videomakeagent.json, say `"plain_zero": true`.
"""

import functools
import sys
from pathlib import Path

from tools.locate import PROJECT

INSTEAD = "Latin Modern, the typeface of LaTeX, has plain zeros, and all its figures are equally wide." + (
    " It is in .local/fonts/latin-modern." if (PROJECT / ".local/fonts/latin-modern").is_dir() else "")
_known = {}  # what the 0 of each typeface in this process looks like, by skia's number for it


def shape(path):
    """'dot', 'slash' or 'plain' for the outline of a 0, or None when there is none."""
    import skia

    parts, outline = [], iter(skia.Simplify(path))  # overlapping strokes become one outline
    for verb, points in outline:
        if verb == skia.Path.kMove_Verb:
            parts.append(skia.Path().moveTo(points[0]))
        elif verb == skia.Path.kLine_Verb:
            parts[-1].lineTo(points[1])
        elif verb == skia.Path.kQuad_Verb:
            parts[-1].quadTo(points[1], points[2])
        elif verb == skia.Path.kConic_Verb:
            parts[-1].conicTo(points[1], points[2], outline.conicWeight())
        elif verb == skia.Path.kCubic_Verb:
            parts[-1].cubicTo(points[1], points[2], points[3])
    if not parts:
        return None
    around = []  # for each outline, how many others lie around it: the ring 0, its hole 1, a dot in the hole 2
    for part in parts:
        x, y = part.getPoint(0)
        around.append(sum(other.contains(x, y) for other in parts if other is not part))
    return "dot" if sorted(around) == [0, 1, 2] else "slash" if around.count(1) > 1 else "plain"


def zero(face):
    """What the 0 of a skia typeface looks like, or None when it draws none."""
    import skia

    glyph = face.unicharToGlyph(ord("0"))
    path = skia.Font(face, 1000).getPath(glyph) if glyph else None
    return shape(path) if path else None


def zero_in(file, index=0):
    import skia

    face = skia.Typeface.MakeFromFile(str(file), index)
    if face is None:
        raise ValueError(f"No font in {file}")
    return zero(face)


def dotted():
    """Families on this computer in which some style has the dot."""
    import skia

    manager = skia.FontMgr()
    styles = {manager.getFamilyName(n): manager.createStyleSet(n) for n in range(manager.countFamilies())}
    return sorted(name for name, s in styles.items() if any(zero(s.createTypeface(k)) == "dot" for k in range(s.count())))


def _check(face):
    if face is None:
        return
    number = face.uniqueID()
    if number not in _known:
        _known[number] = None  # reading the outline sets text in this font too
        _known[number] = zero(face)
    if _known[number] == "dot":
        raise ValueError(f"The 0 of {face.getFamilyName()} has a dot inside, and the user does not want that. Take another font. {INSTEAD}")


def refuse_dotted():
    """From here on this process cannot set text in a font whose 0 has a dot, with skia or with Pillow."""
    try:
        import skia
    except ImportError:
        return  # nothing here can read an outline
    if hasattr(skia.Font, "plain_zero_only"):
        return

    class Font(skia.Font):
        plain_zero_only = True

        def __init__(self, *args, **named):
            super().__init__(*args, **named)
            _check(self.refTypeface())

        def setTypeface(self, face):
            _check(face)
            super().setTypeface(face)

    skia.Font = Font
    try:
        from PIL import ImageFont
    except ImportError:
        return
    load = ImageFont.truetype

    @functools.wraps(load)
    def truetype(font=None, size=10, index=0, *args, **named):
        if isinstance(font, (str, Path)) and Path(font).is_file():
            _check(skia.Typeface.MakeFromFile(str(font), index))
        return load(font, size, index, *args, **named)

    ImageFont.truetype = truetype


def main():
    if files := sys.argv[1:]:
        for file in files:
            print(f"{zero_in(file)}: {file}")
        return
    print("Fonts on this computer with a dot in their 0:", ", ".join(dotted()) or "none")
    print(INSTEAD)


if __name__ == "__main__":
    main()
