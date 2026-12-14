"""Host-only curation and immutable per-review copies. No access from model arguments."""

import hashlib
import json
import re
import secrets
from pathlib import Path

from creative_library.catalog import library, read_json, shot, text, work_key
from creative_library.media import excerpt, timing
from tools.text_review import sha256

# A public vocabulary keeps arbitrary author notes and source names out of blind search.
VOCABULARY = """
人物 场景 实物 建筑 自然 风景 植物 动物 水面 光影 剪影 轨迹 运动 旋转 摆动
平移 变形 投影 时间 时间轴 周期 节奏 节拍 循环 同步 叠加 对照 分屏 对称
留白 远景 全景 特写 局部 放大 缩放 推镜 拉镜 转场 淡入 淡出 视差 透视 分层
聚焦 静止 俯视 跟随 连续 渐变 高亮 光点 粒子 分支 汇合 分解 构图 色彩 冷色
暖色 单色 黑白 亮色 暗色 手绘 排版 文字 数字 标题 公式 字幕 标注 几何 图形
圆形 线条 曲线 波形 波动 角度 向量 三角函数 正弦 数学 物理 音乐 科普 叙事
动画 图表 比例 网格 仪表 坐标系 函数 概率 数据 抽象 二维 三维 空间 比较
声音 科学
"""
TAGS = frozenset(VOCABULARY.split())


def _tags(values):
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= 12
        or not all(isinstance(v, str) and v in TAGS for v in values)
    ):
        raise ValueError("Use 1 to 12 neutral labels from the tags command")
    return " ".join(sorted(set(values)))


def approve(db, shot_id, tags, evidence):
    row = shot(db, shot_id)
    if row["origin"] != "external" or row["visibility"] != "public":
        raise ValueError("Only public external references can be approved")
    db.execute(
        "INSERT INTO approvals(shot,tags,evidence) VALUES (?,?,?)",
        (shot_id, _tags(tags), text(evidence)),
    )


def revoke(db, shot_id):
    if db.execute("DELETE FROM approvals WHERE shot=?", (shot_id,)).rowcount != 1:
        raise ValueError("No approval for this shot")


def _key(work):
    return hashlib.sha256(work_key(work).encode()).hexdigest()


def freeze(root, trial, work, target):
    """Select the eligible collection as a whole, independently of the Director's searches."""
    key = work_key(work)
    with library(root) as db:
        db.execute("BEGIN")
        bound = db.execute("SELECT work FROM videos WHERE digest=?", (target,)).fetchone()
        if bound and bound["work"] != key:
            raise ValueError("Work ID differs from indexed target")
        allowed = list(
            db.execute(
                """
            SELECT shot,tags FROM approvals JOIN shots ON shot=shots.id JOIN videos USING(digest)
            WHERE visibility='public' AND origin='external' AND work<>? AND digest<>?
            """,
                (key, target),
            )
        )
        if not allowed:
            raise ValueError("No eligible references for this work")
        folder = trial / "references"
        folder.mkdir()
        entries = {}
        secrets.SystemRandom().shuffle(allowed)
        for item in allowed:
            row = shot(db, item["shot"])
            name = "R" + secrets.token_hex(4)
            clip = folder / f"{name}.mp4"
            excerpt(row["path"], row["first"], row["stop"], clip)
            if sha256(Path(row["path"])) != row["digest"]:
                raise ValueError("Reference changed while copying")
            entries[name] = {
                "tags": _tags(item["tags"].split()),
                "sha256": sha256(clip),
                "source": row["digest"],
                "work": _key(row["work"]),
                "first": row["first"],
                "stop": row["stop"],
            }
    data = {"target": target, "work": _key(key), "entries": entries}
    with (folder / "index.json").open("x", encoding="utf8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    return sha256(folder / "index.json")


def load_snapshot(trial, target, expected):
    """Verify the complete sealed reference set, without reopening the live database."""
    folder = trial / "references"
    if expected is None:
        if folder.exists():
            raise ValueError("Unexpected reference directory")
        return []
    index = folder / "index.json"
    if not index.is_file() or sha256(index) != expected:
        raise ValueError("Reference index changed")
    data = read_json(index)
    entries = data["entries"]
    if not entries or data["target"] != target:
        raise ValueError("Wrong reference snapshot")
    result = []
    for name, row in entries.items():
        if (
            not re.fullmatch(r"R[0-9a-f]{8}", name)
            or target in (row["source"], row["sha256"])
            or data["work"] == row["work"]
        ):
            raise ValueError("Invalid reference identity")
        clip = folder / f"{name}.mp4"
        if not clip.is_file() or sha256(clip) != row["sha256"]:
            raise ValueError("Reference media changed")
        fps, count = timing(clip)
        if count != row["stop"] - row["first"]:
            raise ValueError("Reference length changed")
        public = {"film": name, "tags": _tags(row["tags"].split()), "duration": count / fps}
        result.append((public, row["sha256"]))
    return result
