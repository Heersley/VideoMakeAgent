"""One continuous stage, in design coordinates 1920 by 1080."""

from functools import lru_cache
from math import cos, sin
from pathlib import Path
from random import Random

import numpy as np
import skia as sk

W, H = 1920, 1080
MILK, GOLD, ICE, DIM = 0xFFF9F2DB, 0xFFFFCB72, 0xFF74F1EC, 0xFFAAD3DF
INK = 0xFF041428


def clip(v):
    return max(0, min(1, v))


def ease(x, a, b):
    u = clip((x - a) / (b - a))
    return u * u * (3 - 2 * u)


def window(x, a, b, r=0.45):
    return ease(x, a, a + r) * ease(x, b, b - r)


def mix(a, b, u):
    return a + (b - a) * u


def paint(c, a=1, w=0):
    p = sk.Paint(Color=c, AntiAlias=True)
    p.setAlphaf(clip(a))
    if w:
        p.setStyle(sk.Paint.kStroke_Style)
        p.setStrokeWidth(w)
        p.setStrokeCap(sk.Paint.kRound_Cap)
        p.setStrokeJoin(sk.Paint.kRound_Join)
    return p


def face(name, weight=None):
    path = Path("C:/Windows/Fonts") / name
    f = sk.Typeface.MakeFromFile(str(path))
    if not f:
        raise FileNotFoundError(path)
    if weight:
        pos = sk.FontArguments.VariationPosition
        coord = pos.Coordinates([pos.Coordinate(2003265652, weight)])
        f = f.makeClone(sk.FontArguments().setVariationDesignPosition(pos(coord)))
    return f


faces = {
    "song": face("NotoSerifSC-VF.ttf", 650),
    "hei": face("NotoSansSC-VF.ttf", 500),
    "roman": face("cambria.ttc"),
    "i": face("cambriai.ttf"),
}


@lru_cache(None)
def font(style, size):
    f = sk.Font(faces[style], size)
    f.setSubpixel(True)
    f.setHinting(sk.FontHinting.kNone)
    f.setEdging(sk.Font.Edging.kAntiAlias)
    return f


@lru_cache(230)
def lettering(s, style, size, col):
    f = font(style, size)
    if 0 in f.textToGlyphs(s):
        raise ValueError((style, s))
    width = f.measureText(s)
    surf = sk.Surface(int(width + size), size * 2)
    surf.getCanvas().clear(sk.ColorTRANSPARENT)
    surf.getCanvas().drawString(s, size * 0.5, size * 1.36, f, paint(col))
    return surf.makeImageSnapshot(), width


