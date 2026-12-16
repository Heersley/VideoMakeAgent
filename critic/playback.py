"""Bounded, timestamped playback of a host-bound clip. No model or network calls."""

import base64
import io
import math
import wave
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from typing import Literal

import av
import cv2
import numpy as np

RATE = 24000
MAX_SECONDS = 10
MAX_FRAMES = 60
MAX_VIDEO_FRAMES = 300
MAX_VIDEO_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class Playback:
    """Media the selected transport and model can actually receive."""

    audio: bool = False
    video: bool = False

    def __post_init__(self):
        if type(self.audio) is not bool or type(self.video) is not bool:
            raise ValueError("Invalid media capabilities")


class ClipError(ValueError):
    """Only host-authored messages from this exception are safe to show."""


def _text(text):
    return {"type": "text", "text": text}


def _block(kind, data, **extras):
    mime = {"audio": "audio/wav", "video": "video/mp4"}[kind]
    return {
        "type": kind,
        "mime_type": mime,
        "base64": base64.b64encode(data).decode("ascii"),
        "extras": extras,
    }


def _open(path):
    # A Path opens only the bound file. Disallow playlists and indirect URLs.
    return av.open(
        path, options={"format_whitelist": "mov,matroska,webm,avi", "protocol_whitelist": "file"}
    )


def _origin(container):
    video = container.streams.video[0]
    if video.start_time is None:
        raise ClipError("无法核对视频的时间起点，本次未提供片段。")
    return video.start_time * video.time_base


def _decode(container, stream, left, right):
    # Seek with pre-roll for inter-frame codecs. Filter by presentation timestamp
    # afterwards. Decoded pre-roll is never copied into a model input.
    if left > 1:
        container.seek(math.floor((left - 1) / stream.time_base), stream=stream, backward=True)
    previous = None
    for index, frame in enumerate(container.decode(stream)):
        if index > 8192 or frame.pts is None or frame.time_base is None:
            raise ClipError("无法核对片段时间或解码量过大，请缩短区间。")
        instant = frame.pts * frame.time_base
        if previous is not None and instant <= previous:
            raise ClipError("媒体时间戳异常，本次未提供片段。")
        if instant >= right:
            break
        previous = instant
        yield instant, frame


