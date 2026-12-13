"""Index both legacy cuts identically. Only images and requested matches leave the host."""
import argparse
import json
import secrets
from pathlib import Path

import cv2

from experiments.critic_001.prepare import CANDIDATES, digest, save


def movies(library):
    folder = library / "private"
    sources = json.loads((folder / "manifest.json").read_bytes())["sources"]
    paths = []
    for i, (_, expected) in enumerate(CANDIDATES):
        path = folder / f"{i}.mp4"
        if sources[i]["source_sha256"] != expected or digest(path) != sources[i]["sha256"]:
            raise ValueError("Candidate changed")
        paths.append(path)
    return paths


def sample(video, engine):
    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened() or fps <= 0 or count < fps:
            raise ValueError("Invalid clip")
        rows = []
        for n in range(int(count / fps)):
            index = int((n + 0.5) * fps)
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = cap.read()
            if not ok or abs(cap.get(cv2.CAP_PROP_POS_FRAMES) - index - 1) > 0.5:
                raise ValueError("Frame unavailable")
            scale = min(1, 960 / max(frame.shape[:2]))
            frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            texts = engine(frame).txts
            rows.append(dict(second=index/fps, lines=list(texts) if texts is not None else []))
        return dict(video_sha256=digest(video), samples=rows)
    finally:
        cap.release()


if __name__ == "__main__":
    from rapidocr import RapidOCR

    parser = argparse.ArgumentParser()
    parser.add_argument("library", type=Path)
    parser.add_argument("batch", type=Path)
    args = parser.parse_args()
    paths = movies(args.library)
    folder = args.batch / "private"
    folder.mkdir()
    mapping = dict(zip(("A", "B"), secrets.SystemRandom().sample(range(2), 2)))
    save(folder / "mapping.json", mapping)
    engine = RapidOCR(params={"Global.use_cls": False,
                              "EngineConfig.onnxruntime.intra_op_num_threads": 3})
    for label, index in mapping.items():
        data = sample(paths[index], engine)
        save(folder / f"{label}.json", data)
        print(label, len(data["samples"]), flush=True)
