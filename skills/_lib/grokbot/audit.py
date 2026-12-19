"""Did every request the owner made in Grok Bot reach the chief? A read-only check of the transcript against the relay log.

    audit.py               print one verdict line (and one `MISS at=` line per miss); nothing is written
    audit.py --publish     the same, then put one `grokbot-audit` event in the chief's mailbox per new incident

Two sources. The Grok Bot desktop app keeps a local replica of its conversation's recent entries in its
own app-data folder; only each entry's kind, role and timestamp are read, never its text. The relay
writes one line per call to `grokbot-relay.log`. An owner turn is matched when an `ask` line follows it
within `MATCH_SECONDS`; a `skip` line in the same span marks small talk the Bot chose not to relay, counted
apart as `no_relay`, never as a miss. A turn younger than the span is `pending`: its `ask` may still come.

    AUDIT=ok n=<turns> no_relay=<k> pending=<k>
    AUDIT=misses n=<misses> turns=<turns> no_relay=<k> pending=<k>    then  MISS at=<UTC time>  per miss
    AUDIT=unknown reason=<why>
    AUDIT=disabled                                                    the owner's Grok Bot switch is off

Exit 0 for `ok` and `disabled`, 1 for `misses`, 3 for `unknown`. A transcript or log that cannot be read,
several transcript replicas, or a replica that no longer reaches back to the window's start is `unknown`,
never `ok`. Output and events carry times and counts only: never message text.

With `--publish`, a miss is published once (its turn time is remembered in `grokbot-audit.json` in the
hooks state directory), and an unknown once per run of unknown readings, closed by the next readable one.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# A direct run starts without `skills/_lib` on the path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from chief import launcher, mailbox  # noqa: E402
from fleet_core import hooks_state  # noqa: E402
from fleet_core.state_rows import iso_z  # noqa: E402

from grokbot import relay  # noqa: E402
from grokbot import switch as grok_switch  # noqa: E402

logger = logging.getLogger("fleet_chief")

OK, MISSES, UNKNOWN, DISABLED = "ok", "misses", "unknown", "disabled"
EVENT_KIND = "grokbot-audit"
STATE_NAME = "grokbot-audit.json"
# The Bot writes the request file and runs `ask` within a minute or two of the owner's turn; five
# minutes covers a slow tool call without pairing a turn with an unrelated later request.
MATCH_SECONDS = 300
# The replica's timestamps come from the app, the log's from this PC: allow an `ask` stamped a
# little before the turn it answers.
CLOCK_SKEW_SECONDS = 60
DEFAULT_WINDOW_HOURS = 24
# The app names its persisted slices `sand.client.slice.<...>`, base32-encoded, one `.blob` each;
# the conversation's replica is the slice with this marker in its name.
REPLICA_MARKER = ".transcript.replicas."
LOG_LINE = re.compile(r"^(\S+) verb=(\w+) ")
EXIT = {OK: 0, DISABLED: 0, MISSES: 1, UNKNOWN: 3}


@dataclass
class Audit:
    verdict: str
    reason: str = ""
    turns: int = 0
    misses: List[datetime] = field(default_factory=list)
    no_relay: int = 0
    pending: int = 0


class SourceError(Exception):
    """A source that could not be read; its message is the `unknown` reason."""


def persistence_dir() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Grok Bot" / "sand-client-persistence"


def _slice_name(path: Path) -> str:
    raw = path.stem.upper()
    try:
        return base64.b32decode(raw + "=" * (-len(raw) % 8)).decode("utf-8", errors="replace")
    except (binascii.Error, ValueError):
        return ""


def find_transcript() -> Path:
    """The Bot's transcript replica: `GROKBOT_TRANSCRIPT` when set, else the one replica slice the app keeps."""
    override = os.environ.get("GROKBOT_TRANSCRIPT")
    if override:
        return Path(override)
    folder = persistence_dir()
    try:
        found = [p for p in folder.glob("*.blob") if REPLICA_MARKER in _slice_name(p)]
    except OSError as exc:
        raise SourceError(f"transcript folder unreadable ({type(exc).__name__})") from exc
    if not found:
        raise SourceError("no Grok Bot transcript replica found")
    if len(found) > 1:
        raise SourceError(f"{len(found)} transcript replicas; set GROKBOT_TRANSCRIPT to the Bot's")
    return found[0]


