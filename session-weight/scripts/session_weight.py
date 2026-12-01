"""Measure how much context a Claude Code session holds.

Reads local transcripts only: no network, no model, and no message text
is ever stored or printed.
"""
import argparse
import contextlib
import io
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home() / ".claude"
SESSION_ID = re.compile(r"[A-Za-z0-9-]+")


@dataclass(frozen=True)
class Reading:
    tokens: int
    last_reply: datetime
    compactions: int
    waiting: bool


@dataclass(frozen=True)
class Config:
    size_limit: int = 200_000
    size_step: int = 100_000
    pause_minutes: int = 60
    size_text: str = (
        "This session holds about {thousands}k tokens of context. Carry on, "
        "or run /session-weight to see whether to split or close it.")
    pause_text: str = (
        "It has been about {minutes} minutes since the last reply. This "
        "session holds about {thousands}k tokens of context, which may be "
        "loaded again now. If you are changing task, a new session may cost "
        "less.")


@dataclass(frozen=True)
class State:
    band: int = 0
    compactions: int = 0
    pause_seen: str = ""


@dataclass(frozen=True)
class Decision:
    kind: str
    text: str
    state: State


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


def _read_object(path: Path) -> dict:
    """Read a JSON object, with or without a BOM; {} if it is not one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_config(path: Path | None) -> Config:
    data = _read_object(path) if path else {}
    kept = {}
    for field in fields(Config):
        value = data.get(field.name)
        if isinstance(field.default, str):
            valid = isinstance(value, str) and value != ""
        else:
            # type() rather than isinstance(), because True is an int.
            valid = type(value) is int and value > 0
        if valid:
            kept[field.name] = value
    return Config(**kept)


def load_state(path: Path) -> State:
    data = _read_object(path)
    return State(**{field.name: data[field.name] for field in fields(State)
                    if type(data.get(field.name)) is type(field.default)})


def save_state(path: Path, state: State) -> bool:
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(asdict(state)), encoding="utf-8")
        os.replace(temporary, path)
    except Exception:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
        return False
    return True


def _fill(text: str, tokens: int, gap: timedelta) -> str:
    # str.replace, because str.format would fail on a stray brace.
    return (text.replace("{thousands}", str((tokens + 500) // 1000))
            .replace("{minutes}", str(int(gap.total_seconds() // 60))))


def decide(reading: Reading | None, state: State, config: Config,
           now: datetime, prompt: str) -> Decision:
    if reading is None or reading.waiting or prompt.lstrip().startswith("/"):
        return Decision("none", "", state)
    band = 0
    if reading.tokens >= config.size_limit:
        band = 1 + (reading.tokens - config.size_limit) // config.size_step
    warned = state.band if reading.compactions == state.compactions else 0
    new = State(band, reading.compactions, state.pause_seen)

    gap = now - reading.last_reply
    last_reply = reading.last_reply.isoformat()
    if (band > 0 and gap > timedelta(minutes=config.pause_minutes)
            and state.pause_seen != last_reply):
        new = State(band, reading.compactions, last_reply)
        return Decision("notice", _fill(config.pause_text, reading.tokens, gap), new)
    if band > warned:
        return Decision("notice", _fill(config.size_text, reading.tokens, gap), new)
    return Decision("none", "", new)


def run_hook(payload: dict, config: Config, state_dir: Path, now: datetime) -> dict:
    session_id = payload.get("session_id")
    transcript = payload.get("transcript_path")
    if payload.get("agent_id"):
        return {}
    if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        return {}
    if not isinstance(transcript, str) or not Path(transcript).is_file():
        return {}
    state_path = state_dir / f"{session_id}.json"
    state = load_state(state_path)
    decision = decide(read_session(Path(transcript)), state, config, now,
                      str(payload.get("prompt", "")))
    # Without a saved state, the same warning would repeat on every message.
    if decision.state != state and not save_state(state_path, decision.state):
        return {}
    if decision.kind == "notice":
        return {"systemMessage": decision.text}
    return {}


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    hook = commands.add_parser("hook", help="answer a UserPromptSubmit hook")
    hook.add_argument("--config", type=Path)
    hook.add_argument("--state-dir", type=Path,
                      default=HOME / "session-weight" / "state")
    return parser.parse_args(argv)


def _hook_main(argv: list[str]) -> int:
    """Answer the hook. Any error, even a bad option, lets the message pass.

    argparse exits with code 2, which would block the message, so SystemExit
    is caught here as well.
    """
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            args = _parse_args(argv)
            payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
            result = run_hook(payload, load_config(args.config),
                              args.state_dir, datetime.now(timezone.utc))
        if result:
            print(json.dumps(result))
    except (Exception, SystemExit):
        pass
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["hook"]:
        return _hook_main(argv)
    _parse_args(argv)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
