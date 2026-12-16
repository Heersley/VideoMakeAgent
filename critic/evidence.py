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
MIME = {"audio": "audio/wav", "video": "video/mp4"}
SUFFIX = {"image": "jpg", "audio": "wav", "video": "mp4"}


def _media_key(part):
    kind = next((k for k, m in MIME.items() if part.get("mime_type") == m), None)
    prefix = f"vma:{kind}:"
    url = part.get("url", "")
    if (
        not kind
        or not url.startswith(prefix)
        or not re.fullmatch("[0-9a-f]{64}", url[len(prefix) :])
    ):
        raise ValueError("Invalid playback attachment")
    return kind, url[len(prefix) :]


class MediaStore:
    def __init__(self, root, *, sealed=None, readonly=False):
        self.root = Path(root) / "evidence"
        self.sealed = Path(sealed) / "evidence" if sealed else None
        self.readonly = readonly
        self._encoded = {}

    def _path(self, key, kind="image"):
        if kind not in SUFFIX or not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("Invalid evidence reference")
        name = key + "." + SUFFIX[kind]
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

    def verify(self, key, kind="image"):
        path = self._path(key, kind)
        if not path.is_file() or sha256(path) != key:
            raise ValueError("Evidence changed or unavailable")
        return path

    def encoded(self, key, kind):
        data = self._path(key, kind).read_bytes()
        if hashlib.sha256(data).hexdigest() != key:
            raise ValueError("Evidence changed")
        return base64.b64encode(data).decode("ascii")

    def url(self, key):
        return DATA + self.encoded(key, "image")

    def put(self, url):
        if url.startswith(REF):
            key = url[len(REF) :]
            if not re.fullmatch("[0-9a-f]{64}", key):
                raise ValueError("Invalid evidence reference")
            return key
        if not url.startswith(DATA):
            raise ValueError("Expected embedded JPEG")
        return self._put("image", url[len(DATA) :])

    def _put(self, kind, encoded):
        # Never keep an unbounded collection of the original data URLs in memory.
        fingerprint = kind, hashlib.sha256(encoded.encode("ascii")).digest()
        if fingerprint not in self._encoded:
            data = base64.b64decode(encoded, validate=True)
            key = hashlib.sha256(data).hexdigest()
            path = self._path(key, kind)
            if self.readonly or path.exists():
                self.verify(key, kind)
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
            elif isinstance(block, dict) and block.get("type") in MIME:
                kind = block["type"]
                if block["mime_type"] != MIME[kind]:
                    raise ValueError("Unexpected media type")
                key = self._put(kind, block["base64"])
                # LangChain ToolNode serializes audio/video lists as plain text.
                # Use typed file references in the graph and rehydrate the bytes
                # as actual audio/video blocks only at the provider boundary.
                block = {
                    "type": "file",
                    "mime_type": MIME[kind],
                    "url": f"vma:{kind}:{key}",
                    "extras": block["extras"],
                }
            elif isinstance(block, dict) and block.get("type") == "file":
                _media_key(block)
            saved.append(block)
        return saved

    def capture(self, fn):
        """Replace media bytes before they enter the graph's message history."""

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
        if (
            store
            and msg.type == "tool"
            and msg.name == "inspect_clip"
            and not isinstance(msg.content, list)
        ):
            raise ValueError("Expected structured clip evidence")
        parts, positions, media = [], [], []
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
            elif (
                part["type"] == "file"
                and store
                and msg.type == "tool"
                and msg.name == "inspect_clip"
            ):
                meta = part["extras"]
                kind, key = _media_key(part)
                media.append((len(parts), kind, key, meta["end"] - meta["start"]))
                parts.append("[媒体]")
            elif part["type"] == "tool_call" and msg.type == "ai":
                if not any(all(part[k] == c[k] for k in ("name", "id", "args")) for c in calls):
                    raise ValueError("Unmatched tool call")
            elif part["type"] != "reasoning" or msg.type != "ai":
                raise ValueError("Unsupported block")
        entry = {"role": msg.type, "content": parts or [""], "calls": calls, "name": msg.name}
        if store and positions:
            entry["image_positions"] = positions
        if media:
            entry["_media"] = media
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
        images, times, media = [], [], []
        if isinstance(message.content, list):
            for p in message.content:
                if isinstance(p, dict) and p["type"] == "image":
                    url = p["url"]
                    if not url.startswith(REF):
                        raise ValueError("Expected archived image")
                    images.append(url[len(REF) :])
                    times.append(p["extras"]["sample_seconds"])
                elif isinstance(p, dict) and p["type"] == "file":
                    kind, key = _media_key(p)
                    if (
                        call["name"] != "inspect_clip"
                        or kind == "audio"
                        and call["args"]["film"] != "A"
                    ):
                        raise ValueError("Playback source unavailable")
                    media.append({"type": kind, "sha256": key, "timing": p["extras"]})
        index.append(
            {
                "id": evidence_id(call),
                "tool": call["name"],
                "args": call["args"],
                "images": images,
                "sample_seconds": times,
                **({"media": media} if media else {}),
                "result_sha256": hashlib.sha256(payload.encode()).hexdigest(),
            }
        )
    return index


def verify_files(archive, index):
    keys = {("image", key) for row in index for key in row["images"]}
    keys.update((p["type"], p["sha256"]) for row in index for p in row.get("media", []))
    for kind, key in keys:
        archive.verify(key, kind)


def verify_manifest(folder, messages):
    index = json.loads((folder / "evidence.json").read_bytes())
    if index != manifest(messages):
        raise ValueError("Evidence index changed")
    verify_files(MediaStore(folder, readonly=True), index)
