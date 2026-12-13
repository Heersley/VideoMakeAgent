"""Review a timed script, recorded draw calls, or a legacy sub(t, [...]) script."""
import argparse
import ast
import hashlib
import json
import math
from pathlib import Path


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def legacy_subtitles(source):
    """Read literals only. Never import a production script or evaluate expressions."""
    result = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "sub"):
            continue
        try:
            lines = ast.literal_eval(node.args[1])
            for start, end, text in lines:
                result.append(dict(start=start, end=end, text=text, kind="subtitle"))
        except (IndexError, TypeError, ValueError) as exc:
            raise ValueError(f"Unsupported subtitle declaration on line {node.lineno}") from exc
    return result


def validate(cues):
    if not isinstance(cues, list) or not cues:
        raise ValueError("Expected a nonempty array of timed text")
    result = []
    for index, cue in enumerate(cues):
        if not isinstance(cue, dict):
            raise ValueError(f"Invalid cue {index}")
        start, end = cue.get("start"), cue.get("end")
        text, kind = cue.get("text"), cue.get("kind", "subtitle")
        if not (all(type(t) in (float, int) and math.isfinite(t) for t in (start, end))
                and 0 <= start < end and isinstance(text, str) and text.strip()
                and kind in ("subtitle", "label", "narration")):
            raise ValueError(f"Invalid cue {index}")
        result.append(dict(start=start, end=end, kind=kind, text=text))
    return sorted(result, key=lambda c: c["start"])


def normalized(text):
    # Avoid NFKC collapsing e.g. superscripts into ordinary digits.
    return "".join(text.replace("％", "%").split()).rstrip("。.!?！？")


def assess(text, readings):
    wanted = normalized(text)
    return "matched" if wanted and any(normalized(t) == wanted for t in readings) else "review"


def verify(video, cues, region):
    import cv2
    from rapidocr import RapidOCR

    engine = RapidOCR(params={"Global.use_cls": False,
                              "EngineConfig.onnxruntime.intra_op_num_threads": 3})
    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened() or fps <= 0 or count <= 0:
            raise ValueError("Cannot determine video frame rate or length")
        for cue in cues:
            if cue["end"] > count/fps + 1e-6:
                raise ValueError("Cue outside this video version")
            if cue["kind"] == "narration":
                continue
            index = int((cue["start"] + cue["end"]) * fps / 2)
            if not cue["start"] <= index/fps < cue["end"]:
                continue
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = cap.read()
            if not ok or abs(cap.get(cv2.CAP_PROP_POS_FRAMES)-index-1) > 0.5:
                raise ValueError(f"Cannot read frame {index}")
            if region == "bottom" and cue["kind"] == "subtitle":
                frame = frame[frame.shape[0]*4//5:]
            output = engine(frame)
            readings = list(output.txts) if output.txts is not None else []
            cue.update(frame=index, second=round(index/fps, 4), ocr=readings,
                       status=assess(cue["text"], readings))
        return dict(fps=fps, frames=count, subtitle_region=region)
    finally:
        cap.release()


def report(source, video=None, region="full"):
    body = source.read_text(encoding="utf-8-sig")
    legacy = source.suffix.lower() == ".py"
    raw = legacy_subtitles(body) if legacy else json.loads(body)
    scope = "sub_literals" if legacy else "timeline"
    video_hash = sha256(video) if video else None
    if isinstance(raw, dict) and "script_sha256" in raw and "cues" in raw:
        scope = "draw_calls"
        if video and raw.get("video_sha256") != video_hash:
            raise ValueError("Video does not match this draw record")
        raw = raw["cues"]
    cues = [] if scope == "draw_calls" and raw == [] else validate(raw)
    for cue in cues:
        cue["status"] = "unchecked"
    data = dict(source_sha256=sha256(source), scope=scope, video_sha256=video_hash, cues=cues)
    if video:
        data["sample"] = verify(video, cues, region)
    return data


def markdown(data):
    lines = ["# 导演文字复核", "", f"来源 SHA-256　`{data['source_sha256']}`",
             f"成片 SHA-256　`{data['video_sha256'] or '未提供'}`", "",
             "每条画面文字最多核对一个时刻。未匹配须回看，不能推断缺失。旁白稿需另行回听。", ""]
    if data["scope"] == "sub_literals":
        lines.extend(["本次仅提取 sub() 中显式声明的字幕，其他文字未覆盖。", ""])
    kinds = {"subtitle": "字幕", "label": "标注", "narration": "旁白稿"}
    states = {"matched": "抽查匹配", "review": "需回看", "unchecked": "未核实"}
    for c in data["cues"]:
        lines.append(f"- {c['start']:.2f}–{c['end']:.2f} 秒 · {kinds[c['kind']]} · "
                     f"{states[c['status']]}　{c['text']}")
        if "ocr" in c:
            lines.append(f"  - {c['second']:.3f} 秒 · OCR　{' / '.join(c['ocr']) or '无识别结果'}")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--video", type=Path, help="Constant-frame-rate render for OCR spot checks")
    parser.add_argument("--region", choices=["full", "bottom"], default="full")
    parser.add_argument("--out", type=Path, required=True, help="New local directory")
    args = parser.parse_args()
    data = report(args.source, args.video, args.region)
    args.out.mkdir(parents=True)
    (args.out / "review.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    (args.out / "review.md").write_text(markdown(data), encoding="utf8")
    print({s: sum(c["status"] == s for c in data["cues"]) for s in ("matched", "review", "unchecked")})


if __name__ == "__main__":
    main()