def _video_frames(path, start, end, fps, cap):
    frames = []
    with _open(path) as container:
        stream = container.streams.video[0]
        base = _origin(container)
        left, right = base + start, base + end
        next_sample = left
        for pts, frame in _decode(container, stream, left, right):
            if pts < next_sample:
                continue
            if len(frames) == cap:
                raise ClipError(f"本次最多 {cap} 帧，请缩短区间或降低 fps。未返回截断序列。")
            if fps:
                next_sample = left + (math.floor((pts - left) * fps) + 1) / fps
            factor = min(1, 640 / max(frame.width, frame.height))
            w, h = (max(2, int(n * factor) // 2 * 2) for n in (frame.width, frame.height))
            image = frame.reformat(width=w, height=h, format="bgr24").to_ndarray()
            frames.append((pts - base, image))
        if not frames:
            raise ClipError("此区间没有可用的画面时间戳。")
        return frames


def _mp4(frames, end):
    """Fresh video track only. Keep presentation times relative to the first shown frame."""
    out = io.BytesIO()
    origin = frames[0][0]
    tick = Fraction(1, 90000)
    times = [round((pts - origin) / tick) for pts, _ in frames] + [round((end - origin) / tick)]
    if any(b <= a for a, b in pairwise(times)):
        raise ClipError("视频时间间隔过短，无法可靠编码。")
    # Set the duration of every packet, including the last one. Otherwise the
    # muxer can hold the last frame for a full sampling period past the cut.
    durations = {a: b - a for a, b in pairwise(times)}
    rate = min(Fraction(240), len(frames) / (end - origin)).limit_denominator(10000)
    with av.open(out, "w", format="mp4") as container:
        stream = container.add_stream("libx264", rate=rate)
        stream.cctx.height, stream.cctx.width = frames[0][1].shape[:2]
        stream.cctx.pix_fmt = "yuv420p"
        stream.codec_context.thread_count = 1
        stream.codec_context.time_base = tick
        stream.cctx.options = {"preset": "veryfast", "crf": "22", "bf": "0"}

        def mux(packets):
            for packet in packets:
                if packet.pts not in durations or packet.time_base != tick:
                    raise ClipError("编码后的视频时间戳与原片不一致。")
                packet.duration = durations.pop(packet.pts)
                container.mux(packet)

        for pts, (_, image) in zip(times, frames):
            frame = av.VideoFrame.from_ndarray(image, format="bgr24")
            frame.time_base = tick
            frame.pts = pts
            mux(stream.encode(frame))
        mux(stream.encode(None))
        if durations:
            raise ClipError("编码后的视频缺帧。")
    data = out.getvalue()
    if len(data) > MAX_VIDEO_BYTES:
        raise ClipError("视频附件过大，请缩短区间。")
    return data


def _motion(path, start, end, fps, native, cap):
    frames = _video_frames(path, start, end, fps, cap)
    coverage = f"按 {float(fps):g} fps 选帧" if fps else "按原始时间戳逐帧解码"
    times = [float(t) for t, _ in frames]
    if native:
        data = _mp4(frames, end)
        return [
            _text(
                f"视频附件从原片 {times[0]:.6f} 秒起，{coverage}，共 {len(times)} 帧。此视频流无内嵌声音。"
            ),
            _block("video", data, start=float(start), end=float(end), sample_seconds=times),
        ]
    blocks = [_text(f"按时间顺序提供图像序列，{coverage}，共 {len(frames)} 帧。")]
    for instant, image in frames:
        ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if not ok:
            raise ClipError("画面编码失败。")
        url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
        blocks.extend(
            [
                _text(f"原片 {float(instant):.6f} 秒，片段内 +{float(instant - start):.6f} 秒"),
                {
                    "type": "image_url",
                    "image_url": {"url": url, "sample_seconds": [float(instant)]},
                },
            ]
        )
    return blocks


def _wav(pcm, source_rate, size):
    frame = av.AudioFrame.from_ndarray(pcm[None, :], format="s16", layout="mono")
    frame.sample_rate = source_rate
    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    converted = resampler.resample(frame) + resampler.resample(None)
    samples = b"".join(f.to_ndarray().astype("<i2", copy=False).tobytes() for f in converted)
    if abs(len(samples) // 2 - size) > math.ceil(RATE / source_rate) + 1:
        raise ClipError("无法核对音轨采样长度，请调整区间。")
    out = io.BytesIO()
    with wave.open(out, "wb") as wavefile:
        wavefile.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        wavefile.writeframes(samples[: 2 * size].ljust(2 * size, b"\0"))
    return out.getvalue()


def _sound(path, start, end):
    with _open(path) as container:
        if not container.streams.audio:
            return [_text("本片没有音轨，本次没有音频附件。")]
        stream = container.streams.audio[0]
        origin = _origin(container)
        left, right = origin + start, origin + end
        rate = stream.codec_context.sample_rate
        if not rate or not 8000 <= rate <= 192000:
            raise ClipError("无法按此采样率解码音轨。")
        # Align both boundaries to the same source grid. Rounding only the
        # duration can turn a fractional boundary into a spurious missing sample.
        grid = stream.start_time * stream.time_base if stream.start_time is not None else origin
        first_sample = math.ceil((left - grid) * rate)
        count = math.ceil((right - grid) * rate) - first_sample
        pcm = np.zeros(count, dtype=np.int16)
        present = np.zeros(count, dtype=bool)
        mixer = av.AudioResampler(format="s16", layout="mono", rate=rate)
        stop = right
        if stream.start_time is not None and stream.duration is not None:
            stop = min(stop, (stream.start_time + stream.duration) * stream.time_base)
        for pts, frame in _decode(container, stream, left, stop):
            if frame.sample_rate != rate:
                raise ClipError("音轨采样率发生变化，无法核对时间。")
            # Trim the original samples before resampling. Never mix audio
            # outside [left, stop) into a boundary via a resampling filter.
            first = max(0, math.ceil((left - pts) * rate))
            last = min(frame.samples, math.ceil((stop - pts) * rate))
            if last <= first:
                continue
            mixed = mixer.resample(frame)
            if len(mixed) != 1 or mixed[0].samples != frame.samples:
                raise ClipError("音轨时间对齐失败。")
            offset = round((pts - grid) * rate) + first - first_sample
            chunk = mixed[0].to_ndarray().reshape(-1)[first:last]
            n = min(len(chunk), count - offset)
            if offset < 0 or n <= 0:
                raise ClipError("音轨时间对齐失败。")
            pcm[offset : offset + n] = chunk[:n]
            present[offset : offset + n] = True
        if not present.any():
            return [_text("此区间没有音轨采样，本次没有音频附件。")]
        missing = int(count - present.sum())
        samples = math.ceil((end - start) * RATE)
        data = _wav(pcm, rate, samples)
        note = f"其中 {missing / rate:.6f} 秒无采样，按原时间位置补静音。" if missing else ""
        return [
            _text(f"第一条音轨，从原片 {float(start):.6f} 秒起，单声道 {RATE} Hz。{note}"),
            _block(
                "audio",
                data,
                start=float(start),
                end=float(end),
                sample_rate=RATE,
                samples=samples,
                stream_index=stream.index,
                source_rate=rate,
                missing_samples=missing,
            ),
        ]


def clip_tool(films, sample, playback, image_limit):
    """Expose only the modes the selected provider accepts under one inspect_clip name."""
    modes = (
        Literal["sample", "motion", "audio", "av"]
        if playback.audio
        else Literal["sample", "motion"]
    )
    cap = MAX_VIDEO_FRAMES if playback.video else min(MAX_FRAMES, image_limit)

    def inspect_clip(
        film: str, start: float, end: float, pages: int = 0, mode: modes = "sample", fps: float = 0
    ) -> list:
        if mode == "sample":
            if fps != 0:
                return [_text("指定 fps 时请使用动态模式。")]
            return sample(film, start, end, pages)
        if mode not in modes.__args__ or film not in films:
            return [_text("模式或作品编号不可用。")]
        if mode in ("audio", "av") and film != "A":
            return [_text("参考片仅授权画面。")]
        if (
            type(pages) is not int
            or pages
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end, fps))
            or not (0 <= start < end and 0 <= fps <= 120)
            or (mode == "audio" and fps)
        ):
            return [_text("请核对起止秒数、fps 和模式。pages 仅用于 sample。")]
        # The path and the expected hash come from the host, never from arguments.
        video = films[film].checked_video()
        from critic.screening import duration

        try:
            if end > duration(video) + 1e-9 or end - start > MAX_SECONDS + 1e-9:
                return [_text(f"请在片长内选择不超过 {MAX_SECONDS} 秒的区间。")]
            left, right, frequency = (Fraction(str(t)) for t in (start, end, fps))
            blocks = [_text(f"作品 {film}，区间 [{start:.6f}, {end:.6f}) 秒。")]
            if mode != "audio":
                blocks.extend(_motion(video, left, right, frequency, playback.video, cap))
            if mode in ("audio", "av"):
                blocks.extend(_sound(video, left, right))
            return blocks
        except ClipError as exc:
            return [_text(str(exc))]
        except (av.FFmpegError, ValueError, IndexError, OSError, cv2.error, OverflowError):
            return [_text("无法可靠解码此区间，本次未交付媒体。")]

    visual = "无声 MP4" if playback.video else "按时间戳排列的图像序列"
    sound = (
        "作品 A 还可用 audio 只听声音，av 同步取画面和声音。音轨存在时提供 WAV。"
        if playback.audio
        else "此通道只接收画面。"
    )
    inspect_clip.__doc__ = (
        "按作品编号和起止秒数取区间，不含终点。默认 sample 均匀抽六帧，pages=1 至 6 改看每页十二帧的概览。"
        f"motion 查看动态画面（{visual}）。{sound}动态画面和声音每次最多 {MAX_SECONDS} 秒。"
        f"动态画面 fps=0 逐帧，或指定每秒取帧数（最高 120），每次最多 {cap} 帧。"
    )
    return inspect_clip
