"""Render a film in parallel chunks. Each path draws frames in its own process and feeds its own FFmpeg;
the chunks are then joined without encoding them again.

A film's render.py hands its Film class over:

    import argparse
    from tools import render as chunked
    from .scenes import Film
    from .timeline import DURATION

    SIZES = {"preview": (1280, 720, 30, 20), "master": (2560, 1440, 60, 18)}   # width, height, fps, CRF

    def sound(folder):            # writes the whole sound track into the new folder and returns its path
        ...

    if __name__ == "__main__":
        parser = argparse.ArgumentParser()
        chunked.add_arguments(parser, SIZES, default="master")
        chunked.run(parser.parse_args(), Film, duration=DURATION, name="title", sizes=SIZES, sound=sound)

    python -m films.title.render Film/12.21/片名_V1 --estimate   # times a few samples, writes no film
    python -m films.title.render Film/12.21/片名_V1              # interrupted? the same command goes on
    python -m films.title.render Film/12.22/片名_V2 --keep-old --redo 120 150

The film: `Film(trace, width)` is built once in each path's process. Before frame n the path calls
`trace.frame(n)`, then `render(n / fps)` returns that frame, height x width pixels in `pix_fmt` (BGRA unless
the film says otherwise), as bytes, a memoryview or a numpy array. Text drawn with `trace.draw` ends up in
drawn.json as with RenderText. Where the settings say `"plain_zero": true`, a font with a dot inside its 0
stops the render, see tools/fonts.py.

Resources: one path starts. Once its memory and CPU use are known, more start while memory and cores allow,
leaving a reserve of free memory, and one stops after its chunk when free memory runs low. A path sends one
frame to its encoder while it draws the next.

On a graphics card: a film that draws on one, for instance through CuPy, is rendered by the same command
inside the container of the gpu-compute plugin. Hand over `encoder=nvenc` so that the card encodes as well, pass
--jobs 4 for the container's four cores and a --work folder inside the project. A cancelled job leaves lock.json
behind in that folder.

Records: chunks wait in the work folder, by default .local/render/<name>/<width>x<height>p<fps>/. status.json
there lists the finished ones in film order, each a playable MP4 without sound. A chunk is used again only if
the film's code, every .py file in its package, is unchanged; --keep-old uses older chunks too and --redo draws
a span again. Assets are not part of that check. Delete the folder when the film is final, or pass --clean.
"""

import ctypes
import hashlib
import json
import multiprocessing as mp
import os
import platform
import queue
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version as package_version
from multiprocessing.connection import wait
from pathlib import Path

from tools.fonts import refuse_dotted
from tools.locate import PROJECT, SETTINGS, media_tool
from tools.render_text import RenderText

PIXEL = {"bgra": 4, "rgba": 4, "argb": 4, "abgr": 4, "bgr0": 4, "rgb0": 4, "bgr24": 3, "rgb24": 3, "gray": 1}
GB = 2**30

# A path's memory and CPU use count as known after WARM_FRAMES frames and WARM_SECONDS seconds, or after WARM_LIMIT.
WARM_FRAMES, WARM_SECONDS, WARM_LIMIT = 24, 5.0, 90.0
MARGIN = 1.05        # a path may still outgrow the largest footprint seen so far by this much
RESERVE = 0.75 * GB  # free memory left for everything else; at least a tenth of the machine's
COOLDOWN = 60.0      # after a path stopped for memory or ended, wait this long before adding one
REPORT = 60.0        # print progress at least this often


def _say(*args):
    print(*args, flush=True)


def ffmpeg():
    return media_tool("ffmpeg")


