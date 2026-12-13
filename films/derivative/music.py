"""Original score in D, generated at 48 kHz without samples."""

import wave

import numpy as np
from scipy import signal

FS = 48000
TAU = 2 * np.pi


def compose(path, seconds, cut=0):
    rng = np.random.default_rng(110)
    size = seconds * FS
    stereo = np.zeros((size, 2), np.float32)

    def add(start, y, pan, level):
        m = round(start * FS)
        y = y[: size - m] * level
        stereo[m : m + len(y), 0] += y * np.sqrt(0.5 - pan * 0.47)
        stereo[m : m + len(y), 1] += y * np.sqrt(0.5 + pan * 0.47)

    def note(start, midi, v=1, pan=0, voice="silk"):
        f = 440 * 2 ** ((midi - 69) / 12)
        t = np.arange(FS * (7 if voice == "air" else 4), dtype=np.float32) / FS
        phase = TAU * f * t
        if voice == "air":
            env = np.sin(np.pi * t / 7) ** 1.8
            y = (
                np.sin(phase + 0.12 * np.sin(19 * t))
                + 0.52 * np.sin(phase * 1.0027)
                + 0.25 * np.sin(phase * 2)
            )
            y *= env * 0.35
        elif voice == "glass":
            y = (
                np.sin(phase) * np.exp(-1.4 * t)
                + 0.26 * np.sin(phase * 2.71) * np.exp(-3 * t)
                + 0.13 * np.sin(phase * 4.08) * np.exp(-6 * t)
            )
            y *= 0.65 * (1 - np.exp(-180 * t))
        else:
            y = np.zeros_like(t)
            for i, amp in enumerate([1, 0.46, 0.24, 0.115, 0.052, 0.036], 1):
                y += (
                    amp
                    * np.sin(phase * i * (1 + 0.00018 * i * i) + 0.1 * i * (1 - np.exp(-t * 34)))
                    * np.exp(-(1.22 + 0.7 * i) * t)
                )
            y *= 1 - np.exp(-t * 240)
        add(start, y, pan, v)

    # Bass, suspended harmony and widely spaced plucked strings.
    chords = [
        (38, 57, 64, 66),
        (35, 54, 62, 69),
        (31, 55, 59, 62),
        (33, 52, 59, 62),
        (35, 54, 57, 62),
        (31, 55, 62, 69),
        (38, 54, 57, 64),
        (33, 52, 57, 62),
        (35, 54, 62, 69),
        (31, 55, 59, 62),
        (33, 52, 57, 64),
        (38, 54, 57, 64),
        (31, 55, 62, 69),
        (35, 54, 62, 69),
        (33, 52, 59, 64),
        (38, 54, 57, 64),
    ]
    bars = [0, 5.8, 11, 16, 21, 26, 31, 35, 39.65, 44.3, 48.95, 53.6, 58.6, 63.6, 70.35, 76]
    for b, (start, (lo, a, c, d)) in enumerate(zip(bars, chords)):
        if cut and b == 10:
            continue
        if b >= 11:
            start -= cut
        for pitch, side in [(lo, 0), (a, -0.55), (c, 0.55)]:
            note(start, pitch, 0.47 if pitch != lo else 0.77, side, "air")
        note(start + 0.06, lo + 12, 0.55, -0.15)
        if b in (0, 1, 13):
            continue
        for i, pitch in enumerate([a, c, d, c + 12, d, a]):
            note(
                start + (0.58 + i * 0.58) * (0.88 if 7 <= b <= 10 else 1),
                pitch,
                [0.33, 0.27, 0.36, 0.22, 0.26, 0.24][i],
                0.35 * np.sin(i + b),
            )

    # Mirrored motif. Leave the vertex of the graph suspended.
    for start, seq in [
        (0.4, [74, 81, 78]),
        (5.8, [62, 69, 74, 78, 81, 78, 74, 69]),
        (16, [78, 74, 71]),
        (21.35, [69, 74, 76]),
        (26, [67, 71, 74, 81]),
        (30.85, [78, 76, 74]),
        (53.55, [74, 81, 86]),
        (58.7, [83, 81, 78, 76]),
        (63.9, [62, 69, 74, 78, 81]),
        (70.5, [81, 78, 74, 69, 62]),
        (77.7, [74, 81, 78]),
        (82.28, [62, 69, 74, 78]),
    ]:
        if start >= 53:
            start -= cut
        dt = 0.5 if start == 5.8 else 0.68
        for i, pitch in enumerate(seq):
            note(
                start + i * dt,
                pitch,
                0.64 if i == 0 else 0.47,
                0.37 * np.sin(i * 1.6),
                "glass" if pitch > 72 else "silk",
            )
    if cut:
        # Two voices and their stereo positions converge at the same moment.
        for i, time in enumerate([36.7, 39.6, 42.3, 45.85]):
            spread = 0.66 - i * 0.22
            note(time, [64, 69, 71, 74][i], 0.5, -spread, "glass")
            note(time, [83, 81, 78, 74][i], 0.5, spread, "glass")
    for start, seq in [] if cut else [(35, [69, 74, 78]), (44.3, [81, 78, 74])]:
        for i, pitch in enumerate(seq):
            note(start + 1.25 + i * 2.5, pitch, 0.63, 0.4 - i * 0.4, "glass")
    note(67.05 - cut, 86, 0.34, 0, "glass")
    note(81.05 - cut, 38, 0.88, 0, "air")
    note(82.45 - cut, 50, 0.8)
    note(84.55 - cut, 86, 0.5, 0, "glass")

    # Water, a brief breath at each toss, and a stereo diffuse tail.
    def noise(n, band):
        filt = signal.butter(2, band, fs=FS, btype="bandpass", output="sos")
        y = signal.sosfilt(filt, rng.normal(size=n))
        return y / y.std()

    for side in [-0.85, 0.85]:
        for start in range(0, seconds, 4):
            n = FS * 6
            y = noise(n, [310, 1740]) * np.hanning(n)
            add(start, y, side, 0.013 if 10 < start < 76 - cut else 0.038)
    for start in [5.72, 9.68, 11.94, 77.73 - cut, 82.22 - cut]:
        t = np.arange(2 * FS) / FS
        add(start, noise(len(t), [180, 1350]) * (1 - np.exp(-18 * t)) * np.exp(-3 * t), 0, 0.17)
    for ch in (0, 1):
        t = np.arange(3 * FS) / FS
        impulse = noise(len(t), [150, 4300]) * np.exp(-2.7 * t) * (t > 0.038)
        impulse *= 0.095 / np.linalg.norm(impulse)
        stereo[:, ch] += signal.oaconvolve(stereo[:, ch], impulse.astype("f"))[:size]
    stereo[-3 * FS :] *= np.linspace(1, 0, 3 * FS)[:, None]
    stereo = np.tanh(stereo * 0.65)
    stereo *= 0.86 / np.max(abs(stereo))
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, FS, 0, "NONE", "PCM"))
        out.writeframes(np.round(stereo * 32767).astype("<i2").tobytes())
