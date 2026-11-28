"""Audit trail (JSONL trace) and outbox (human notifications).

Every observation, decision and action the agent takes is appended as one
JSON object per line to the trace file, so a human can replay exactly what
the agent saw and why it acted. Notifications and escalations are appended
to a separate outbox file that a human (or a downstream notifier) reads.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JsonlWriter:
    """Append-only JSON-lines writer that creates parent directories."""

    def __init__(self, path: str) -> None:
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)

    def write(self, record: dict) -> dict:
        record = {"ts": utc_now_iso(), **record}
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record


class TraceWriter(JsonlWriter):
    """The audit trail. Kinds: observe, decide, act, escalate, notify,
    error, summary, stop, start."""

    def write(self, kind: str, node: str | None = None, **fields) -> dict:  # type: ignore[override]
        record: dict = {"kind": kind}
        if node is not None:
            record["node"] = node
        record.update(fields)
        return super().write(record)


class OutboxWriter(JsonlWriter):
    """Human-facing notifications. Levels: notify, escalate."""

    def write(self, level: str, node: str, message: str, reason: str) -> dict:  # type: ignore[override]
        return super().write(
            {"level": level, "node": node, "message": message, "reason": reason}
        )
