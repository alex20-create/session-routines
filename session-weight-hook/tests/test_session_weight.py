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
    Config, Reading, State, decide, load_config, read_session, report,
    save_state, week)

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


    def test_failed_save_shows_no_notice(self):
        # A file where the state folder should be makes every save fail.
        self.state_dir.write_text("", encoding="utf-8")
        self.assertIs(save_state(self.state_dir / "session-1.json", State()), False)
        self.assertEqual(self.run_hook_command(self.heavy_payload()), "")


def call(message_id, at, input=0, write=0, read=0, output=0):
    """An assistant entry with every kind of usage set."""
    entry = reply(read, at.isoformat())
    entry["message"]["id"] = message_id
    entry["message"]["usage"].update(
        input_tokens=input, cache_creation_input_tokens=write, output_tokens=output)
    return entry


class ProjectsTest(TempDirTest):
    """Base class with a made-up projects folder, its files dated T0."""

    def setUp(self):
        super().setUp()
        self.projects = Path(self.tmp) / "projects"
        self.projects.mkdir()

    def transcript(self, name, *entries):
        path = self.projects / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
        os.utime(path, (T0.timestamp(), T0.timestamp()))
        return path


class ReportTest(ProjectsTest):
    def test_report_counts_and_hides_text(self):
        first = call("msg_a", T0, read=1000)
        first["message"]["content"] = [{"type": "text", "text": "secret"}]
        again = call("msg_a", T0 + timedelta(seconds=5), read=1000)
        again["message"]["content"] = [{"type": "tool_use", "id": "toolu_1", "name": "Read"}]
        result = {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_1",
             "content": [{"type": "text", "text": "secret" * 2000},
                         {"type": "image", "source": {"data": "a" * 50_000}}]}]}}
        second = call("msg_b", T0 + timedelta(minutes=90), read=2000)
        self.transcript("project/session-1.jsonl", first, again, result, second)

        found = report("session-1", self.projects, Config())
        self.assertEqual(found["calls"], 2)
        self.assertEqual(found["tokens"], 2000)
        self.assertEqual(found["models"], {"test-model": 2})
        self.assertEqual(found["recent_gap_minutes"], 90)
        self.assertEqual(found["largest_results"], [{"tool": "Read", "chars": 12000}])
        self.assertNotIn("secret", json.dumps(found))

    def test_report_needs_exactly_one_match(self):
        self.transcript("one/twice.jsonl", call("msg_a", T0, read=1000))
        self.transcript("two/twice.jsonl", call("msg_a", T0, read=1000))
        self.transcript("x.jsonl", call("msg_a", T0, read=1000))
        for session_id in ("missing", "twice", "../x"):
            with self.subTest(session_id), self.assertRaises(LookupError):
                report(session_id, self.projects, Config())


class WeekTest(ProjectsTest):
    def test_week_matches_known_totals(self):
        a = call("msg_a", T0 - timedelta(hours=2), write=10_000)
        b = call("msg_b", T0 - timedelta(hours=1), write=50_000, read=200_000, output=2000)
        c = call("msg_c", T0 - timedelta(minutes=30), input=10_000)
        self.transcript("a-main/session-1.jsonl", a, b)
        self.transcript("b-sub/session-1/subagents/agent-1.jsonl", c, a)

        found = week(self.projects, T0)
        self.assertEqual(found["calls"], 3)
        self.assertEqual(found["weighted_total"], 160_000)
        self.assertEqual(found["pause_rewrites"],
                         {"count": 1, "tokens": 50_000, "spend_share": 0.625})
        for key, share in {
            "cache_write_share": 0.75,
            "cache_read_share": 0.125,
            "output_share": 0.0625,
            "input_share": 0.0625,
            "large_context_spend_share": 0.8125,
            "large_context_call_share": 1 / 3,
            "subagent_spend_share": 0.0625,
            "top_10_spend_share": 0.9375,
        }.items():
            with self.subTest(key):
                self.assertAlmostEqual(found[key], share)

    def test_week_without_calls_has_zero_shares(self):
        found = week(self.projects, T0)
        self.assertEqual(found["calls"], 0)
        shares = [found["pause_rewrites"]["spend_share"]]
        shares += [value for key, value in found.items() if key.endswith("_share")]
        self.assertEqual(shares, [0] * 9)


class ReadingCommandsTest(ProjectsTest):
    """The report and week commands, with Claude Code's folder moved."""

    def run_command(self, *args, config_dir=None, session=""):
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(config_dir or self.tmp),
               "CLAUDE_CODE_SESSION_ID": session}
        done = subprocess.run([sys.executable, "-X", "utf8", "-B", str(SCRIPT), *args],
                              env=env, capture_output=True, encoding="utf-8")
        self.assertEqual(done.stderr, "")
        return done.returncode, json.loads(done.stdout)

    def test_report_command_measures_only_the_current_session(self):
        self.transcript("project/session-1.jsonl", call("msg_a", T0, read=1000))
        code, found = self.run_command("report", session="session-1")
        self.assertEqual((code, found["tokens"]), (0, 1000))
        for session in ("", "session-2"):
            with self.subTest(session=session):
                self.assertEqual(self.run_command("report", session=session),
                                 (1, {"error": "session not identified"}))

    def test_week_command_needs_the_projects_folder(self):
        self.assertEqual(self.run_command("week")[0], 0)
        missing = Path(self.tmp) / "missing"
        self.assertEqual(self.run_command("week", config_dir=missing),
                         (1, {"error": "projects folder not found"}))


if __name__ == "__main__":
    unittest.main()
