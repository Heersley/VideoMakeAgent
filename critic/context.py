"""Deterministic working view over immutable observations and Critic decisions."""

import json
import os
from dataclasses import dataclass

from critic.evidence import evidence_id
from critic.protocol import ACTION_NAMES, DEFAULT_ACTION_BUDGET, MANAGE


class CapacityError(ValueError):
    """There is no way to show the new observation while respecting retained ones."""


def is_edit(call):
    return call["name"] == MANAGE and call["args"].get("operation") != "restore"


@dataclass(frozen=True)
class Limits:
    images: int = DEFAULT_ACTION_BUDGET * 6
    text: int = 65536

    def __post_init__(self):
        if type(self.images) is not int or not 6 <= self.images <= 600:
            raise ValueError("Expected 6 to 600 working images")
        if type(self.text) is not int or not 1024 <= self.text <= 1_000_000:
            raise ValueError("Expected 1024 to 1000000 observation characters")

    @classmethod
    def configured(cls):
        return cls(
            int(os.getenv("VMA_CRITIC_IMAGES", cls.images)),
            int(os.getenv("VMA_CRITIC_TEXT", cls.text)),
        )


class Window:
    """Replay the transcript, including successful edits only. Never edit a stored message."""

    def __init__(self, history, images, limits):
        self.limits = limits
        self.rows = []
        self.original = {}
        self.active = {}
        self.folded = {}
        self.pinned = set()
        self.sizes = {}
        self.images = []
        before = 0
        for i, item in enumerate(history):
            row = dict(item)
            self.rows.append(row)
            after = before + len(row.get("image_positions", []))
            if after > before:
                row["_images"] = images[before:after]
            before = after
            if row["role"] != "tool":
                continue
            (call,) = history[i - 1]["calls"]
            if row["name"] != call["name"] or call["name"] not in ACTION_NAMES:
                raise ValueError("Unexpected evidence source")
            if call["name"] == MANAGE:
                ack = self.check(**call["args"])
                if json.loads(row["content"][0]) != ack:
                    raise ValueError("Uncommitted memory change")
                self._edit(row, **call["args"])
            else:
                key = evidence_id(call)
                if key in self.original:
                    raise ValueError("Duplicate evidence ID")
                row["evidence"] = key
                self.original[key] = dict(row)
                self.sizes[key] = (len(row.get("_images", [])), sum(map(len, row["content"])))
                self.active[key] = row
            self._fit()
        if before != len(images):
            raise ValueError("Unexpected evidence count")
        # Each visible JPEG has one attachment even when several instants share it.
        # Keep every time and occurrence ID. An evicted image can be attached again.
        numbers = {}
        for row in self.rows:
            if "image_positions" in row:
                row["content"] = list(row["content"])
                attached = []
                for pos, image in zip(row["image_positions"], row.pop("_images"), strict=True):
                    if image not in numbers:
                        self.images.append(image)
                        numbers[image] = len(self.images)
                        attached.append(pos)
                    row["content"][pos] = f"[附图 {numbers[image]}]"
                row["image_positions"] = attached

    def check(self, operation, evidence, summary=""):
        if evidence not in self.original:
            raise ValueError("Unknown evidence in this review")
        if operation not in ("pin", "unpin", "collapse", "restore"):
            raise ValueError("Unknown context operation")
        if operation == "collapse":
            if not summary.strip() or len(summary) > 600 or evidence in self.pinned:
                raise ValueError("Collapse needs an unpinned observation and a short summary")
        elif summary:
            raise ValueError("Only collapse accepts a summary")
        if (operation == "restore") != (evidence in self.folded):
            raise ValueError("Evidence not available for this operation")
        if operation == "unpin" and evidence not in self.pinned:
            raise ValueError("Evidence is not pinned")
        if operation == "pin" and evidence in self.pinned:
            raise ValueError("Evidence is already pinned")
        return {"operation": operation, "evidence": evidence, "applied": True}

    def _edit(self, row, operation, evidence, summary=""):
        if operation == "pin":
            self.pinned.add(evidence)
        elif operation == "unpin":
            self.pinned.remove(evidence)
        elif operation == "collapse":
            self._fold(evidence, summary)
        else:
            del self.folded[evidence]
            original = self.original[evidence]
            row["content"] = original["content"]
            row["evidence"] = evidence
            if "_images" in original:
                row["image_positions"] = original["image_positions"]
                row["_images"] = original["_images"]
            self.active[evidence] = row

    def _fold(self, key, summary):
        row = self.active.pop(key)
        row.pop("_images", None)
        row.pop("image_positions", None)
        row["content"] = [summary or "已折叠，可按编号恢复原件。"]
        row["folded"] = "critic" if summary else "capacity"
        self.folded[key] = row["folded"]

    def _usage(self):
        return tuple(sum(self.sizes[k][i] for k in self.active) for i in (0, 1))

    def _fit(self):
        # Leave the latest observation intact. Prefer Critic-selected retention.
        while self.active:
            count, chars = self._usage()
            if count <= self.limits.images and chars <= self.limits.text:
                return
            newest = next(reversed(self.active))
            candidates = (
                k
                for k in self.active
                if k not in self.pinned
                and k != newest
                and (
                    (count > self.limits.images and self.sizes[k][0])
                    or (chars > self.limits.text and self.sizes[k][1])
                )
            )
            victim = next(candidates, None)
            if victim is None:
                raise CapacityError("Current evidence and pins exceed working capacity")
            self._fold(victim, "")

    def status(self, edits):
        count, chars = self._usage()
        return {
            "images": count,
            "attachments": len(self.images),
            "image_limit": self.limits.images,
            "text_chars": chars,
            "text_limit": self.limits.text,
            "management_remaining": edits,
            "pinned": sorted(self.pinned),
            "folded": self.folded,
        }


class Context:
    """Tool access is scoped to the last projected history in this graph."""

    def __init__(self, archive, limits):
        self.archive = archive
        self.limits = limits
        self.window = None

    def tool(self):
        def manage_context(operation: str, evidence: str, summary: str = "") -> dict:
            """按证据编号管理本场观察。pin 保留，unpin 解除保留，collapse 折叠并给出不超过600字的 summary，restore 恢复已折叠原件。恢复计一次观察，其余计一次管理。"""
            return self.window.check(operation, evidence, summary)

        return manage_context