def _stamp_ms(value: Any) -> Optional[datetime]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def owner_turns(path: Path, since: datetime) -> List[datetime]:
    """The time of every owner turn at or after `since`. Reads kind, role and timestamp only.

    Raises SourceError when the replica cannot be read, or when it has dropped entries newer than
    `since`: a turn it no longer holds cannot be audited.
    """
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get("value")
    except (OSError, ValueError, AttributeError) as exc:
        raise SourceError(f"transcript unreadable ({type(exc).__name__})") from exc
    entries = value.get("entries") if isinstance(value, dict) else None
    if not isinstance(entries, list):
        raise SourceError("transcript has no entry list")
    stamps = [_stamp_ms(e.get("timestampMs")) for e in entries if isinstance(e, dict)]
    known = [s for s in stamps if s is not None]
    # The replica keeps only the newest entries and says so with `precedingTimestampMs`.
    if value.get("precedingTimestampMs") is not None and (not known or min(known) > since):
        raise SourceError("transcript replica does not reach back to the window start")
    turns: List[datetime] = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("kind") != "message" or entry.get("role") != "user":
            continue
        stamp = _stamp_ms(entry.get("timestampMs"))
        if stamp is None:
            raise SourceError("an owner turn has no readable time")
        if stamp >= since:
            turns.append(stamp)
    return sorted(turns)


