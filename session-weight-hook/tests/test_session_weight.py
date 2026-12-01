"""Tests for session_weight.py. Run from the repository root:

python -X utf8 -m unittest discover -s session-weight-hook/tests -v
"""
import itertools
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[2]
          / "session-weight" / "scripts" / "session_weight.py")
sys.path.insert(0, str(SCRIPT.parent))
sys.dont_write_bytecode = True

from session_weight import read_session  # noqa: E402

_ids = itertools.count(1)


def reply(tokens: int, at: str, **extra) -> dict:
    """An assistant entry whose whole context was read from the cache."""
    entry = {
        "type": "assistant",
        "timestamp": at,
        "message": {
            "id": f"msg_{next(_ids)}",
            "role": "assistant",
            "model": "test-model",
            "content": [],
            "usage": {
                "input_tokens": 0,
                "cache_read_input_tokens": tokens,
                "cache_creation_input_tokens": 0,
                "output_tokens": 0,
            },
        },
    }
    entry.update(extra)
    return entry


def boundary(at: str) -> dict:
    return {"type": "system", "subtype": "compact_boundary", "timestamp": at}


class TempDirTest(unittest.TestCase):
    """Base class with a temporary folder that is removed after each test."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def write(self, *entries) -> Path:
        handle, name = tempfile.mkstemp(suffix=".jsonl", dir=self.tmp)
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            for entry in entries:
                fh.write(json.dumps(entry) + "\n")
        return Path(name)


class ReadSessionTest(TempDirTest):
    def test_uses_last_real_reply(self):
        r = read_session(self.write(
            reply(1000, "2026-01-01T10:00:00Z"),
            reply(250_000, "2026-01-01T10:05:00Z"),
            reply(9, "2026-01-01T10:06:00Z", isSidechain=True)))
        self.assertEqual((r.tokens, r.compactions, r.waiting), (250_000, 0, False))
        self.assertEqual(r.last_reply, datetime(2026, 1, 1, 10, 5, tzinfo=timezone.utc))

    def test_synthetic_reply_is_ignored(self):
        fake = reply(0, "2026-01-01T10:06:00Z")
        fake["message"]["model"] = "<synthetic>"
        path = self.write(reply(5000, "2026-01-01T10:00:00Z"), fake)
        self.assertEqual(read_session(path).tokens, 5000)

    def test_compaction_waits_for_next_reply(self):
        old, cut = reply(370_000, "2026-01-01T10:00:00Z"), boundary("2026-01-01T10:01:00Z")
        self.assertTrue(read_session(self.write(old, cut)).waiting)
        r = read_session(self.write(old, cut, reply(40_000, "2026-01-01T10:02:00Z")))
        self.assertEqual((r.tokens, r.compactions, r.waiting), (40_000, 1, False))

    def test_damaged_lines_are_skipped(self):
        path = self.write(reply(5000, "2026-01-01T10:00:00Z"))
        with path.open("ab") as fh:
            fh.write(b'\xff not json\n{"type":"assistant","message":{"usage":')
        self.assertEqual(read_session(path).tokens, 5000)

    def test_no_reply_gives_none(self):
        self.assertIsNone(read_session(self.write(boundary("2026-01-01T10:00:00Z"))))

    def test_large_file_reads_in_under_two_seconds(self):
        path = self.write(reply(5000, "2026-01-01T10:00:00Z"))
        with path.open("ab") as fh:
            for _ in range(15):
                fh.write(b'{"type":"user","x":"' + b"a" * 4_500_000 + b'"}\n')
        start = time.perf_counter()
        self.assertEqual(read_session(path).tokens, 5000)
        self.assertLess(time.perf_counter() - start, 2)


if __name__ == "__main__":
    unittest.main()
