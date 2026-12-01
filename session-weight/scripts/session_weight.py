"""Measure how much context a Claude Code session holds.

Reads local transcripts only: no network, no model, and no message text
is ever stored or printed.
"""
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class Reading:
    tokens: int
    last_reply: datetime
    compactions: int
    waiting: bool


def _parse_time(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        # Python 3.10 does not accept the "Z" suffix.
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(timezone.utc)


def _entries(path: Path, *needles: bytes):
    """Yield the JSON objects on the lines that contain any needle.

    Lines are filtered as bytes first, so that large tool results and images
    are not parsed. Damaged or half-written lines are skipped.
    """
    with path.open("rb") as fh:
        for raw in fh:
            if not any(needle in raw for needle in needles):
                continue
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            if isinstance(entry, dict):
                yield entry


def _count(usage: dict, key: str) -> int:
    value = usage.get(key)
    return value if type(value) is int and value > 0 else 0


def _context_size(usage: dict) -> int:
    return (_count(usage, "input_tokens")
            + _count(usage, "cache_read_input_tokens")
            + _count(usage, "cache_creation_input_tokens"))


def _reply_message(entry: dict) -> dict | None:
    """Return the message of a real reply, or None for any other entry."""
    message = entry.get("message")
    if entry.get("type") != "assistant" or not isinstance(message, dict):
        return None
    if message.get("model") == "<synthetic>":
        return None
    if not isinstance(message.get("usage"), dict):
        return None
    return message


def read_session(transcript: Path) -> Reading | None:
    tokens = 0
    last_reply = None
    compactions = 0
    waiting = False
    for entry in _entries(transcript, b'"usage"', b"compact_boundary"):
        if entry.get("type") == "system" and entry.get("subtype") == "compact_boundary":
            compactions += 1
            waiting = True
            continue
        message = _reply_message(entry)
        if message is None or entry.get("isSidechain"):
            continue
        size = _context_size(message["usage"])
        moment = _parse_time(entry.get("timestamp"))
        if size > 0 and moment is not None:
            tokens, last_reply, waiting = size, moment, False
    if last_reply is None:
        return None
    return Reading(tokens, last_reply, compactions, waiting)
