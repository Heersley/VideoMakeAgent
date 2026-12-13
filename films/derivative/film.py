"""A moving point and its neighbourhood."""

from math import sin, cos, pi, exp, hypot
from .lake import Stage, MILK, GOLD, ICE, DIM, INK, sk, paint, ease, mix, window, clip

FPS = 30
DURATION = 88
ORIGIN = 794


def height(t):
    return 5 * t * (4 - t)


def speed(t):
    return 20 - 10 * t


def position(t):
    return 190 + 245 * t, ORIGIN - 27 * height(t)


def step(t, keys):
    for (a, x), (b, y) in zip(keys, keys[1:]):
        if t <= b:
            return mix(x, y, ease(t, a, b))
    return keys[-1][1]


class Film(Stage):
    def caption(self, t, start, end, s):
        a = window(t, start, end)
        if a:
            self.text(960, 972 + 12 * (1 - a), s, 53, MILK, a, "song", kind="subtitle")

    def arrow(self, x, y, u, v, a, color=ICE):
        length = hypot(u - x, v - y)
        if length < 2:
            return
        dx, dy = (u - x) / length, (v - y) / length
        r = min(length / 2, 20)
        self.line(x, y, u - dx * r * 0.55, v - dy * r * 0.55, color, a, 5)
        self.path(
            [
                (u, v),
                (u - r * dx + r * 0.45 * dy, v - r * dy - r * 0.45 * dx),
                (u - r * dx - r * 0.45 * dy, v - r * dy + r * 0.45 * dx),
            ],
            color,
            a,
        )

    def flight(self, t, q, a, trail=True):
        y = ORIGIN - 27 * height(q)
        if trail:
            for i in range(1, 82):
                age = i * 0.006
                if q < age:
                    continue
                fade = 1 - i / 82
                dy = ORIGIN - 27 * height(q - age)
                dx = 960 + sin(47 * i) * age * 35
                self.dot(dx, dy + age * age * 63, 2 + 2 * sin(i) ** 2, GOLD, a * fade * 0.95)
                if i % 4 == 0:
                    self.glow(dx, dy, 25, GOLD, a * fade * 0.46)
        self.pearl(960, y, t, 17, a)

    def opening(self, t):
        a = window(t, 0, 5.6, 0.65)
        self.flight(t, 1, a, False)
        self.text(960, 160, "它在上升，还是下落？", 75, MILK, window(t, 0.65, 5.25, 0.72))
        if t > 5.25:
            q = 4 * clip((t - 5.8) / 4)
            self.flight(t, q, window(t, 5.25, 10.35, 0.55))
            self.caption(t, 5.48, 10.22, "把一颗光珠竖直抛起。")
            for i in (1, 3):
                dt = t - 5.8 - i
                if 0 <= dt < 0.7:
                    self.dot(960, 389, 20 + dt * 110, GOLD, 1 - dt / 0.7, 3)

    def axes(self, t, a):
        x0, y0 = position(0)
        for h in (0, 5, 10, 15, 20):
            y = y0 - h * 27
            self.line(x0, y, 1200, y, DIM, 0.22 * a, 1.5)
            self.text(143, y, str(h), 37, DIM, a, "roman")
        for i in range(5):
            x, y = position(i)
            self.line(x, 220, x, y0, DIM, 0.12 * a, 1.4)
            self.line(x, y0, x, y0 + 10, DIM, a, 2)
            self.text(x, y0 + 45, str(i), 40, DIM, a, "roman")
        self.line(x0, 200, x0, y0, DIM, 0.67 * a)
        self.line(x0, y0, 1215, y0, DIM, 0.67 * a)
        self.text(192, 145, "高度（米）", 36, DIM, a, "hei")
        self.text(1290, 838, "时间（秒）", 35, DIM, a, "hei")
        self.text(692, 89, "h(t) = 20t − 5t²", 58, MILK, a, "i")

    def curve(self, start, end, transform, a, w=5, color=GOLD):
        x, y = transform(start)
        u, v = transform(end)
        m, n = transform((start + end) / 2)
        p = sk.Path()
        p.moveTo(x, y)
        p.quadTo(2 * m - 0.5 * (x + u), 2 * n - 0.5 * (y + v), u, v)
        for size, alpha in [(w * 5, 0.045), (w * 2.3, 0.115), (w, 1)]:
            self.c.drawPath(p, paint(color, a * alpha, size))

    def plot(self, t, a):
        q = 4 * clip((t - 12) / 4)
        self.axes(t, a)
        if t < 77.65:
            self.curve(0, q, position, ease(t, 10.5, 11.7))
        if t < 16.55:
            x, y = position(q)
            self.line(x, y, x, ORIGIN, GOLD, 0.6 * a, 2)
            self.pearl(x, y, t, 13, a * ease(t, 16.52, 16))
        if t < 21.5:
            self.caption(t, 10.44, 16.15, "把时间向右铺开，记下光珠每一刻的高度。")
            self.caption(t, 16.16, 21.45, "第 1 秒和第 3 秒，光珠都在 15 米高的地方。")
            self.text(1538, 390, "只看高度", 57, MILK, window(t, 16, 21.4))
            self.text(1538, 494, "分不出方向", 62, GOLD, window(t, 17, 21.4))
            self.text(1538, 410, "一个简化的模型", 43, DIM, window(t, 11.55, 16))
            self.text(1538, 503, "忽略空气阻力", 49, MILK, window(t, 11.55, 16))
        self.caption(t, 21.45, 25.9, "就看第 1 秒这一瞬间。它有多快？")
        b = window(t, 15.75, 22.4, 0.6)
        if b:
            for i in range(36):
                self.line(190 + i * 21, 389, 200 + i * 21, 389, GOLD, b * 0.9, 2.8)
            self.pearl(925, 389, t, 13, b)
        self.text(1538, 376, "一瞬间", 74, GOLD, window(t, 21.54, 25.85))
        self.text(1538, 502, "时间间隔为零", 45, MILK, window(t, 22.3, 25.85))
        self.text(1538, 586, "没法直接做除法", 45, MILK, window(t, 23.1, 25.85))
        if t < 53.2:
            self.pearl(435, 389, t, 13, window(t, 15.8, 53.4))
        if 25.5 < t < 54:
            self.secants(t)
        if t > 52.5:
            self.tangent(t)

    def slope_line(self, cx, cy, slope, a, length=355):
        k = -27 * slope / 245
        dx = length / (1 + k * k) ** 0.5
        if cy < 500:
            dx = min(dx, (cy - 155) / max(0.001, abs(k)))
        self.line(cx - dx, cy - k * dx, cx + dx, cy + k * dx, ICE, a * 0.12, 15)
        self.line(cx - dx, cy - k * dx, cx + dx, cy + k * dx, ICE, a, 4.7)

    def secants(self, t):
        self.caption(t, 25.9, 30, "从第 1 秒到第 2 秒，光珠又升了 5 米。")
        self.caption(t, 30, 35, "这条割线的斜率，就是这一秒的平均速度。")
        self.caption(t, 35, 39.4, "把第二个点拉近，时间间隔就缩短了。")
        self.caption(t, 39.4, 44.3, "从右边靠近，平均速度越来越接近 10 米/秒。")
        self.caption(t, 44.3, 48.7, "换到左边，取第 1 秒之前的一小段。")
        self.caption(t, 48.7, 53.35, "时间间隔趋近于零，两边的平均速度都趋近于 10。")
        left = t >= 44.3
        start = 44.3 if left else 35
        gap = step(
            t - start,
            [
                (0, 1),
                (1.25, 0.5),
                (2.5, 0.5),
                (3.75, 0.1),
                (5, 0.1),
                (6.25, 0.01),
                (7.5, 0.01),
                (8.65, 0.0001),
            ],
        )
        d = -min(0.5, gap) if left else gap
        x, y = position(1 + d)
        a = window(t, 26, 53.65, 0.65) * (1 - window(t, 43.72, 44.88, 0.55))
        b = window(t, 26.5, 35.6, 0.65)
        self.path([(435, 389), (x, 389), (x, y)], ICE, 0.115 * b)
        self.line(435, 389, x, 389, ICE, b * 0.83, 3)
        self.line(x, 389, x, y, ICE, b * 0.83, 3)
        f = window(t, 26.7, 35.1)
        self.text(556, 440, "1 秒", 40, ICE, f, "hei")
        self.text(758, 332, "5 米", 40, ICE, f, "hei")
        self.slope_line(435, 389, 10 - 5 * d, a * ease(t, 28.6, 29.6), 355)
        self.dot(x, y, 16, INK, a)
        self.dot(x, y, 12, ICE, a)
        self.dot(x, y, 21, ICE, a * 0.45, 2)
        b = window(t, 26, 35)
        self.text(1525, 254, "平均速度", 55, MILK, b)
        self.text(1525, 369, "高度变化量", 40, ICE, b, "hei")
        self.line(1378, 412, 1672, 412, ICE, b, 2.5)
        self.text(1525, 452, "时间间隔", 40, ICE, b, "hei")
        self.text(1525, 568, "5 ÷ 1 = 5", 66, MILK, window(t, 27.8, 35), "roman")
        self.text(1525, 683, "5 米/秒", 64, GOLD, window(t, 29.1, 35), "hei")
        if t < 34.95:
            return
        # The lens magnifies both axes by the same factor about t=1.
        z = min(60, 0.6 / abs(d))
        v = window(t, 35.95, 52.95, 0.52) * (1 - window(t, 43.72, 45.1, 0.65))
        if v:
            cx, cy = 747, 572
            self.line(459, 410, 687, 542, DIM, 0.45 * v)
            self.dot(cx, cy, 171, INK, v)
            self.dot(cx, cy, 171, DIM, 0.77 * v, 2)
            self.c.save()
            self.c.clipPath(sk.Path().addCircle(cx, cy, 169), True)

            def lens(u):
                return cx + 245 * z * (u - 1 - d / 2), cy - 27 * z * (
                    height(u) - (15 + height(1 + d)) / 2
                )

            self.curve(0, 2, lens, v, 4)
            self.slope_line(cx, cy, 10 - 5 * d, v)
            self.dot(*lens(1), 10, GOLD, v)
            self.dot(*lens(1 + d), 10, ICE, v)
            self.c.restore()
            self.text(cx - 95, cy - 61, f"×{z:.1f}", 30, DIM, v, "roman")
        for side, begin, finish in [(1, 35, 44.3), (-1, 44.3, 53.3)]:
            b = window(t, begin, finish)
            if not b:
                continue
            self.text(1510, 208, "从右侧靠近" if side == 1 else "从左侧靠近", 55, MILK, b)
            self.text(1355, 321, "间隔（秒）", 34, DIM, b, "hei")
            self.text(1656, 321, "均速（米/秒）", 34, DIM, b, "hei")
            self.line(1244, 367, 1776, 367, DIM, b * 0.55)
            for i, delta in enumerate([0.5, 0.1, 0.01]):
                f = window(t, begin + 0.8 + i * 2.5, finish)
                self.text(1355, 433 + i * 91, str(delta), 56, MILK, f, "roman")
                self.text(1656, 433 + i * 91, str(10 - 5 * side * delta), 56, ICE, f, "roman")
            self.text(1510, 741, "→  10 米/秒", 61, GOLD, window(t, begin + 6.6, finish), "hei")

    def tangent(self, t):
        q = step(t, [(64, 1), (67, 2), (70, 2), (73, 3)])
        a = window(t, 52.88, 77.8, 0.7)
        x, y = position(q)
        self.slope_line(x, y, speed(q), a, 355)
        self.pearl(x, y, t, 13, ease(t, 52.88, 53.15) if t < 77.65 else 0)
        self.caption(t, 53.35, 58.25, "平均变化率的这个极限，就是这一点的导数。")
        self.caption(t, 58.25, 63.65, "割线逐渐贴近切线。导数就是切线的斜率。")
        self.caption(t, 63.65, 67.1, "越往上，切线越平，光珠升得越慢。")
        self.caption(t, 67.1, 70.48, "最高点，瞬时速度恰好为零。")
        self.caption(t, 70.48, 73.65, "切线向下倾斜，速度变成负数。")
        self.caption(t, 73.65, 78.14, "又是 15 米高。这一次，它正以每秒 10 米下落。")
        b = window(t, 53.3, 63.35)
        self.text(1510, 210, "导数", 94, GOLD, b)
        self.text(1510, 330, "瞬时变化率", 48, MILK, b)
        self.text(1266, 505, "h′(1) =", 49, MILK, b, "i")
        self.text(1413, 498, "lim", 47, MILK, b, "roman")
        self.text(1413, 553, "Δt → 0", 29, DIM, b, "i")
        self.text(1627, 460, "h(1 + Δt) − h(1)", 44, ICE, b, "i")
        self.line(1470, 506, 1784, 506, ICE, b, 2.4)
        self.text(1627, 547, "Δt", 45, ICE, b, "i")
        self.text(1510, 684, "= 10 米/秒", 65, GOLD, window(t, 55.3, 63.35), "hei")
        # Replay a family of secants against a fixed tangent.
        if 58 < t < 63.5:
            d = 1.43 * (1 - ease(t, 58.55, 62.4))
            u, v = position(1 + d)
            f = window(t, 58, 62.7, 0.7)
            reach = min(405, 215 * 245 / 27 / (10 - 5 * d))
            self.line(
                x - 180,
                y + (10 - 5 * d) * 180 * 27 / 245,
                x + reach,
                y - (10 - 5 * d) * reach * 27 / 245,
                MILK,
                f * 0.87,
                3,
            )
            self.dot(u, v, 12, MILK, f)
        b = window(t, 63.35, 78)
        self.line(x, y + 21, x, ORIGIN, GOLD, 0.6 * b)
        self.line(190, y, x - 21, y, GOLD, 0.6 * b)
        self.text(1515, 306, f"{q:.2f} 秒", 54, MILK, b, "hei")
        self.text(1515, 401, f"{height(q):.2f} 米", 54, GOLD, b, "hei")
        self.line(1280, 464, 1750, 464, DIM, 0.6 * b)
        self.text(1515, 543, "瞬时速度", 44, MILK, b)
        v = speed(q)
        s = "0" if abs(v) < 0.005 else f"{v:+.2f}".replace("-", "−")
        self.text(1515, 650, s + " 米/秒", 70, ICE, b, "hei")
        off = -65 if v >= 0 else 65
        self.arrow(x + off, y + 11 * v, x + off, y - 11 * v, b)

    def closing(self, t):
        q = 3
        if t < 80.35:
            # Undo the time axis. Both points now project to the same height.
            k = ease(t, 77.65, 80.3)

            def fold(u):
                x, y = position(u)
                return mix(x, 960, k), y

            self.curve(0, 4, fold, ease(t, 80.2, 78.65))
            for u in (1, 3):
                self.pearl(*fold(u), t, 13 + 4 * k, ease(t, 80.35, 80) if u == 1 else 1)
                self.arrow(
                    fold(u)[0] + (48 if u == 3 else -48),
                    389 + speed(u) * 9,
                    fold(u)[0] + (48 if u == 3 else -48),
                    389 - speed(u) * 9,
                    ease(t, 80.2, 79.3),
                )
        else:
            self.flight(t, q + clip(t - 81.25), ease(t, 82.53, 82.16), t > 81.25)
        self.text(960, 158, "高度相同，去向相反。", 69, MILK, window(t, 78, 82.13))
        age = t - 82.25
        if age >= 0:
            for i in range(136):
                theta = pi * 2 * i * 0.618
                v = 70 + 240 * sin(i * 31) ** 2
                xx = 960 + cos(theta) * v * age
                yy = ORIGIN - abs(sin(theta)) * v * age + 99 * age**2
                a = ease(age, 2.5, 0.22) * ease(yy, 851, 798)
                self.dot(xx, yy, 1.8 + i % 3, GOLD, a)
                if i % 3 == 1:
                    self.glow(xx, yy, 22, GOLD, a * 0.77)
            self.glow(960, ORIGIN, 290, GOLD, exp(-age * 3))
            f = window(t, 82.45, 87.97, 0.86)
            self.text(960, 277, "导 数", 120, GOLD, f)
            self.text(960, 438, "函数在一点的瞬时变化率", 59, MILK, window(t, 83.24, 87.97, 0.7))

    def render(self, t):
        self.night(t, window(t, 10, 79.8, 1.8))
        if t < 10.45:
            self.opening(t)
        if 10.3 <= t < 78.2:
            self.plot(t, window(t, 10.5, 78.1, 1.15))
        if t >= 77.65:
            self.closing(t)
        if t < 0.65 or t > 87.35:
            self.c.drawColor(sk.ColorSetA(INK, round(255 * (1 - window(t, -0.06, 88, 0.65)))))
