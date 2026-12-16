"""Three seconds of generated motion and tones. No credentials, network or model needed."""

import argparse
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

from tools.render_text import RenderText

FPS = 24
RATE = 48000


def tones():
    pcm = np.zeros(RATE * 3, dtype="<i2")
    for start, hz in [(0.5, 440), (1.75, 880)]:
        t = np.arange(RATE // 4) / RATE
        wave = (
            np.sin(2 * np.pi * hz * t) * np.minimum(1, t / 0.005) * np.minimum(1, (0.25 - t) / 0.02)
        )
        offset = int(start * RATE)
        pcm[offset : offset + len(t)] = np.rint(13000 * wave).astype("<i2")
    return pcm


def picture(i):
    time = i / FPS
    image = np.full((216, 384, 3), (32, 23, 15), dtype=np.uint8)
    cv2.line(image, (38, 108), (346, 108), (77, 59, 49), 2, cv2.LINE_AA)
    for x in (38, 346):
        cv2.circle(image, (x, 108), 4, (167, 139, 106), -1, cv2.LINE_AA)
    position = (round(192 - 154 * np.cos(2 * np.pi * time / 3)), 108)
    color = (232, 206, 56) if time < 1.5 else (52, 164, 251)
    cv2.circle(image, position, 17, color, -1, cv2.LINE_AA)
    if 0.5 <= time < 0.75:
        cv2.circle(image, position, 21 + int(55 * (time - 0.5)), (245, 245, 245), 2, cv2.LINE_AA)
    return image


def render(folder, *, sound=True, delay=0, lossless=False):
    """The PCM variant allows sample-accurate checks of cuts and delayed track starts."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    video = folder / ("clip.mov" if lossless else "clip.mp4")
    drawn = folder / "drawn.json"
    log = RenderText(fps=FPS)
    with av.open(video, "w") as container:
        container.metadata["title"] = "HOST_ONLY_CALIBRATION"
        visual = container.add_stream("libx264", rate=FPS)
        visual.cctx.width, visual.cctx.height = 384, 216
        visual.cctx.pix_fmt = "yuv420p"
        visual.cctx.options = {"crf": "17", "preset": "veryfast"}
        if sound:
            audio = container.add_stream("pcm_s16le" if lossless else "aac", rate=RATE)
            audio.cctx.layout = "mono"
            pcm = tones()
        for i in range(FPS * 3):
            log.frame(i)
            image = av.VideoFrame.from_ndarray(picture(i), format="bgr24")
            image.pts = i
            image.time_base = Fraction(1, FPS)
            for packet in visual.encode(image):
                container.mux(packet)
            if sound:
                first = i * RATE // FPS
                samples = pcm[first : first + RATE // FPS]
                frame = av.AudioFrame.from_ndarray(samples[None, :], format="s16", layout="mono")
                frame.pts = first + round(delay * RATE)
                frame.time_base = Fraction(1, RATE)
                frame.sample_rate = RATE
                for packet in audio.encode(frame):
                    container.mux(packet)
        for packet in visual.encode(None):
            container.mux(packet)
        if sound:
            for packet in audio.encode(None):
                container.mux(packet)
    log.save(drawn, video=video)
    return video, drawn


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    for output in render(args.folder):
        print(output)
