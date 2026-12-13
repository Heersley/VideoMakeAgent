"""The second cut keeps the original flight, model and final fold."""

from math import cos, hypot, pi, sin

from .film import Film, height, position, step
from .lake import DIM, GOLD, ICE, INK, MILK, ease, mix, sk, window

CORAL = 0xFFFFA08A
CUT = 5


class Revision(Film):
    def unfold(self, t):
        """Time samples persist through the hand-off from real space to the graph."""
        q = min(4, t - 5.8)
        spread = ease(t, 9.8, 14.35)

        def path(u):
            x, y = position(u)
            return mix(960, x, spread), y

        self.axes(t, ease(t, 13.35, 14.7))
        self.curve(0, q, path, ease(t, 9.62, 11.8))
        for j in range(33):
            u = j / 8
            if u > q:
                break
            x, y = path(u)
            a = ease(q - u, 0, 0.15) * ease(t, 16.55, 14.35)
            if j % 8 == 0:
                self.glow(x, y, 46, GOLD, 0.62 * a)
            self.dot(x, y, 7 if j % 4 == 0 else 3.8, MILK, 0.88 * a)
        if t <= 9.8:
            self.flight(t, q, 1)
        else:
            self.pearl(*path(4), t, 17 - 4 * spread, ease(t, 15.85, 14.6))
            self.pearl(*path(0), t, 13, ease(t, 10, 11) * ease(t, 15.85, 14.6))
        self.caption(t, 5.48, 10.22, "把一颗光珠竖直抛起。")
        self.caption(t, 10.44, 16.15, "把每一刻的光点，按时间向右铺开。")
        self.text(1538, 390, "一个简化的模型", 43, DIM, window(t, 12.25, 16))
        self.text(1538, 486, "忽略空气阻力", 49, MILK, window(t, 12.25, 16))
        if t >= 15.75:
            a = ease(t, 15.75, 16.35)
            for i in range(36):
                self.line(190 + i * 21, 389, 200 + i * 21, 389, GOLD, 0.9 * a, 2.8)
            self.pearl(925, 389, t, 13, a)
            self.pearl(435, 389, t, 13, ease(t, 15.8, 16.25))
            self.text(1538, 390, "只看高度", 57, MILK, ease(t, 16, 16.45))
            self.caption(t, 16.16, 21.45, "第 1 秒和第 3 秒，光珠都在 15 米高的地方。")

    def converge(self, t):
        # Exactly the same scale on both axes, so secant angles survive the zoom.
        fly = ease(t, 35, 36.7)
        join = ease(t, 44.4, 46.4)
        opacity = ease(t, 46, 44.5)
        x, y = mix(435, 960, fly), mix(389, 478, fly)
        delta = step(
            t,
            [
                (35, 1),
                (36.7, 0.5),
                (38.3, 0.5),
                (39.6, 0.1),
                (41, 0.1),
                (42.3, 0.01),
                (44.4, 0.01),
                (46, 0.00001),
            ],
        )
        z = max(1, min(60, 0.6 / delta))
        radius = mix(1810, 330, fly) * (1 - 0.93 * join)

        def lens(u):
            return x + 245 * z * (u - 1), y - 27 * z * (height(u) - 15)

        a = fly * opacity
        self.axes(t, ease(t, 35.56, 35))
        self.dot(x, y, radius, INK, 0.91 * a)
        self.dot(x, y, radius + 11, DIM, 0.65 * a, 1.6)
        self.dot(x, y, radius, GOLD, 0.81 * a, 2.7)
        for i in range(60):
            theta = i * pi / 30
            r = radius + (17 if i % 5 else 29)
            self.line(
                x + radius * cos(theta),
                y + radius * sin(theta),
                x + r * cos(theta),
                y + r * sin(theta),
                GOLD if i % 5 == 0 else DIM,
                0.65 * a,
                2,
            )
        self.c.save()
        self.c.clipPath(sk.Path().addCircle(x, y, radius), True)
        self.curve(0, 4, lens, opacity, 5 + 3 * fly)
        for side, color in [(-1, CORAL), (1, ICE)]:
            # Project each chord through the fixed point, with a short opposite extension.
            dx = side * delta * 245 * z
            dy = -side * delta * 27 * z * (10 - 5 * side * delta)
            length = hypot(dx, dy)
            dx, dy = dx / length, dy / length
            vis = opacity * (ease(t, 35.85, 36.8) if side < 0 else 1)
            reach = mix(355, 340, fly)
            tail = mix(355, 60, fly)
            self.line(
                x - tail * dx, y - tail * dy, x + reach * dx, y + reach * dy, color, 0.17 * vis, 18
            )
            self.line(
                x - tail * dx,
                y - tail * dy,
                x + reach * dx,
                y + reach * dy,
                color,
                vis,
                4.7 + 3 * fly,
            )
            u, v = lens(1 + side * delta)
            self.glow(u, v, 65, color, 0.58 * vis)
            self.dot(u, v, 17, color, vis)
            self.dot(u, v, 23, color, 0.65 * vis, 2)
        self.c.restore()
        self.pearl(x, y, t, 13 + 6 * fly, opacity)
        self.text(x - 155, y - 108, f"×{z:.1f}", 55, MILK, window(t, 36.35, 44.8), "roman")
        self.text(960, 78, f"时间间隔   {delta:.2f} 秒", 54, MILK, window(t, 36.45, 44.45), "hei")

        for side, color, heading in [(-1, CORAL, "前一段"), (1, ICE, "后一段")]:
            b = window(t, 36.35, 45.1, 0.6)
            cx = 960 + side * 624
            self.text(cx, 315, heading, 60, MILK, b)
            self.text(cx, 590, "米/秒", 44, DIM, b, "hei")
            # The point and readout travel inward together; never print a zero denominator.
            n = 10 - 5 * side * delta
            k = ease(t, 44.6, 46.22)
            px = mix(cx, 960, k)
            self.glow(px, 463, 227, color, 0.13 * fly * (1 - k))
            self.text(px, 463, f"{n:.2f}", 115, color, window(t, 36.35, 45.67, 0.48), "roman")
            self.dot(mix(cx, 960, k), 660 - 197 * k, 7 + 7 * k, color, b)
        self.caption(t, 35, 39.5, "在第 1 秒前后，各取一小段，比较平均速度。")
        self.caption(t, 39.5, 44.45, "间隔缩短，前一段的平均速度下降，后一段的上升。")
        self.caption(t, 44.45, 48.34, "两边的平均速度，趋向同一个数。")

    def definition(self, t):
        # Give the limit its own shot and keep the result in place across the transition.
        shift = ease(t, 47.1, 48.1)
        a = window(t, 45.5, 53.38, 0.6)
        self.glow(960, 463, 415, GOLD, 0.52 * window(t, 45.05, 47.55, 1.15))
        self.text(960, mix(463, 690, shift), "10 米/秒", round(mix(120, 84, shift)), GOLD, a)
        b = window(t, 48.02, 53.4, 0.65)
        self.text(960, 167, "导 数", 98, GOLD, b)
        self.text(530, 428, "h′(1) =", 84, MILK, b, "i")
        self.text(824, 406, "lim", 86, MILK, b, "roman")
        self.text(824, 505, "Δt → 0", 56, GOLD, b, "i")
        self.text(1240, 338, "h(1 + Δt) − h(1)", 72, ICE, b, "i")
        self.line(964, 426, 1516, 426, ICE, b, 4)
        self.text(1240, 511, "Δt", 77, ICE, b, "i")
        self.caption(t, 48.34, 53.35, "平均变化率的这个极限，就是这一点的导数。")

    def geometry(self, t):
        a = ease(t, 53.3, 54)
        self.axes(t, a)
        self.curve(0, 4, position, a)
        self.slope_line(435, 389, 10, a)
        d = 1.43 * (1 - ease(t, 54.1, 57.45))
        u, v = position(1 + d)
        f = window(t, 53.45, 57.7, 0.52)
        k = (10 - 5 * d) * 27 / 245
        reach = min(405, 215 / k)
        self.line(255, 389 + 180 * k, 435 + reach, 389 - reach * k, MILK, f, 4)
        self.dot(u, v, 13, MILK, f)
        self.pearl(435, 389, t, 13, a)
        b = window(t, 53.5, 58.36, 0.5)
        self.text(1515, 360, "切线的斜率", 61, MILK, b)
        self.text(1515, 488, "瞬时变化率", 66, ICE, b)
        self.text(1515, 628, "10 米/秒", 67, GOLD, b, "hei")
        self.caption(t, 53.35, 58.65, "割线逐渐贴近切线。导数就是切线的斜率。")

    def render(self, t):
        if t < 5.8 or 16.55 <= t < 35:
            return super().render(t)
        if t >= 58.35:
            return super().render(t + CUT)
        if t < 16.55:
            self.night(t, ease(t, 10, 13.65))
            self.unfold(t)
            return
        # Restore the lake while the axis labels recede.
        shade = 1 - 0.48 * window(t, 35, 54, 1.65)
        self.night(t + CUT * ease(t, 35, 54), shade)
        if t < 46.1:
            self.converge(t)
        elif t < 48.34:
            self.caption(t, 44.45, 48.34, "两边的平均速度，趋向同一个数。")
        if 45 <= t < 53.45:
            self.definition(t)
        if t > 53.3:
            self.geometry(t)
