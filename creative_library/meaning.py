"""Finds what says something similar in other words: 江面 also finds 白鹭飞过湖面.

A small model on this computer turns a text into 512 numbers, a vector. From very many pairs of sentences it has learnt to
let vectors point the same way when the texts mean something similar. So the smaller the angle, the nearer the meaning.
Each text gets its vector once. Vectors can be made again at any time, so they lie beside the model and are no part of the history.

Without the model or onnxruntime the library goes on finding words. README.md says how to install them.
"""

import re
import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path

FOLDER = "语义检索"  # in the library: bge-small-zh-v1.5 as model.onnx and vocab.txt, and the vectors
LONGEST = 512  # pieces of a text; the model reads no further
CHINESE = "\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f"
WORD = re.compile(rf"[{CHINESE}]|(?:(?![{CHINESE}])[^\W_])+|\S")


def missing(root):
    """What keeps this search from working here, or None."""
    if not all((Path(root) / FOLDER / name).is_file() for name in ("model.onnx", "vocab.txt")):
        return "还没有放入模型"
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return "这个 Python 里没有 onnxruntime"


def pieces(text, known):
    """Cuts a text the way the model learnt it: each Chinese character alone, other words into the longest pieces it knows."""
    found = ["[CLS]"]
    for word in WORD.findall(text.lower()):
        parts, rest = [], word
        while rest:
            mark = "##" if parts else ""
            size = next((n for n in range(len(rest), 0, -1) if mark + rest[:n] in known), None)
            if size is None:
                parts = ["[UNK]"]
                break
            parts.append(mark + rest[:size])
            rest = rest[size:]
        found += parts
    return [known[p] for p in [*found[: LONGEST - 1], "[SEP]"]]


@lru_cache(1)
def _model(folder):
    import numpy as np
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.log_severity_level = 3
    session = ort.InferenceSession(str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"])
    known = {piece: i for i, piece in enumerate((folder / "vocab.txt").read_text(encoding="utf-8").split("\n"))}  # some pieces are line breaks of other kinds

    def vectors(texts):
        rows, out = [pieces(t, known) for t in texts], [None] * len(texts)
        order = sorted(range(len(rows)), key=lambda i: len(rows[i]))  # texts of like length together, so little is filled up
        for part in (order[i : i + 32] for i in range(0, len(order), 32)):
            ids = np.zeros((len(part), len(rows[part[-1]])), np.int64)
            for line, i in zip(ids, part):
                line[: len(rows[i])] = rows[i]
            there = (np.arange(ids.shape[1]) < [[len(rows[i])] for i in part]).astype(np.int64)
            states = session.run(None, {"input_ids": ids, "attention_mask": there, "token_type_ids": np.zeros_like(ids)})[0]
            for i, vector in zip(part, states[:, 0]):  # the first place stands for the whole text
                out[i] = vector / np.linalg.norm(vector)
        return np.array(out, np.float32)

    return vectors


def _store(folder):
    return closing(sqlite3.connect(folder / "向量.sqlite", timeout=60))


@lru_cache(1)
def _kept(folder):
    """Every vector that was ever made, read once."""
    with _store(folder) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS vectors(text TEXT PRIMARY KEY, vector BLOB NOT NULL)")
        return dict(db.execute("SELECT text, vector FROM vectors"))


def nearest(root, query, items, text, count=10):
    """The items whose texts come nearest to the query in meaning, the nearest first; with None as the count, all of them. [] where it is not installed."""
    once = {}
    for item in items:
        once.setdefault(text(item), item)
    if not once or not query.strip() or missing(root):
        return []
    import numpy as np

    folder = Path(root).resolve() / FOLDER
    vectors, kept = _model(folder), _kept(folder)
    if new := [t for t in once if t not in kept]:
        made = {t: v.tobytes() for t, v in zip(new, vectors(new))}
        with _store(folder) as db, db:
            db.executemany("INSERT OR REPLACE INTO vectors VALUES (?, ?)", made.items())
        kept.update(made)
    table = np.array([np.frombuffer(kept[t], np.float32) for t in once])
    order = np.argsort(-(table @ vectors([query])[0]), kind="stable")[:count]
    return [list(once.values())[i] for i in order]
