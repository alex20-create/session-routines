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

# Claude Code keeps its data here unless this variable moves it.
HOME = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
SESSION_ID = re.compile(r"[A-Za-z0-9-]+")
# Relative cost of each kind of token. This is not the plan's own accounting.
WEIGHTS = {
    "input_tokens": 1,
    "cache_creation_input_tokens": 2,
    "cache_read_input_tokens": 0.1,
    "output_tokens": 5,
}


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


def _blocks(entry: dict, kind: str) -> list[dict]:
    """Return the content blocks of one type in an entry's message."""
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [block for block in content
            if isinstance(block, dict) and block.get("type") == kind]


def _text_length(content) -> int:
    if isinstance(content, str):
        return len(content)
    if not isinstance(content, list):
        return 0
    texts = (block.get("text") for block in content if isinstance(block, dict))
    return sum(len(text) for text in texts if isinstance(text, str))


def report(session_id: str, projects: Path, config: Config) -> dict:
    """Describe one session. Raise LookupError unless it is the only match."""
    if not SESSION_ID.fullmatch(session_id):
        raise LookupError(session_id)
    matches = list(projects.glob(f"*/{session_id}.jsonl"))
    reading = read_session(matches[0]) if len(matches) == 1 else None
    if reading is None:
        raise LookupError(session_id)

    replies = {}  # message ID -> (time, model)
    tools = {}  # tool use ID -> tool name
    results = {}  # tool use ID -> number of text characters
    for entry in _entries(matches[0], b'"usage"', b'"tool_result"'):
        if entry.get("isSidechain"):
            continue
        for block in _blocks(entry, "tool_use"):
            tools[block.get("id")] = block.get("name")
        for block in _blocks(entry, "tool_result"):
            results[block.get("tool_use_id")] = _text_length(block.get("content"))
        message = _reply_message(entry)
        moment = _parse_time(entry.get("timestamp"))
        if message and moment and _context_size(message["usage"]) > 0:
            replies.setdefault(message.get("id"), (moment, message.get("model")))

    times = sorted(moment for moment, _ in replies.values())[-10:]
    gaps = [after - before for before, after in zip(times, times[1:])]
    models = {}
    for _, model in replies.values():
        models[model] = models.get(model, 0) + 1
    largest = sorted(results.items(), key=lambda item: -item[1])[:5]
    return {
        "tokens": reading.tokens,
        "size_limit": config.size_limit,
        "pause_minutes": config.pause_minutes,
        "recent_gap_minutes": int(max(gaps, default=timedelta()).total_seconds() // 60),
        "compactions": reading.compactions,
        "waiting": reading.waiting,
        "calls": len(replies),
        "models": models,
        "largest_results": [{"tool": tools.get(result_id, "unknown"), "chars": chars}
                            for result_id, chars in largest if chars > 0],
    }


@dataclass
class _Call:
    usage: dict
    time: datetime
    file: Path
    subagent: bool

    def spend(self) -> float:
        return sum(weight * _count(self.usage, key) for key, weight in WEIGHTS.items())


def _week_calls(projects: Path, start: datetime, end: datetime) -> list[_Call]:
    calls = {}  # message ID -> call, so that each message counts once
    for path in sorted(projects.rglob("*.jsonl")):
        subagent = ("subagents" in path.relative_to(projects).parts
                    or path.name.startswith("agent-"))
        try:
            if path.stat().st_mtime < start.timestamp():
                continue
            for entry in _entries(path, b'"usage"'):
                message = _reply_message(entry)
                moment = _parse_time(entry.get("timestamp"))
                if not message or not message.get("id"):
                    continue
                if moment is None or not start <= moment <= end:
                    continue
                usage = message["usage"]
                known = calls.setdefault(
                    message["id"], _Call(usage, moment, path, subagent))
                if _count(usage, "output_tokens") >= _count(known.usage, "output_tokens"):
                    known.usage = usage
        except OSError:
            continue  # The file was removed or locked while reading.
    return list(calls.values())


def week(projects: Path, now: datetime, days: int = 7) -> dict:
    """Measure the weighted spend of the last days, across every session."""
    calls = _week_calls(projects, now - timedelta(days=days), now)
    total = sum(call.spend() for call in calls)

    def share(part: float) -> float:
        return part / total if total else 0

    def usage_share(key: str) -> float:
        return share(sum(WEIGHTS[key] * _count(call.usage, key) for call in calls))

    sessions = {}  # main file -> its calls
    for call in calls:
        if not call.subagent:
            sessions.setdefault(call.file, []).append(call)
    rewrites = []
    for session in sessions.values():
        session.sort(key=lambda call: call.time)
        for before, call in zip(session, session[1:]):
            written = _count(call.usage, "cache_creation_input_tokens")
            if written >= 50_000 and call.time - before.time >= timedelta(minutes=60):
                rewrites.append(written)
    large = [call for call in calls if _context_size(call.usage) >= 200_000]
    heaviest = sorted((sum(call.spend() for call in session)
                       for session in sessions.values()), reverse=True)[:10]
    return {
        "calls": len(calls),
        "weighted_total": round(total),
        "input_share": usage_share("input_tokens"),
        "cache_write_share": usage_share("cache_creation_input_tokens"),
        "cache_read_share": usage_share("cache_read_input_tokens"),
        "output_share": usage_share("output_tokens"),
        "large_context_call_share": len(large) / len(calls) if calls else 0,
        "large_context_spend_share": share(sum(call.spend() for call in large)),
        "pause_rewrites": {
            "count": len(rewrites),
            "tokens": sum(rewrites),
            "spend_share": share(
                WEIGHTS["cache_creation_input_tokens"] * sum(rewrites)),
        },
        "top_10_spend_share": share(sum(heaviest)),
        "subagent_spend_share": share(
            sum(call.spend() for call in calls if call.subagent)),
    }


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    hook = commands.add_parser("hook", help="answer a UserPromptSubmit hook")
    hook.add_argument("--config", type=Path)
    hook.add_argument("--state-dir", type=Path,
                      default=HOME / "session-weight" / "state")
    one = commands.add_parser("report", help="describe one session")
    one.add_argument("--session", default=os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    one.add_argument("--config", type=Path)
    recent = commands.add_parser("week", help="measure the last days")
    recent.add_argument("--days", type=int, default=7)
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
    args = _parse_args(argv)
    projects = HOME / "projects"
    if args.command == "week":
        if not projects.is_dir():
            # Zeros here would look like a real result.
            print(json.dumps({"error": "projects folder not found"}))
            return 1
        result = week(projects, datetime.now(timezone.utc), args.days)
    else:
        try:
            result = report(args.session, projects, load_config(args.config))
        except LookupError:
            print(json.dumps({"error": "session not identified"}))
            return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