def x264(fps, crf, *, preset="fast", threads=2, lookahead=12):
    """The films' usual H.264 settings. Every path runs its own encoder, so a few threads each are enough."""
    return ["-c:v", "libx264", "-preset", preset, "-threads:v", str(threads), "-x264-params", f"rc-lookahead={lookahead}",
            "-pix_fmt", "yuv420p", "-crf", str(crf), "-g", str(fps * 2), "-colorspace", "bt709",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-vf", "scale=out_color_matrix=bt709"]


def nvenc(fps, crf):
    """The same by the encoder of an NVIDIA card, for films drawn on one: twice as fast as x264 on four cores and no worse to look at
    (SSIM 0.991 against 0.989 on 72 frames of a film at 2560x1440), but the file is twice as large."""
    return ["-c:v", "h264_nvenc", "-profile:v", "high", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(crf + 4), "-b:v", "0", "-spatial-aq", "1", "-bf", "2",
            "-pix_fmt", "yuv420p", "-g", str(fps * 2), "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-vf", "scale=out_color_matrix=bt709"]


# -- the machine ------------------------------------------------------------------------------------------


def cores():
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:
        return os.cpu_count() or 1


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
        (name, ctypes.c_ulonglong) for name in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                                                "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]


class _Counters(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong)] + [
        (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                             "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                                             "PagefileUsage", "PeakPagefileUsage")]


def _windows(pid):
    """(working set bytes, CPU seconds, still running) of a process on Windows."""
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
    k32.GetProcessTimes.argtypes = [ctypes.c_void_p] * 5
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = k32.OpenProcess(0x1000 | 0x0010, False, pid)  # query limited information, read memory
    if not handle:
        return 0, 0.0, False
    try:
        counters = _Counters()
        counters.cb = ctypes.sizeof(counters)
        held = counters.WorkingSetSize if k32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb) else 0
        times = [ctypes.c_ulonglong() for _ in range(4)]
        spent = (times[2].value + times[3].value) / 1e7 if k32.GetProcessTimes(handle, *map(ctypes.byref, times)) else 0.0
        code = ctypes.c_ulong()
        running = bool(k32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        return held, spent, running
    finally:
        k32.CloseHandle(handle)


def memory():
    """(free, total) bytes that new processes may use, or (None, None) where the system does not say."""
    try:
        if sys.platform.startswith("linux"):
            info = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
            free, total = (int(info[key].split()[0]) * 1024 for key in ("MemAvailable", "MemTotal"))
            return _cgroup(free, total)
        if os.name == "nt":
            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.ullAvailPhys, status.ullTotalPhys
    except (OSError, ValueError, KeyError):
        pass
    return None, None


def _cgroup(free, total):
    """A cgroup limit, such as systemd-run -p MemoryMax=..., bounds what is free as well."""
    root = Path("/sys/fs/cgroup")
    for line in Path("/proc/self/cgroup").read_text().splitlines():
        if not line.startswith("0::"):
            continue
        group = root / line[3:].strip().lstrip("/")
        while group != root and root in group.parents:
            limit = group / "memory.max"
            text = limit.read_text().strip() if limit.exists() else "max"
            if text != "max":
                stat = dict(entry.split() for entry in (group / "memory.stat").read_text().splitlines())
                used = int((group / "memory.current").read_text()) - int(stat.get("inactive_file", 0))
                free, total = min(free, int(text) - used), min(total, int(text))
            group = group.parent
    return free, total


def footprint(pid):
    """Memory a process holds in bytes: its proportional set size on Linux, its working set on Windows; 0 if unknown."""
    if not pid:
        return 0
    if sys.platform.startswith("linux"):
        for name, key in (("smaps_rollup", "Pss:"), ("status", "VmRSS:")):
            try:
                for line in Path(f"/proc/{pid}/{name}").read_text().splitlines():
                    if line.startswith(key):
                        return int(line.split()[1]) * 1024
            except (OSError, ValueError):
                pass
        return 0
    if os.name == "nt":
        try:
            return _windows(pid)[0]
        except (OSError, AttributeError):
            return 0
    return 0


def cpu_seconds(pid):
    """CPU time a running process has used, or 0.0 where it cannot be read."""
    if sys.platform.startswith("linux"):
        try:
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
        except (OSError, ValueError, IndexError):
            return 0.0
    if os.name == "nt":
        try:
            return _windows(pid)[1]
        except (OSError, AttributeError):
            return 0.0
    return 0.0


def _alive(pid):
    if sys.platform.startswith("linux"):
        return Path(f"/proc/{pid}").exists()
    if os.name == "nt":
        try:
            return _windows(pid)[2]
        except (OSError, AttributeError):
            return True
    return True


def room_for_another(free, reserve, held, expected):
    """Whether one more path fits: each running path may still grow to `expected`, and `reserve` stays free."""
    return free - sum(max(0, expected - h) for h in held) - expected >= reserve


def paths_for_cores(count, per_path):
    """Paths that keep `count` cores busy without crowding them, when each keeps `per_path` busy."""
    return max(1, int(count / max(per_path, 0.25) + 0.3)) if per_path else count


def paths_for_memory(free, reserve, expected):
    return max(1, int((free - reserve) // expected)) if expected else 1


# -- one path ---------------------------------------------------------------------------------------------


class Recorder:
    """RenderText inside a path: the same checks, frames in any order, draws kept for the film's record."""

    def __init__(self):
        self.index, self.draws = -1, []

    def frame(self, index):
        self.index = index
        return []

    def draw(self, paint, text, *, kind="label"):
        if self.index < 0 or kind not in ("subtitle", "label") or not isinstance(text, str):
            raise ValueError("Expected a frame and visual text")
        if text.strip() and paint(text) is not False:
            self.draws.append((self.index, kind, text))


def _spent(own):
    """CPU seconds this path has used: its own threads and its encoders."""
    total = time.process_time()
    if os.name != "nt":
        import resource

        usage = resource.getrusage(resource.RUSAGE_CHILDREN)  # encoders that have finished
        total += usage.ru_utime + usage.ru_stime
    encoder = own.get("encoder")
    if encoder is not None and encoder.poll() is None:
        total += cpu_seconds(encoder.pid)
    return total


def _lane(conn, film, spec):
    """One path: builds the film once, then draws each chunk it is sent until it is told to stop."""
    own = {"encoder": None}

    def leave(*_):
        raise SystemExit(1)

    if os.name != "nt":
        signal.signal(signal.SIGTERM, leave)
    try:
        if SETTINGS.get("plain_zero"):
            refuse_dotted()
        trace = Recorder()
        made = film(trace, spec["width"])
        conn.send(("ready",))
        while True:
            try:
                message = conn.recv()
            except EOFError:
                return
            if message[0] != "chunk":
                return
            conn.send(("done", _chunk(conn, made, trace, message[1], spec, own)))
    except (SystemExit, KeyboardInterrupt):
        pass
    except BaseException:
        try:
            conn.send(("error", traceback.format_exc()))
        except OSError:
            pass
    finally:
        if os.name != "nt":
            signal.signal(signal.SIGTERM, signal.SIG_IGN)  # finish cleaning up; the process ends right after
        encoder = own["encoder"]
        if encoder is not None and encoder.poll() is None:
            encoder.kill()
            encoder.wait()


def _chunk(conn, made, trace, job, spec, own):
    """Draw frames [first, last) into job["path"], or into nothing when there is no path (an estimate)."""
    first, last, path = job["first"], job["last"], job["path"]
    width, height, fps, size = spec["width"], spec["height"], spec["fps"], spec["frame_bytes"]
    part = Path(f"{path}.part") if path else None
    command = [spec["ffmpeg"], "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", spec["pix_fmt"], "-s", f"{width}x{height}",
               "-r", str(fps), "-i", "pipe:0", *spec["encoder"], "-an", *(["-f", "mp4", str(part)] if part else ["-f", "null", "-"])]
    trace.draws = []
    with tempfile.TemporaryFile() as errors:
        encoder = own["encoder"] = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors,
                                                    start_new_session=os.name != "nt")
        try:
            conn.send(("encoder", encoder.pid))
            frames, broken = queue.Queue(maxsize=1), []

            def send():
                try:
                    while (data := frames.get()) is not None:
                        encoder.stdin.write(data)
                except OSError as error:  # the encoder stopped; keep taking frames so that drawing never waits for it
                    broken.append(error)
                    while frames.get() is not None:
                        pass

            sender = threading.Thread(target=send, daemon=True)
            sender.start()
            parent = mp.parent_process()
            start = beat = time.perf_counter()
            drawing = waiting = first_frame = 0.0
            try:
                for n in range(first, last):
                    trace.frame(n)
                    a = time.perf_counter()
                    image = made.render(n / fps)
                    b = time.perf_counter()
                    data = memoryview(image).tobytes()  # a copy: films often draw the next frame into the same buffer
                    if len(data) != size:
                        raise ValueError(f"render({n / fps:g}) returned {len(data)} bytes; "
                                         f"a {width}x{height} {spec['pix_fmt']} frame has {size}")
                    frames.put(data)
                    c = time.perf_counter()
                    drawing, waiting = drawing + b - a, waiting + c - b
                    if n == first:
                        first_frame = c - a
                    if broken:
                        break
                    if c - beat >= 1.0:
                        beat = c
                        if parent is not None and not parent.is_alive():
                            raise SystemExit(1)
                        conn.send(("beat", n + 1 - first, _spent(own)))
            finally:
                frames.put(None)
                sender.join()
            try:
                encoder.stdin.close()
            except OSError:
                pass
            code = encoder.wait()
            if code or broken:
                errors.seek(0)
                said = errors.read().decode("utf-8", "replace").strip()
                raise RuntimeError(f"FFmpeg stopped on frames {first}-{last} (exit code {code}): {said[-800:]}")
        except BaseException:
            if encoder.poll() is None:
                encoder.kill()
                encoder.wait()
            if part:
                part.unlink(missing_ok=True)
            raise
    own["encoder"] = None
    if part:
        os.replace(part, path)
    return {"first": first, "last": last, "seconds": time.perf_counter() - start, "first_frame": first_frame,
            "drawing": drawing, "waiting": waiting, "draws": trace.draws, "cpu": _spent(own),
            "bytes": Path(path).stat().st_size if path else 0}


# -- all paths --------------------------------------------------------------------------------------------


@dataclass
class _Lane:
    process: object
    conn: object
    job: dict = None
    ready: bool = False
    encoder: int = 0
    frames: int = 0       # frames sent in its current chunk
    drawn: int = 0        # frames in its finished chunks
    held: int = 0         # memory it holds now, with its encoder
    peak: int = 0
    origin: tuple = None  # (time, CPU seconds) at its first progress report
    warm: bool = False
    leaving: bool = False
    dropped: bool = False  # stopped mid-chunk for lack of memory


def _gb(n):
    return f"{n / GB:.1f} GB" if n >= GB else f"{n / 2**20:.0f} MB"


def _paths(n):
    return f"{n} path" if n == 1 else f"{n} paths"


def _duration(seconds):
    if seconds is None:
        return "an unknown time"
    seconds = round(seconds)
    if seconds < 90:
        return f"{seconds} s"
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 90 else f"{minutes // 60} h {minutes % 60} min"


class _Run:
    """Draws a list of chunks on as many paths as memory and cores allow."""

    def __init__(self, film, spec, jobs, *, limit, say, finished, progress):
        self.film, self.spec, self.limit, self.say = film, spec, limit, say
        self.finished, self.progress = finished, progress
        self.context = mp.get_context("spawn")
        self.todo, self.lanes, self.failures, self.endings = deque(jobs), [], {}, 0
        self.total = sum(j["last"] - j["first"] for j in jobs)
        self.free, size = memory()
        self.reserve = max(RESERVE, size / 10) if size else RESERVE
        self.cores, self.per_path, self.expected = cores(), None, 0
        self.quiet_until, self.measured, self.done_frames, self.most = 0.0, 0.0, 0, 0
        self.start = self.reported = time.perf_counter()
        self.history = deque([(self.start, 0)])

    def launch(self):
        here, there = self.context.Pipe()
        process = self.context.Process(target=_lane, args=(there, self.film, self.spec), daemon=True)
        process.start()
        there.close()
        self.lanes.append(_Lane(process, here))
        self.most = max(self.most, sum(not lane.leaving for lane in self.lanes))

    def give(self, lane):
        lane.job = self.todo.popleft() if self.todo and not lane.leaving else None
        lane.frames, lane.encoder = 0, 0
        if lane.job is None:
            lane.leaving = True
        try:
            lane.conn.send(("chunk", lane.job) if lane.job else ("stop",))
        except OSError:
            pass  # it has just ended; its sentinel says so next

    def heard(self, lane, now, cpu):
        if lane.origin is None:
            lane.origin = (now, cpu)
        elapsed = now - lane.origin[0]
        if not lane.warm and ((lane.drawn + lane.frames >= WARM_FRAMES and elapsed >= WARM_SECONDS) or elapsed >= WARM_LIMIT):
            lane.warm = True
            self.expected = max(self.expected, lane.peak)
            if self.per_path is None and elapsed > 0.5:
                self.per_path = (cpu - lane.origin[1]) / elapsed  # measured on the first path, before others crowd it

    def receive(self, lane, message, now):
        kind = message[0]
        if kind == "ready":
            lane.ready = True
            self.give(lane)
        elif kind == "encoder":
            lane.encoder = message[1]
        elif kind == "beat":
            lane.frames = message[1]
            self.heard(lane, now, message[2])
        elif kind == "done":
            stats = message[1]
            count = stats["last"] - stats["first"]
            lane.drawn, lane.frames, lane.encoder = lane.drawn + count, 0, 0
            self.done_frames += count
            self.heard(lane, now, stats["cpu"])
            self.failures.pop((stats["first"], stats["last"]), None)
            self.finished(lane.job, stats)
            self.report(now, chunk=True)
            self.give(lane)
        elif kind == "error":
            raise RuntimeError(f"A path stopped with an error:\n{message[1]}")

    def ended(self, lane, now):
        self.lanes.remove(lane)
        if lane.dropped and lane.job is not None:
            self.todo.appendleft(lane.job)
        if lane.dropped or (lane.job is None and lane.leaving):
            return
        code = lane.process.exitcode
        why = ", probably out of memory" if code == -9 else ""
        self.endings += 1
        self.quiet_until = now + COOLDOWN
        if lane.job is not None:
            key = (lane.job["first"], lane.job["last"])
            self.failures[key] = self.failures.get(key, 0) + 1
            if self.failures[key] >= 2:
                raise RuntimeError(f"Two paths ended while drawing frames {key[0]}-{key[1]} (exit code {code}{why})")
            self.todo.appendleft(lane.job)
            self.say(f"a path ended while drawing frames {key[0]}-{key[1]} (exit code {code}{why}); they go back in the queue")
        else:
            self.say(f"a path ended before drawing (exit code {code}{why})")
        if self.endings >= 4:
            raise RuntimeError(f"Paths keep ending (last exit code {code}{why})")

    def measure(self):
        for lane in self.lanes:
            lane.held = footprint(lane.process.pid) + footprint(lane.encoder)
            lane.peak = max(lane.peak, lane.held)
            if lane.warm:
                self.expected = max(self.expected, lane.peak)
        self.free = memory()[0]

    def balance(self, now):
        running = [lane for lane in self.lanes if not lane.leaving]
        waiting = sum(not lane.ready for lane in running)  # started, not yet asking for work
        blind = self.free is None or (not self.expected and any(lane.warm for lane in running))
        need = self.expected * MARGIN
        if not blind and self.free < self.reserve / 4 and len(running) > 1:
            lane = running[-1]
            lane.leaving = lane.dropped = True
            lane.process.terminate()
            self.quiet_until = now + COOLDOWN
            self.say(f"only {_gb(self.free)} free: one path stops now, and its chunk goes back in the queue")
            return
        if not blind:
            # what would be left if every path grew to the largest footprint seen so far
            projected = self.free - sum(max(0, need - lane.held) for lane in running)
            if min(self.free, projected) < self.reserve / 2:
                if len(running) > 1 and not any(lane.leaving and lane.job for lane in self.lanes):
                    running[-1].leaving = True
                    self.quiet_until = now + COOLDOWN
                    self.say(f"{_gb(self.free)} free, and a path may grow to {_gb(need)}: one path stops after its chunk")
                return
        if now < self.quiet_until or len(self.todo) <= waiting:
            return
        by_cores = paths_for_cores(self.cores, self.per_path)
        if blind:  # memory cannot be read here: stay with what was asked for, or two paths
            if len(running) < min(self.limit or 2, by_cores):
                self.launch()
            return
        if not self.expected:
            return  # the first path has not yet shown how much it needs
        cap, added = min(self.limit or by_cores, by_cores), 0
        while (len(running) + added < cap and len(self.todo) > waiting + added
               and room_for_another(self.free, self.reserve, [lane.held for lane in running] + [0] * added, need)):
            self.launch()
            added += 1
        if added:
            per = f" and {self.per_path:.1f} cores" if self.per_path else ""
            self.say(f"{_paths(len(running) + added)}: each holds about {_gb(self.expected)}{per}; {_gb(self.free)} free")

    def report(self, now, chunk=False):
        drawn = self.done_frames + sum(lane.frames for lane in self.lanes)
        self.history.append((now, drawn))
        while len(self.history) > 2 and now - self.history[1][0] >= 120:
            self.history.popleft()
        then, before = self.history[0]
        rate = (drawn - before) / (now - then) if now - then >= 5 and drawn > before else None
        left = (self.total - drawn) / rate if rate else None
        paths = sum(not lane.leaving for lane in self.lanes)
        self.progress(dict(frames=drawn, total=self.total, paths=paths, rate=rate, left=left))
        if now - self.reported >= (15 if chunk else REPORT):
            self.reported = now
            speed = f", {rate:.1f} frames/s, about {_duration(left)} left" if rate else ""
            self.say(f"{100 * drawn / self.total:.0f}% of {self.total} frames, {_paths(paths)}{speed}")

    def __call__(self):
        previous = None
        if os.name != "nt" and threading.current_thread() is threading.main_thread():
            def leave(*_):
                raise SystemExit(143)
            previous = signal.signal(signal.SIGTERM, leave)  # so that the paths are stopped too
        self.launch()
        try:
            while self.todo or any(lane.job for lane in self.lanes):
                if not any(not lane.leaving for lane in self.lanes):
                    self.launch()
                ready = wait([lane.conn for lane in self.lanes] + [lane.process.sentinel for lane in self.lanes], timeout=1.0)
                now = time.perf_counter()
                for lane in list(self.lanes):
                    if lane.conn in ready or lane.process.sentinel in ready:
                        while True:
                            try:
                                if not lane.conn.poll():
                                    break
                                message = lane.conn.recv()
                            except (EOFError, BrokenPipeError):
                                # Windows can report a closed pipe at poll(). The sentinel handles unfinished work.
                                break
                            self.receive(lane, message, now)
                    if lane.process.sentinel in ready:
                        lane.process.join()
                        self.ended(lane, now)
                if now - self.measured >= 0.5:
                    self.measured = now
                    self.measure()
                    self.balance(now)
                if now - self.reported >= REPORT:
                    self.report(now)
        finally:
            for lane in self.lanes:  # paths told to stop end by themselves; the others are stopped
                if lane.process.is_alive() and not (lane.leaving and lane.job is None):
                    lane.process.terminate()
            deadline = time.monotonic() + 10
            for lane in self.lanes:
                lane.process.join(max(0.1, deadline - time.monotonic()))
                if lane.process.is_alive():
                    lane.process.kill()
                    lane.process.join()
            if previous is not None:
                signal.signal(signal.SIGTERM, previous)
        by_cores = paths_for_cores(self.cores, self.per_path)
        free = memory()[0]
        if self.expected and free is not None:
            fit = min(paths_for_memory(free, self.reserve, self.expected * MARGIN), by_cores)
        else:
            fit = min(2, by_cores)
        return dict(paths=self.most, memory=self.expected, cores=self.per_path, fit=min(fit, self.limit or fit),
                    seconds=time.perf_counter() - self.start)


# -- a film -----------------------------------------------------------------------------------------------


def code_version(film):
    """Fingerprint of the film's code: every .py file in the package that defines `film`."""
    folder = Path(sys.modules[film.__module__].__file__).resolve().parent
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*.py")):
        if "__pycache__" not in path.parts:
            digest.update(path.relative_to(folder).as_posix().encode() + b"\0")
            digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()[:16]


def chunk_spans(first, last, step):
    """Chunks on a grid from frame 0, so that a span and the whole film share their middle chunks."""
    edges = sorted({first, last, *range((first // step + 1) * step, last, step)})
    return list(zip(edges, edges[1:]))


def _spec(width, height, fps, pix_fmt, encoder):
    if pix_fmt not in PIXEL:
        raise ValueError(f"Unknown pixel format {pix_fmt}; use one of {', '.join(PIXEL)}")
    return dict(width=width, height=height, fps=fps, pix_fmt=pix_fmt, encoder=list(encoder), ffmpeg=ffmpeg(),
                frame_bytes=width * height * PIXEL[pix_fmt])


def _frames(duration, fps, span):
    a, b = span or (0.0, duration)
    first, last = max(0, round(a * fps)), min(round(duration * fps), round(b * fps))
    if first >= last:
        raise ValueError(f"Nothing to render between {a} s and {b} s")
    return first, last


def environment():
    packages = {}
    for name in ("numpy", "scipy", "skia-python", "opencv-python", "opencv-python-headless", "soundfile"):
        try:
            packages[name] = package_version(name)
        except PackageNotFoundError:
            pass
    try:
        codec = subprocess.run([ffmpeg(), "-version"], capture_output=True, text=True, check=True).stdout.splitlines()[0]
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError("Install FFmpeg or set FFMPEG_BIN to its directory.") from error
    return {"platform": platform.system(), "arch": platform.machine(), "python": platform.python_version(),
            "packages": packages, "ffmpeg": codec}


def check_folder(folder, name):
    """Every version gets a folder of its own; a render never writes over another."""
    taken = [n for n in (f"{name}.mp4", "drawn.json", "render.json") if (Path(folder) / n).exists()]
    if taken:
        raise FileExistsError(f"{folder} already holds {', '.join(taken)}; give each version a new folder")


def _lock(work):
    lock = work / "lock.json"
    try:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            held = json.loads(lock.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            held = {}
        if held.get("host") == platform.node() and held.get("pid") and not _alive(held["pid"]):
            lock.unlink(missing_ok=True)  # left by a render that is gone
            return _lock(work)
        raise RuntimeError(f"{work} is in use by another render (process {held.get('pid')} on {held.get('host')}); "
                           f"if that render is gone, delete {lock}") from None
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "host": platform.node(), "started": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
    return lock


def _write_json(path, data):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _record(work, name, params):
    """A finished chunk's record, or None when it is missing, unfinished or was drawn with other settings."""
    try:
        record = json.loads((work / f"{name}.json").read_text(encoding="utf-8"))
        complete = (work / f"{name}.mp4").stat().st_size == record["bytes"]
    except (OSError, ValueError, KeyError):
        return None
    return record if complete and record.get("params") == params else None


def render(film, folder, *, duration, width, height, fps, name, crf=18, encoder=None, pix_fmt="bgra", sound=None,
           audio=("-c:a", "aac", "-b:a", "256k"), span=None, chunk_seconds=4.0, work=None, jobs=None, keep_old=False,
           redo=(), clean=False, info=None, say=None):
    """Render `film` into folder/<name>.mp4 with drawn.json and render.json. `sound` is the whole film's WAV."""
    say = say or _say
    folder = Path(folder)
    check_folder(folder, name)
    facts = environment()
    spec = _spec(width, height, fps, pix_fmt, encoder or x264(fps, crf))
    first, last = _frames(duration, fps, span)
    work = Path(work) if work else PROJECT / ".local" / "render" / name / f"{width}x{height}p{fps}"
    work.mkdir(parents=True, exist_ok=True)
    lock = _lock(work)
    try:
        version = code_version(film)
        params = {key: spec[key] for key in ("width", "height", "fps", "pix_fmt", "encoder")}
        bounds = {f"{i:06d}-{j:06d}": (i, j) for i, j in chunk_spans(first, last, max(1, round(chunk_seconds * fps)))}
        chunks = list(bounds)
        records, todo, older, stale = {}, [], [], 0
        for c in chunks:
            i, j = bounds[c]
            record = _record(work, c, params)
            again = any(i < r1 * fps and r0 * fps < j for r0, r1 in redo)
            if record is not None and record["code"] != version and not keep_old and not again:
                stale += 1
            if record is None or again or (record["code"] != version and not keep_old):
                todo.append(c)
                continue
            records[c] = record
            if record["code"] != version:
                older.append(c)
        say(f"{len(chunks)} chunks: {len(records)} drawn before" + (f" ({len(older)} by older code)" if older else "")
            + f", {len(todo)} to draw" + (f" ({stale} because the code changed; --keep-old would use them)" if stale else ""))

        def status(state=None):
            ready = [{"file": f"{c}.mp4", "from": bounds[c][0] / fps, "to": bounds[c][1] / fps} for c in chunks if c in records]
            data = dict(film=name, size=f"{width}x{height}p{fps}", chunks=len(chunks), ready=ready,
                        updated=time.strftime("%Y-%m-%d %H:%M:%S"))
            if state:
                data.update(paths=state["paths"], frames_per_second=state["rate"] and round(state["rate"], 2),
                            seconds_left=state["left"] and round(state["left"]))
            try:
                _write_json(work / "status.json", data)
            except OSError:
                pass  # only a convenience for whoever looks in while the render runs

        def finished(job, stats):
            c = Path(job["path"]).stem
            records[c] = dict(code=version, params=params, bytes=stats["bytes"], draws=stats["draws"],
                              stats={k: round(stats[k], 3) for k in ("seconds", "first_frame", "drawing", "waiting")})
            _write_json(work / f"{c}.json", records[c])

        status()
        run = dict(paths=0, seconds=0.0)
        if todo:
            jobs_ = [dict(first=bounds[c][0], last=bounds[c][1], path=str(work / f"{c}.mp4")) for c in todo]
            run = _Run(film, spec, jobs_, limit=jobs, say=say, finished=finished, progress=status)()
        status()

        folder.mkdir(parents=True, exist_ok=True)
        listing = work / "list.txt"
        listing.write_text("".join(f"file '{c}.mp4'\n" for c in chunks), encoding="utf-8")
        video, part = folder / f"{name}.mp4", folder / f"{name}.mp4.part"
        command = [ffmpeg(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing)]
        if sound:
            command += ["-ss", f"{first / fps:.6f}", "-i", str(sound), "-map", "0:v", "-map", "1:a", *audio]
        command += ["-c:v", "copy", "-movflags", "+faststart", "-t", f"{(last - first) / fps:.6f}", "-f", "mp4", str(part)]
        subprocess.run(command, check=True, stdin=subprocess.DEVNULL)
        os.replace(part, video)
        listing.unlink()

        trace, by_frame = RenderText(fps=fps), {}
        for c in chunks:
            for n, kind, text in records[c]["draws"]:
                by_frame.setdefault(n - first, []).append((kind, text))
        for n in range(last - first):
            trace.frame(n)
            for kind, text in by_frame.get(n, ()):
                trace.draw(lambda s: None, text, kind=kind)
        drawn = folder / "drawn.json"
        trace.save(drawn, video=video)  # hashes the finished film, the only time that is done

        hashes = {video.name: json.loads(drawn.read_text(encoding="utf-8"))["video_sha256"]}
        facts.update(info or {})
        facts.update(width=width, height=height, fps=fps, frames=last - first, seconds=(last - first) / fps,
                     span=[first / fps, last / fps], encoder=spec["encoder"], code=version,
                     chunks=dict(seconds=chunk_seconds, count=len(chunks), drawn=len(todo), older_code=older),
                     paths=run["paths"], render_seconds=round(run["seconds"]), sha256=hashes)
        (folder / "render.json").write_text(json.dumps(facts, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        if clean:
            for c in chunks:
                (work / f"{c}.mp4").unlink(missing_ok=True)
                (work / f"{c}.json").unlink(missing_ok=True)
            (work / "status.json").unlink(missing_ok=True)
        else:
            kept = sum(p.stat().st_size for p in work.glob("*.mp4"))
            say(f"chunks kept in {work} ({_gb(kept)}); delete them when the film is final")
        done = (f"drawn in {_duration(run['seconds'])} on up to {_paths(run['paths'])}" if todo
                else "every chunk was drawn before")
        say(f"{video}: {last - first} frames, {(last - first) / fps:.1f} s, {done}")
        return dict(video=video, drawn=len(todo), reused=len(chunks) - len(todo), older_code=older, **run)
    finally:
        lock.unlink(missing_ok=True)
        if clean:
            try:
                work.rmdir()
            except OSError:
                pass


def estimate(film, *, duration, width, height, fps, crf=18, encoder=None, pix_fmt="bgra", span=None,
             chunk_seconds=4.0, jobs=None, samples=8, sample_seconds=0.5, say=None):
    """Time short samples spread over the film the way a render draws them, and estimate the whole render.
    Writes nothing. The first sample has the machine to itself; later ones share it as a render would."""
    say = say or _say
    spec = _spec(width, height, fps, pix_fmt, encoder or x264(fps, crf))
    environment()
    first, last = _frames(duration, fps, span)
    length = max(2, min(round(sample_seconds * fps), last - first))
    starts = sorted({first + round((last - first - length) * (k + 0.5) / samples) for k in range(samples)})
    results = []
    run = _Run(film, spec, [dict(first=s, last=s + length, path=None) for s in starts], limit=jobs, say=say,
               finished=lambda job, stats: results.append(stats), progress=lambda state: None)()
    steady = [(r["seconds"] - r["first_frame"]) / (r["last"] - r["first"] - 1) for r in results]
    per_frame = statistics.mean(steady[1:] or steady)
    overhead = max(0.0, statistics.mean(r["first_frame"] for r in results) - statistics.mean(steady))
    frames, count = last - first, len(chunk_spans(first, last, max(1, round(chunk_seconds * fps))))
    paths = max(1, run["fit"])
    slowest = sorted(zip(steady, (r["first"] / fps for r in results)), reverse=True)[:3]
    return dict(frames=frames, fps=fps, chunks=count, paths=paths, memory_per_path=run["memory"], cores_per_path=run["cores"],
                seconds_per_frame=dict(min=min(steady), median=statistics.median(steady), max=max(steady)),
                slowest=[round(t, 2) for _, t in slowest],
                drawing_share=sum(r["drawing"] for r in results) / sum(r["seconds"] for r in results),
                seconds=(frames * per_frame + count * overhead) / paths,
                samples=[dict(at=round(r["first"] / fps, 2), seconds_per_frame=round(s, 4), first_frame=round(r["first_frame"], 3))
                         for r, s in sorted(zip(results, steady), key=lambda pair: pair[0]["first"])])


def describe(guess):
    """The estimate in a few lines."""
    spf = guess["seconds_per_frame"]
    held = f"about {_gb(guess['memory_per_path'])}" if guess["memory_per_path"] else "an unknown amount of memory"
    busy = f" and keeps {guess['cores_per_path']:.1f} cores busy" if guess["cores_per_path"] else ""
    return "\n".join([
        f"{guess['frames']} frames at {guess['fps']} fps in {guess['chunks']} chunks",
        f"  one path takes {spf['min']:.3f}-{spf['max']:.3f} s a frame (median {spf['median']:.3f}); "
        f"slowest near {', '.join(f'{t:g} s' for t in guess['slowest'])}",
        f"  drawing is {100 * guess['drawing_share']:.0f}% of a path's time; the rest is copying frames and waiting for the encoder",
        f"  a path holds {held}{busy}; {_paths(guess['paths'])} fit now",
        f"  about {_duration(guess['seconds'])} on {_paths(guess['paths'])} (rough; a render prints its own estimate as it goes)",
    ])


def add_arguments(parser, sizes, default=None):
    parser.add_argument("out", type=Path, help="a new folder for this version, such as Film/12.21/片名_V1")
    parser.add_argument("--size", choices=list(sizes), default=default or list(sizes)[-1])
    parser.add_argument("--span", type=float, nargs=2, metavar=("FROM", "TO"), help="render only this part, in seconds")
    parser.add_argument("--jobs", type=int, help="at most this many paths; by default as many as memory and cores allow")
    parser.add_argument("--work", type=Path, help="folder for the chunks (default .local/render/<name>/<size>)")
    parser.add_argument("--keep-old", action="store_true", help="use chunks drawn by an older version of the film's code")
    parser.add_argument("--redo", type=float, nargs=2, action="append", default=[], metavar=("FROM", "TO"),
                        help="draw the chunks in this span again (may be given more than once)")
    parser.add_argument("--clean", action="store_true", help="delete this render's chunks once the film is put together")
    parser.add_argument("--silent", action="store_true", help="leave out the sound track")
    parser.add_argument("--estimate", action="store_true", help="time a few samples and estimate the render; writes no film")


def run(args, film, *, duration, name, sizes, sound=None, info=None, encoder=None, pix_fmt="bgra", chunk_seconds=4.0):
    """Do what add_arguments' options ask. `sound(folder)` writes the WAV and returns its path, `info()` adds
    facts to render.json, `encoder(fps, crf)` returns FFmpeg's video options."""
    width, height, fps, crf = sizes[args.size]
    common = dict(duration=duration, width=width, height=height, fps=fps, crf=crf, span=args.span, jobs=args.jobs,
                  encoder=encoder(fps, crf) if encoder else None, pix_fmt=pix_fmt, chunk_seconds=chunk_seconds)
    if args.estimate:
        _say(describe(estimate(film, **common)))
        return None
    check_folder(args.out, name)
    track = None
    if sound is not None and not args.silent:
        args.out.mkdir(parents=True, exist_ok=True)
        track = Path(sound(args.out))
    return render(film, args.out, name=name, sound=track, work=args.work, keep_old=args.keep_old,
                  redo=[tuple(r) for r in args.redo], clean=args.clean, info=info() if info else None, **common)
