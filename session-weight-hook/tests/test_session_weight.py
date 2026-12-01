"""Tests for session_weight.py. Run from the repository root:

python -X utf8 -m unittest discover -s session-weight-hook/tests -v
"""
import itertools
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[2]
          / "session-weight" / "scripts" / "session_weight.py")
sys.path.insert(0, str(SCRIPT.parent))
sys.dont_write_bytecode = True

from session_weight import (  # noqa: E402
    Config, Reading, State, decide, load_config, read_session)

T0 = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)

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


def check(tokens, state=State(), minutes=1, compactions=0, prompt="hi"):
    return decide(Reading(tokens, T0, compactions, False), state, Config(),
                  T0 + timedelta(minutes=minutes), prompt)


class DecideTest(TempDirTest):
    def test_size_bands_warn_once_each(self):
        self.assertEqual(check(199_999).kind, "none")
        first = check(200_000)
        self.assertEqual((first.kind, first.state.band), ("notice", 1))
        self.assertIn("200k", first.text)
        self.assertEqual(check(299_999, first.state).kind, "none")
        self.assertEqual(check(300_000, first.state).kind, "notice")

    def test_compaction_restarts_the_count(self):
        self.assertEqual(check(350_000, State(band=2), compactions=1).kind, "notice")

    def test_pause_warns_once_and_wins(self):
        self.assertEqual(check(250_000, State(band=1), minutes=60).kind, "none")
        d = check(250_000, minutes=61)
        self.assertIn("61 minutes", d.text)
        self.assertEqual((d.state.band, d.state.pause_seen), (1, T0.isoformat()))
        self.assertEqual(check(250_000, d.state, minutes=90).kind, "none")
        self.assertEqual(check(199_999, minutes=90).kind, "none")

    def test_clock_moved_back_is_not_a_pause(self):
        self.assertEqual(check(250_000, State(band=1), minutes=-90).kind, "none")

    def test_commands_and_waiting_change_nothing(self):
        d = check(250_000, State(band=0), minutes=90, prompt="  /wrap-up")
        self.assertEqual((d.kind, d.state), ("none", State()))
        waiting = Reading(370_000, T0, 1, True)
        self.assertEqual(decide(waiting, State(), Config(), T0, "hi").kind, "none")

    def test_config_accepts_bom_and_replaces_wrong_values(self):
        path = Path(self.tmp) / "config.json"
        path.write_text('{"size_limit": "big", "size_step": -1, "pause_minutes": 30, "size_text": 7}',
                        encoding="utf-8-sig")
        self.assertEqual(load_config(path), Config(pause_minutes=30))
        path.write_text("not json", encoding="utf-8")
        self.assertEqual(load_config(path), Config())
        self.assertEqual(load_config(None), Config())


class HookCommandTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.state_dir = Path(self.tmp) / "state"

    def run_hook_command(self, payload, *args):
        text = payload if isinstance(payload, str) else json.dumps(payload)
        done = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(SCRIPT), "hook",
             "--state-dir", str(self.state_dir), *args],
            input=text, capture_output=True, encoding="utf-8")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def heavy_payload(self, **extra):
        now = datetime.now(timezone.utc).isoformat()
        return {"session_id": "session-1", "prompt": "hi",
                "transcript_path": str(self.write(reply(250_000, now))), **extra}

    def test_command_prints_accents_as_json(self):
        config = Path(self.tmp) / "config.json"
        config.write_text(json.dumps({"size_text": "Sesión: {thousands} mil"},
                                     ensure_ascii=False), encoding="utf-8")
        payload = self.heavy_payload()
        out = self.run_hook_command(payload, "--config", str(config))
        self.assertEqual(json.loads(out), {"systemMessage": "Sesión: 250 mil"})
        self.assertEqual(self.run_hook_command(payload, "--config", str(config)), "")

    def test_command_is_silent_without_transcript(self):
        missing = str(Path(self.tmp) / "missing.jsonl")
        cases = {
            "no file yet": {"session_id": "s", "prompt": "hi", "transcript_path": missing},
            "no path": {"session_id": "s", "prompt": "hi"},
            "bad stdin": "not json",
        }
        for name, payload in cases.items():
            with self.subTest(name):
                self.assertEqual(self.run_hook_command(payload), "")
        # argparse exits with code 2 on a bad option, and from a prompt hook
        # that code would erase the message.
        with self.subTest("unknown option"):
            self.assertEqual(self.run_hook_command(self.heavy_payload(), "--typo"), "")

    def test_command_ignores_subagents_and_bad_ids(self):
        cases = {
            "subagent": self.heavy_payload(agent_id="agent-1"),
            "bad id": self.heavy_payload(session_id="../x"),
        }
        for name, payload in cases.items():
            with self.subTest(name):
                self.assertEqual(self.run_hook_command(payload), "")
        # "../x" would land beside the state folder, so look outside it too.
        self.assertFalse(self.state_dir.exists() and any(self.state_dir.iterdir()))
        self.assertFalse((Path(self.tmp) / "x.json").exists())


if __name__ == "__main__":
    unittest.main()
