"""How a film sounds, for a Director who cannot hear: one description for every half minute, with what can be measured.

    python tools/listen.py Film/12.23/样片_V1/sound.wav                   # all of it
    python tools/listen.py .local/tmp/draft.wav 1:10-2:40 --piece 15     # part of it, in shorter pieces

Runs through gpu_run in the container. On Windows the same command decodes locally and sends the samples to WSL2.
Agents start with the tool listen_audio in tools/mcp_server.py: it measures at once, without the card, and says how to go on.
The model is ACE-Step Captioner, kept in .local/gpu/听音 and used offline. It names instruments, mood, build-up, noise and
distortion well. It misses birds and water behind music, says nothing about speed, and calls many things cinematic or melancholic.
It cannot hear a gap or how loud something is, so those are measured. It says what it hears, never whether it is good.
"""
import argparse
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.locate import PROJECT, media_tool

KIT = PROJECT / ".local/gpu/听音"
RATE, PORT = 16000, 18080
NEED = 5000                                                          # MiB of the card: twenty layers, the part that hears, and what they work with
PROMPT = "*Task* Describe this audio in detail"                      # the words it was trained with; it answers nothing else


def seconds(text):
    return sum(float(p) * 60 ** i for i, p in enumerate(reversed(text.split(":"))))


def clock(t):
    return f"{int(t // 60)}:{t % 60:04.1f}".removesuffix(".0")


def sound(path, start=0, stop=None):
    """What can be heard between two times, in mono. Only that part of the file is read."""
    part = ["-ss", str(start), *(["-t", str(stop - start)] if stop else [])]
    done = subprocess.run([media_tool("ffmpeg"), "-v", "error", *part, "-i", str(path), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"], stdin=subprocess.DEVNULL, capture_output=True)
    if done.returncode or not done.stdout: raise ValueError(f"There is no sound to read in {path}: {done.stderr.decode('utf-8', 'replace').strip()[-300:] or 'nothing at that time'}")
    return np.frombuffer(done.stdout, "<i2").astype(np.float32) / 32768


def pieces(x, start, length):
    """The sound in stretches of so many seconds, as (from, to, samples). A rest of under 3 s goes with the stretch before it."""
    cuts = list(range(0, len(x), int(length * RATE))); cuts = cuts[:-1] if len(cuts) > 1 and len(x) - cuts[-1] < 3 * RATE else cuts
    return [(start + a / RATE, start + b / RATE, x[a:b]) for a, b in zip(cuts, cuts[1:] + [len(x)])]


def measured(x, start=0.0, quiet=-60.0, least=0.5):
    """Loudness and peak in dB, and every stretch without sound."""
    level = lambda v: 20 * np.log10(max(float(v), 1e-6))
    step = RATE // 20; power = np.sqrt((x[: len(x) // step * step].reshape(-1, step) ** 2).mean(1) + 1e-14); still = np.r_[False, 20 * np.log10(power) < quiet, False]
    edges = np.flatnonzero(np.diff(still.astype(int))); gaps = [(start + a / 20, start + b / 20) for a, b in zip(edges[::2], edges[1::2]) if (b - a) / 20 >= least]
    return {"loudness": round(level(np.sqrt((x ** 2).mean())), 1), "peak": round(level(np.abs(x).max()), 1), "gaps": gaps}


def facts(start, stop, x):
    """What was measured, in one line."""
    m = measured(x, start); gaps = "，无声 " + "、".join(f"{clock(p)}–{clock(q)}" for p, q in m["gaps"]) if m["gaps"] else ""
    return f"{clock(start)}–{clock(stop)}　响度 {m['loudness']} dB，峰值 {m['peak']} dB{gaps}"


def describe(x):
    held = io.BytesIO()
    with wave.open(held, "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", None)); w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    body = {"messages": [{"role": "user", "content": [{"type": "input_audio", "input_audio": {"data": base64.b64encode(held.getvalue()).decode(), "format": "wav"}}, {"type": "text", "text": PROMPT}]}],
            "max_tokens": 400, "temperature": 0, "top_k": 1, "seed": 4242, "cache_prompt": False}
    request = urllib.request.Request(f"http://127.0.0.1:{PORT}/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(request, timeout=300))["choices"][0]["message"]["content"].strip()


def room():
    """Say so before the start when the card is too full. A model that runs out of memory half way does not just stop, it crashes."""
    try: free = int(subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=20).stdout.split()[0])
    except (OSError, IndexError, ValueError, subprocess.TimeoutExpired): return
    if free < NEED: raise SystemExit(f"The card has {free} MiB free and the model needs about {NEED}. Something else is using it: try again later.")


def no_dump():
    """If it crashes all the same, no crash file. WSL keeps one of several GB each time on the Windows system disk; four of them filled it and Docker stopped.
    The kernel hands a crash to WSL whatever the limit is, except for a limit of exactly 1."""
    import resource; resource.setrlimit(resource.RLIMIT_CORE, (1, 1))


def serve(log):
    """The model in a server of its own; it takes a minute or two to load."""
    server = subprocess.Popen([str(KIT / "bin/llama-server"), "-m", str(KIT / "models/acestep-captioner-Q4_K_M.gguf"), "--mmproj", str(KIT / "models/acestep-captioner-mmproj-Q8_0.gguf"),
                               "-ngl", "20", "-c", "3072", "-np", "1", "--no-mmap", "-t", "4", "--host", "127.0.0.1", "--port", str(PORT)],
                              stdout=log, stderr=subprocess.STDOUT, env=dict(os.environ, LD_LIBRARY_PATH=str(KIT / "bin")), start_new_session=True, preexec_fn=no_dump)
    for _ in range(600):
        if server.poll() is not None: break
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=2); return server
        except OSError: time.sleep(1)
    server.kill(); log.seek(0); raise SystemExit("The model did not start:\n" + log.read()[-2000:])


def in_wsl(x, span, piece):
    """Only the samples cross into WSL. A filename or drive letter never needs translating."""
    cmd = ["wsl.exe", "--exec", "python3", "-B", "tools/listen.py", "-", *([span] if span else []),
           "--piece", str(piece)]
    return subprocess.run(cmd, cwd=PROJECT, input=x.astype("<f4", copy=False).tobytes()).returncode


def main():
    command = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    command.add_argument("file", type=Path); command.add_argument("span", nargs="?", help="1:10-2:40"); command.add_argument("--piece", type=float, default=30, help="seconds, at most 60")
    args = command.parse_args()
    if not 3 <= args.piece <= 60: command.error("a piece is 3 to 60 seconds long")
    start, stop = (seconds(p) for p in args.span.replace("–", "-").split("-")) if args.span else (0, None)
    if str(args.file) == "-":
        # Windows already decoded this span. Keep the original offset for the timestamps.
        x = np.frombuffer(sys.stdin.buffer.read(), dtype="<f4")
        if not len(x): command.error("No audio samples on stdin")
    else:
        try: x = sound(args.file, start, stop)
        except ValueError as error: raise SystemExit(str(error)) from None
    if os.name == "nt":
        if not (KIT / "bin/llama-server").is_file():
            command.error("The Linux captioner is not installed in .local/gpu/听音")
        raise SystemExit(in_wsl(x, args.span, args.piece))
    room()
    with tempfile.TemporaryFile("w+", encoding="utf-8") as log:
        server = serve(log)
        try:
            for s, e, part in pieces(x, start, args.piece): print(f"{facts(s, e, part)}\n{describe(part)}\n", flush=True)
        finally:
            server.kill(); server.wait()


if __name__ == "__main__":
    main()
