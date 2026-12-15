"""Content-addressed, batch-local evidence. A compact transcript remains lossless."""

import base64
import hashlib
import json
import re
from functools import wraps
from pathlib import Path

from langchain_core.messages import messages_to_dict

from critic.protocol import MANAGE
from tools.text_review import sha256

DATA = "data:image/jpeg;base64,"
REF = "vma:jpeg:"


class Images:
    def __init__(self, root, *, sealed=None, readonly=False):
        self.root = Path(root) / "evidence"
        self.sealed = Path(sealed) / "evidence" if sealed else None
        self.readonly = readonly
        self._encoded = {}

    def _path(self, key):
        if not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("Invalid evidence reference")
        name = key + ".jpg"
        for directory in (self.sealed, self.root):
            if directory is None:
                continue
            path = directory / name
            if (
                directory.is_symlink()
                or path.is_symlink()
                or path.resolve().parent != directory.parent.resolve() / directory.name
            ):
                raise ValueError("Evidence outside review")
            if path.is_file():
                return path
        return self.root / name

    def verify(self, key):
        path = self._path(key)
        if not path.is_file() or sha256(path) != key:
            raise ValueError("Evidence changed or unavailable")
        return path

    def url(self, key):
        data = self._path(key).read_bytes()
        if hashlib.sha256(data).hexdigest() != key:
            raise ValueError("Evidence changed")
        return DATA + base64.b64encode(data).decode("ascii")

    def put(self, url):
        if url.startswith(REF):
            key = url[len(REF) :]
            if not re.fullmatch("[0-9a-f]{64}", key):
                raise ValueError("Invalid evidence reference")
            return key
        if not url.startswith(DATA):
            raise ValueError("Expected embedded JPEG")
        # Never keep an unbounded collection of the original data URLs in memory.
        fingerprint = hashlib.sha256(url.encode("ascii")).digest()
        if fingerprint not in self._encoded:
            data = base64.b64decode(url[len(DATA) :], validate=True)
            key = hashlib.sha256(data).hexdigest()
            path = self._path(key)
            if self.readonly or path.exists():
                self.verify(key)
            else:
                self.root.mkdir(exist_ok=True)
                with path.open("xb") as f:
                    f.write(data)
            self._encoded[fingerprint] = key
        return self._encoded[fingerprint]

    def compact(self, blocks):
        if not isinstance(blocks, list):
            return blocks
        saved = []
        for block in blocks:
            if isinstance(block, dict) and block.get("type") == "image_url":
                img = block["image_url"]
                block = {
                    "type": "image",
                    "url": REF + self.put(img["url"]),
                    "extras": {"sample_seconds": img["sample_seconds"]},
                }
            saved.append(block)
        return saved

    def capture(self, fn):
        """Replace image bytes before they enter the graph's message history."""

        @wraps(fn)
        def invoke(*args, **kwargs):
            return self.compact(fn(*args, **kwargs))

        return invoke

    def serialize(self, messages):
        saved = messages_to_dict(messages)
        for entry in saved:
            entry["data"]["content"] = self.compact(entry["data"]["content"])
        return saved


def history_blocks(messages, store=None):
    """Use LangChain's portable block view. Only replay the selected fields."""
    history, images = [], []
    for msg in messages:
        parts, positions = [], []
        calls = getattr(msg, "tool_calls", [])
        for part in msg.content_blocks:
            if part["type"] == "text":
                parts.append(part["text"])
            elif part["type"] == "image":
                if part.get("mime_type") == "image/jpeg" and part.get("base64"):
                    url = DATA + part["base64"]
                elif store and part.get("url", "").startswith(REF):
                    url = part["url"]
                else:
                    raise ValueError("Expected embedded JPEG")
                positions.append(len(parts))
                images.append(store.put(url) if store else url)
                parts.append(f"[附图 {len(images)}]")
            elif part["type"] == "tool_call" and msg.type == "ai":
                if not any(all(part[k] == c[k] for k in ("name", "id", "args")) for c in calls):
                    raise ValueError("Unmatched tool call")
            elif part["type"] != "reasoning" or msg.type != "ai":
                raise ValueError("Unsupported block")
        entry = {"role": msg.type, "content": parts or [""], "calls": calls, "name": msg.name}
        if store and positions:
            entry["image_positions"] = positions
        if msg.type == "ai" and "communication" in msg.additional_kwargs:
            entry["communication"] = msg.additional_kwargs["communication"]
        history.append(entry)
    return history, images


def evidence_id(call):
    # Opaque occurrence ID, distinct even when two instants have identical pixels.
    return "E" + hashlib.sha256(call["id"].encode()).hexdigest()[:12]


def manifest(messages):
    """Record source, time arguments and exact image hashes without revealing them to a model."""
    index = []
    for i, message in enumerate(messages):
        if message.type != "tool":
            continue
        (call,) = messages[i - 1].tool_calls
        if call["id"] != message.tool_call_id or call["name"] != message.name:
            raise ValueError("Unmatched observation")
        if call["name"] == MANAGE:
            continue
        payload = json.dumps(message.content, ensure_ascii=False, sort_keys=True)
        images, times = [], []
        if isinstance(message.content, list):
            for p in message.content:
                if isinstance(p, dict) and p["type"] == "image":
                    url = p["url"]
                    if not url.startswith(REF):
                        raise ValueError("Expected archived image")
                    images.append(url[len(REF) :])
                    times.append(p["extras"]["sample_seconds"])
        index.append(
            {
                "id": evidence_id(call),
                "tool": call["name"],
                "args": call["args"],
                "images": images,
                "sample_seconds": times,
                "result_sha256": hashlib.sha256(payload.encode()).hexdigest(),
            }
        )
    return index


def verify_manifest(folder, messages):
    index = json.loads((folder / "evidence.json").read_bytes())
    if index != manifest(messages):
        raise ValueError("Evidence index changed")
    archive = Images(folder, readonly=True)
    for key in {key for row in index for key in row["images"]}:
        archive.verify(key)