class Stage:
    def __init__(self, trace, width=W):
        self.trace = trace
        self.scale = width / W
        height = round(H * self.scale)
        self.pixels = np.empty((height, width, 4), dtype=np.uint8)
        self.surface = sk.Surface.MakeRasterDirect(
            sk.ImageInfo.MakeN32Premul(width, height), self.pixels
        )
        self.c = self.surface.getCanvas()
        self.c.scale(self.scale, self.scale)
        self.landscape()

        # Fixed fine paper texture. The water is animated independently.
        g = np.random.default_rng(23).normal(126, 53, (height, width)).clip(0, 255).astype("uint8")
        self.grain = sk.Image.fromarray(np.dstack([g, g, g, np.full_like(g, 255)]))
        self.paper()
        self.back = self.surface.makeImageSnapshot()
        self.boat(0)
        self.c.drawColor(sk.ColorSetA(INK, 212))
        self.shaded = self.surface.makeImageSnapshot()
        r = Random(13)
        self.ripples = [
            (
                r.uniform(-30, 1950),
                r.uniform(838, 1085),
                r.random() * 6,
                r.uniform(6, 59),
                r.random(),
            )
            for i in range(490)
        ]
        self.dust = [
            (r.random() * W, r.random() * H, r.random() * 6, r.uniform(0.45, 2.3))
            for i in range(115)
        ]

    def line(self, x, y, u, v, col=MILK, a=1, w=2):
        if a > 0:
            self.c.drawLine(x, y, u, v, paint(col, a, w))

    def dot(self, x, y, r, col=MILK, a=1, w=0):
        if a > 0 and r > 0:
            self.c.drawCircle(x, y, r, paint(col, a, w))

    def path(self, pts, col, a=1, w=0):
        if a <= 0:
            return
        p = sk.Path()
        p.addPoly(pts, not w)
        self.c.drawPath(p, paint(col, a, w))

    def wash(self, y1, y2, cols, a=1):
        p = paint(MILK, a)
        p.setShader(sk.GradientShader.MakeLinear([(0, y1), (0, y2)], cols))
        self.c.drawRect(sk.Rect.MakeLTRB(0, y1, W, y2), p)

    def glow(self, x, y, r, col=GOLD, a=1):
        if a <= 0:
            return
        p = paint(col, a)
        p.setShader(
            sk.GradientShader.MakeRadial(
                (x, y), r, [col, (col & 0xFFFFFF) | 0x48000000, col & 0xFFFFFF], [0, 0.38, 1]
            )
        )
        self.c.drawCircle(x, y, r, p)

    def text(self, x, y, s, size, col=MILK, a=1, style="song", anchor=0.5, kind="label"):
        # y is the optical centre. Choose one call per semantic run.
        if a < 0.006:
            return

        def draw(chars):
            px = round(size * self.scale)
            img, width = lettering(chars, style, px, col)
            self.c.save()
            self.c.resetMatrix()
            top = y * self.scale - px * (1.02 if style in ("i", "roman") else 0.99)
            self.c.drawImage(
                img,
                x * self.scale - width * anchor - px * 0.5,
                top,
                sk.SamplingOptions(),
                paint(col, a),
            )

            self.c.restore()

        self.trace.draw(draw, s, kind=kind)

    def landscape(self):
        r = Random(100)
        self.wash(0, H, [0xFF050C21, 0xFF102748, 0xFF28607A, 0xFFA4D1BE, 0xFF45AAAE])
        self.glow(1465, 340, 640, 0xFF58A2BC, 0.34)
        self.glow(355, 680, 700, 0xFF207899, 0.5)
        for i in range(1270):
            x, y = r.uniform(0, W), r.uniform(0, 720)
            self.dot(x, y, r.uniform(0.38, 1.65), MILK, r.uniform(0.1, 0.68) * (1 - y / 860))
        # A delicate waning moon and two atmospheric halos
        self.glow(1510, 195, 177, 0xFFFFE4BB, 0.23)
        self.dot(1510, 195, 91, MILK, 0.12, 1)
        self.dot(1510, 195, 73, MILK, 0.16, 1)
        self.dot(1510, 195, 51, 0xFFFFEFD1, 0.97)
        for i in range(180):
            x, y = r.uniform(-100, W), r.uniform(240, 765)
            self.path(
                [
                    (x, y),
                    (x + r.uniform(30, 200), y - r.uniform(1, 8)),
                    (x + r.uniform(200, 600), y + 1),
                ],
                0xFF8BE2E2,
                r.uniform(0.012, 0.046),
            )
        for k, col in enumerate([0xFF31627A, 0xFF204865, 0xFF12344E, 0xFF081E36, 0xFF06152B]):
            ridge = []
            for x in range(-5, W + 8, 3):
                y = (
                    550
                    + k * 65
                    + 78 * sin(x * 0.005 + k * 2.14)
                    + 38 * sin(x * 0.012 + 2 * k)
                    + 12 * sin(x * 0.031 + k)
                )
                y += 25 * sin(x * 0.003 - 2) + 6 * cos(x * 0.062) + r.uniform(-4, 4)
                y += max(0, 1 - abs(x - 930) / 600) * 130
                if k == 4:
                    y = min(838, y + 32)
                ridge.append((x, y))
            self.path(ridge + [(W, 850), (0, 850)], col, 0.89)
            if k > 1:
                for x, y in ridge:
                    if y > 834:
                        continue
                    h = r.uniform(3, 9 + 4 * k)
                    self.path([(x - 5, y + 7), (x, y - h), (x + 4, y + 9)], col)
            if k < 4:
                self.wash(555 + k * 49, 850, [0x0058C5D1, 0x6058C5D1], 0.66)
        # Inhabited shoreline, with upturned eaves.
        for x in (0, 1170):
            end = 670 if not x else W
            edge = [(i, 810 + 12 * sin(i * 0.018) + r.uniform(-5, 5)) for i in range(x, end + 1, 4)]
            self.path(edge + [(end, 839), (x, 839)], 0xFF0B2135)
        for j in range(100):
            x = r.uniform(20, W)
            if 640 < x < 1210:
                continue
            y = r.uniform(794, 837)
            z = r.uniform(0.38, 1)
            self.house(x, y, z, 1, r)
        self.house(1658, 801, 1.44, 6, r)
        self.house(260, 810, 1.16, 3, r)
        self.wash(837, H, [0xFF31647A, 0xFF102F49, 0xFF071B31, 0xFF040D20])
        for i in range(2400):
            x, y = r.uniform(0, W), r.uniform(838, H)
            self.line(
                x,
                y,
                x + r.uniform(1, 66),
                y,
                0xFF8ADACD if i % 2 else INK,
                r.uniform(0.04, 0.28),
                r.uniform(0.6, 2),
            )
        # Print a slightly irregular, windswept shore reflection.
        for x in (260, 1658, 1510, 1304, 399, 58, 1882):
            for j in range(85):
                dy = 178 * r.random() ** 2
                xx = x + r.gauss(0, 10 + dy * 0.18)
                self.line(
                    xx,
                    838 + dy,
                    xx + r.uniform(2, 36),
                    838 + dy,
                    GOLD,
                    0.48 * (1 - dy / 180) * r.random(),
                    1.5,
                )

    def house(self, x, y, z, n, r):
        c = 0xFF07162B
        self.path(
            [(x - 17 * z, y - 1), (x + 17 * z, y - 1), (x + 26 * z, 838), (x - 26 * z, 838)], c
        )
        for i in range(n):
            w = (28 - i * 2) * z
            self.path(
                [
                    (x - w * 0.65, y + 2),
                    (x - w * 0.65, y - 21 * z),
                    (x + w * 0.65, y - 21 * z),
                    (x + w * 0.65, y + 2),
                ],
                c,
            )
            for j in range(-2, 3):
                xx = x + j * w * 0.244
                self.line(xx, y - 6 * z, xx, y - 14 * z, GOLD, r.uniform(0.3, 0.95), 3 * z)
                self.glow(xx, y - 9 * z, 13 * z, GOLD, 0.16)
            y -= z * 17
            roof = [
                (x - w * 1.35, y - z * 5),
                (x - w * 0.8, y - z * 3),
                (x, y - 19 * z),
                (x + w * 0.8, y - z * 3),
                (x + w * 1.35, y - z * 5),
                (x + w * 0.89, y + 2 * z),
                (x - w * 0.89, y + 2 * z),
            ]
            self.path(roof, c)
            self.path(roof[:5], 0xFF8CBDC0, 0.5, 1.5)
            y -= 11 * z
        self.line(x, y, x, y - 26 * z, c, 1, 2 * z)

    def boat(self, t):
        self.c.save()
        self.c.translate(909, 844 + 2 * sin(2 * t))
        self.c.rotate(0.6 * sin(2 * t))
        c = 0xFF020A17
        self.line(-138, -38, -174, 27, c, 1, 4)
        self.line(-104, -48, -104, -11, c, 1, 4)
        self.line(-111, -48, -63, -48, c, 1, 4)
        self.line(-72, -47, -72, -32, c, 1, 2)
        self.glow(-72, -28, 68, 0xFFFF8827, 0.81)
        self.dot(-72, -28, 9, 0xFFFF9928)
        self.dot(-72, -28, 6, MILK)
        # Cloak, hat and bent arm of the boatman
        self.path([(-8, -9), (4, -47), (14, -64), (24, -60), (33, -36), (49, -12)], c)
        self.dot(18, -65, 11, c)
        self.path([(-7, -66), (13, -87), (43, -75)], c)
        self.line(13, -87, 43, -75, GOLD, 0.81, 1.7)
        self.path([(16, -49), (39, -37), (51, -46)], c, 1, 8)
        self.path([(29, -53), (39, -41), (51, -49)], GOLD, 0.78, 1.6)
        self.path(
            [(-158, -26), (-129, -13), (100, -13), (140, -28), (112, -3), (79, 3), (-119, 3)], c
        )
        self.path([(-158, -26), (-129, -13), (100, -13), (140, -28)], GOLD, 0.83, 2)
        self.c.restore()

    def night(self, t, shade, light=1):
        self.c.save()
        self.c.resetMatrix()
        self.c.drawImage(self.shaded if shade == 1 else self.back, 0, 0)
        self.c.restore()
        if shade == 1:
            for x, y, p, r in self.dust[::3]:
                self.dot(
                    x + 11 * sin(t * 0.45 + p),
                    y + 12 * sin(0.3 * t - p),
                    r,
                    GOLD,
                    0.11 + 0.1 * sin(p + t),
                )
            return
        for x, y, p, w, k in self.ripples:
            xx = x + 14 * sin(t * 1.2 + p)
            a = (0.5 + 0.47 * sin(3 * t + p)) * k
            self.line(xx, y, xx + w, y, ICE, 0.33 * a, 1.6)
            if abs(x - 930) < 90:
                self.line(xx, y, xx + w, y, GOLD, a * light, 2)
        for x, y, p, r in self.dust:
            xx = x + 15 * sin(t * 0.5 + p)
            yy = y + 12 * sin(0.76 * t - p)
            a = 0.4 + 0.36 * cos(p + t * 1.3)
            self.dot(xx, yy, r, GOLD, a)
            if r > 1.8:
                self.glow(xx, yy, r * 6, GOLD, 0.4 * a)
        self.boat(t)
        if shade > 0:
            self.c.drawColor(sk.ColorSetA(INK, round(212 * shade)))

    def paper(self):
        self.c.save()
        self.c.resetMatrix()
        self.c.drawImage(self.grain, 0, 0, sk.SamplingOptions(), paint(MILK, 0.037))
        self.c.restore()

    def pearl(self, x, y, t, r=13, a=1):
        self.glow(x, y, r * 12, GOLD, 0.34 * a)
        self.glow(x, y, r * 5, 0xFFFFAC31, 0.83 * a)
        self.dot(x, y, r * 1.13, GOLD, a)
        self.dot(x, y, r, MILK, a)
        self.dot(x, y, r * (1.7 + 0.12 * sin(3 * t)), MILK, 0.57 * a, 1.6)
        self.line(x - r * 3.6, y, x + r * 3.6, y, MILK, a * 0.67, 1)
        self.line(x, y - r * 3.6, x, y + r * 3.6, MILK, a * 0.67, 1)