def relay_calls(path: Path, since: datetime) -> Dict[str, List[datetime]]:
    """Verb -> times of the relay calls logged since `since` (less the skew allowance).

    A line that does not parse is skipped: it can only hide an `ask`, which turns a match into a miss,
    never a miss into `ok`.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise SourceError(f"relay log unreadable ({type(exc).__name__})") from exc
    floor = since - timedelta(seconds=CLOCK_SKEW_SECONDS)
    calls: Dict[str, List[datetime]] = {}
    for line in lines:
        match = LOG_LINE.match(line)
        if not match:
            continue
        try:
            stamp = datetime.fromisoformat(match.group(1))
        except ValueError:
            continue
        if stamp.tzinfo is None or stamp < floor:
            continue
        calls.setdefault(match.group(2), []).append(stamp)
    return calls


def _followed(turn: datetime, times: List[datetime]) -> bool:
    return any(-CLOCK_SKEW_SECONDS <= (t - turn).total_seconds() <= MATCH_SECONDS for t in times)


def judge(turns: List[datetime], calls: Dict[str, List[datetime]], now: datetime) -> Audit:
    result = Audit(OK, turns=len(turns))
    for turn in turns:
        if _followed(turn, calls.get("ask", [])):
            continue
        if _followed(turn, calls.get("skip", [])):
            result.no_relay += 1
        elif (now - turn).total_seconds() < MATCH_SECONDS:
            result.pending += 1
        else:
            result.misses.append(turn)
    if result.misses:
        result.verdict = MISSES
    return result


def run(now: Optional[datetime] = None, window_hours: float = DEFAULT_WINDOW_HOURS,
        switch: Optional[Callable[[], Tuple[str, str]]] = None,
        transcript: Optional[Callable[[], Path]] = None, log: Optional[Path] = None) -> Audit:
    """One audit reading. Never raises: whatever it could not establish is `unknown`."""
    now = now or datetime.now(timezone.utc)
    state, reason = (switch or grok_switch.read_switch)()
    if state == grok_switch.OFF:
        return Audit(DISABLED)
    if state != grok_switch.ON:
        return Audit(UNKNOWN, f"switch {reason}")
    since = now - timedelta(hours=window_hours)
    try:
        turns = owner_turns((transcript or find_transcript)(), since)
        calls = relay_calls(log or relay.log_path(), since)
    except SourceError as exc:
        return Audit(UNKNOWN, str(exc))
    return judge(turns, calls, now)


def lines(result: Audit) -> List[str]:
    if result.verdict == DISABLED:
        return ["AUDIT=disabled"]
    if result.verdict == UNKNOWN:
        return [f"AUDIT=unknown reason={result.reason}"]
    tail = f"no_relay={result.no_relay} pending={result.pending}"
    if result.verdict == OK:
        return [f"AUDIT=ok n={result.turns} {tail}"]
    return ([f"AUDIT=misses n={len(result.misses)} turns={result.turns} {tail}"]
            + [f"MISS at={iso_z(t)}" for t in result.misses])


def _load_state(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"reported": [], "unknown": None}
    if not isinstance(data, dict) or not isinstance(data.get("reported"), list):
        return {"reported": [], "unknown": None}
    return {"reported": [s for s in data["reported"] if isinstance(s, str)],
            "unknown": data.get("unknown") if isinstance(data.get("unknown"), str) else None}


def build_event(result: Audit, misses: List[str], now: datetime) -> Dict[str, Any]:
    # A misses id is the digest of its turn times, so a re-publish after a crash finds the unacked event.
    # An unknown can recur with the same reason as a new incident, so its id also takes the time it opened.
    key = f"{result.reason}@{iso_z(now)}" if result.verdict == UNKNOWN else ",".join(misses)
    event_id = hashlib.sha256(f"{result.verdict}:{key}".encode("utf-8")).hexdigest()[:32]
    event: Dict[str, Any] = {
        "v": 2, "id": event_id, "kind": EVENT_KIND, "event": "GrokbotAudit", "verdict": result.verdict,
        "launcher_sid": None, "repo": None, "number": None, "agent": None, "dispatch_id": None,
        "ts": iso_z(now),
    }
    if result.verdict == UNKNOWN:
        event["reason"] = result.reason
    else:
        event.update(misses=misses, turns=result.turns)
    return event


def publish(result: Audit, now: Optional[datetime] = None, state_file: Optional[Path] = None,
            inbox: Optional[Path] = None, window_hours: float = DEFAULT_WINDOW_HOURS) -> str:
    """Publish the reading's new incident, if any, and remember it. Returns the `PUBLISHED=` line.

    A miss is new until its turn time has been published; an unknown is new when the previous reading
    was not unknown. A readable reading closes an open unknown. `disabled` changes nothing.
    """
    now = now or datetime.now(timezone.utc)
    if result.verdict == DISABLED:
        return "PUBLISHED=none"
    state_file = state_file or hooks_state.state_dir() / STATE_NAME
    inbox = inbox or mailbox.chief_inbox_dir()
    state = _load_state(state_file)
    # A miss leaves the window after `window_hours`; remembering it twice as long is enough.
    horizon = iso_z(now - timedelta(hours=2 * window_hours))
    state["reported"] = [s for s in state["reported"] if s >= horizon]
    event = None
    if result.verdict == UNKNOWN:
        if state["unknown"] is None:
            event = build_event(result, [], now)
        state["unknown"] = result.reason
    else:
        state["unknown"] = None
        fresh = [iso_z(t) for t in result.misses if iso_z(t) not in state["reported"]]
        if fresh:
            event = build_event(result, fresh, now)
            state["reported"] += fresh
    try:
        if event is not None and not mailbox.is_published(inbox, event["id"]):
            mailbox.write_event(inbox, event)
        hooks_state.atomic_write_text(state_file, json.dumps(state))
    except OSError as exc:
        # Nothing is marked reported, so the next run tries the same incident again.
        logger.warning("⚠️ grokbot audit event not published: %s", exc)
        return f"PUBLISHED=unknown reason={type(exc).__name__}"
    if event is None:
        return "PUBLISHED=none"
    logger.info("ℹ️ grokbot audit published %s event %s", result.verdict, event["id"][:8])
    return f"PUBLISHED={result.verdict} id={event['id'][:8]}"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default=launcher.DEFAULT_BASE_URL)
    parser.add_argument("--hours", type=float, default=DEFAULT_WINDOW_HOURS)
    parser.add_argument("--publish", action="store_true", help="put a new miss or unknown in the chief's mailbox")
    args = parser.parse_args(argv)
    result = run(window_hours=args.hours, switch=lambda: grok_switch.read_switch(args.base_url))
    for line in lines(result):
        print(line)
    if args.publish:
        print(publish(result, window_hours=args.hours))
    logger.info("ℹ️ grokbot audit: %s turns=%d misses=%d", result.verdict, result.turns, len(result.misses))
    return EXIT[result.verdict]


if __name__ == "__main__":
    sys.exit(main())
