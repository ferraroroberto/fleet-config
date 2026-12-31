"""The lane event stream and the finished-lane log: append, read, and build one log row.

Every write is best-effort for its caller: a gate run, a steer and a merge never fail because the log
could not be written (the callers catch ``OSError`` and ``ValueError``). Values kept are refs, counts,
model ids and timestamps only.

stdlib only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fleet_core import runtime_files  # noqa: E402
from fleet_core.hooks_state import atomic_write_text, state_dir  # noqa: E402
from fleet_core.state_rows import iso_z, state_lock, utc_now  # noqa: E402

LOGGER = logging.getLogger("lane_log")

EVENTS_FILENAME = "lane-events.jsonl"
LOG_FILENAME = "lane-log.jsonl"

KIND_GATE = "gate"
KIND_STEER = "steer"
# What a log row says happened to the lane. Only `merged` counts as a merge; `unknown` is a lane whose
# pull request or issue could not be read.
MERGED = "merged"
CLOSED_NO_PR = "closed-no-pr"
STOPPED = "stopped"
UNKNOWN = "unknown"
OUTCOMES = (MERGED, CLOSED_NO_PR, STOPPED, UNKNOWN)
# Why a lane did not finish, when the caller knows. A closed set keeps prose out of the log.
REASONS = ("quota", "error", "superseded", "owner", "replaced")
# A lane lives for hours, never weeks: older events can no longer belong to a running lane.
EVENT_MAX_AGE_DAYS = 30
EVENT_MAX_ROWS = 5000
# The log is the week-over-week record; this keeps about a year of a busy fleet.
LOG_MAX_ROWS = 5000


def events_file() -> Path:
    return state_dir() / EVENTS_FILENAME


def log_file() -> Path:
    return state_dir() / LOG_FILENAME


def parse_ts(value: Any) -> Optional[datetime]:
    """A ``...Z`` stamp as an aware datetime, None when it is not one."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def checkout_key(checkout: Path) -> str:
    """A stable id for one working tree, so a gate run finds its lane without storing a path or asking git."""
    return hashlib.sha256(os.path.normcase(str(checkout.resolve())).encode("utf-8")).hexdigest()[:16]


def read_rows(path: Path) -> List[Dict[str, Any]]:
    """The JSON-object lines of ``path``; a missing or unreadable file is no rows, a bad line is skipped."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return []
    rows: List[Dict[str, Any]] = []
    for line in raw.splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and parse_ts(row.get("ts")):
            rows.append(row)
    return rows


def _append(path: Path, row: Dict[str, Any], keep: int, max_age: Optional[timedelta], now: datetime) -> None:
    with state_lock(path):
        rows = read_rows(path) + [row]
        if max_age is not None:
            cutoff = now - max_age
            rows = [r for r in rows if (parse_ts(r["ts"]) or now) >= cutoff]
        runtime_files.make_dirs(path.parent, parents=True, exist_ok=True)
        payload = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows[-keep:])
        atomic_write_text(path, payload, newline="\n")


def record_gate(checkout: Path, label: str, exit_code: int, now: Optional[datetime] = None, *,
                where: Optional[str] = None, seconds: Optional[float] = None, wtree: Optional[str] = None,
                ran_here: Sequence[str] = ()) -> None:
    """One gate run in the working tree ``checkout``; a non-zero exit is a red.

    ``where`` is ``local`` or a gate host's alias, ``wtree`` the tree it ran on and ``ran_here`` the
    stages a host left to this PC: ``gate_remote/history.py`` counts runs and merges per host from them.
    """
    moment = now or utc_now()
    row = {"ts": iso_z(moment), "kind": KIND_GATE, "checkout_key": checkout_key(checkout),
           "label": label, "exit": int(exit_code), "where": where, "wtree": wtree,
           "seconds": None if seconds is None else round(seconds), "ran_here": list(ran_here)}
    _append(events_file(), row, EVENT_MAX_ROWS, timedelta(days=EVENT_MAX_AGE_DAYS), moment)


def record_steer(sid: str, now: Optional[datetime] = None) -> None:
    """One steer delivered to the lane running as session ``sid``."""
    if not sid.strip():
        raise ValueError("sid must not be empty")
    moment = now or utc_now()
    row = {"ts": iso_z(moment), "kind": KIND_STEER, "sid": sid}
    _append(events_file(), row, EVENT_MAX_ROWS, timedelta(days=EVENT_MAX_AGE_DAYS), moment)


def count_events(events: List[Dict[str, Any]], marker: Dict[str, Any],
                 end: datetime) -> Dict[str, Optional[int]]:
    """``{"gate_reds", "steers"}`` for the lane ``marker`` describes, over ``[started_at, end]``.

    Gate reds are the non-zero ``gate`` runs in the lane's working tree; steers are the events carrying
    the lane's session id. A count the marker cannot establish (no working-tree key, no session id) is
    None, never zero.
    """
    start = parse_ts(marker.get("started_at"))
    if start is None:
        return {"gate_reds": None, "steers": None}
    sid = marker.get("owner_session_id") or ""
    key = marker.get("checkout_key") or ""
    reds = steers = 0
    for event in events:
        stamp = parse_ts(event["ts"])
        if stamp is None or not start <= stamp <= end:
            continue
        if (event.get("kind") == KIND_GATE and event.get("label") == "gate" and event.get("exit") != 0
                and key and event.get("checkout_key") == key):
            reds += 1
        elif event.get("kind") == KIND_STEER and sid and event.get("sid") == sid:
            steers += 1
    return {"gate_reds": reds if key else None, "steers": steers if sid else None}


def build_row(marker: Dict[str, Any], dispatch: Optional[Dict[str, Any]], events: List[Dict[str, Any]],
              outcome: str, now: Optional[datetime] = None, reason: Optional[str] = None) -> Dict[str, Any]:
    """The finished-lane row for an active-issue ``marker``.

    ``dispatch`` is the chief's mark for the lane's session (``agent`` and ``model`` as dispatched), None
    for a lane the chief did not start; both then read ``unknown``, never a guess. ``ValueError`` when the
    marker has no usable start time, because a duration cannot be stated without one.
    """
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}, got {outcome!r}")
    if reason is not None and reason not in REASONS:
        raise ValueError(f"reason must be one of {', '.join(REASONS)}, got {reason!r}")
    end = now or utc_now()
    start = parse_ts(marker.get("started_at"))
    if start is None:
        raise ValueError("the marker has no started_at, so the lane's minutes are unknown")
    dispatch = dispatch or {}
    row: Dict[str, Any] = {
        "ts": iso_z(end),
        "repo": marker.get("repo") or UNKNOWN,
        "issue": marker.get("number"),
        "agent": dispatch.get("agent") or UNKNOWN,
        "model": dispatch.get("model") or UNKNOWN,
        "minutes": round(max((end - start).total_seconds(), 0.0) / 60, 1),
        "outcome": outcome,
    }
    if reason and outcome != MERGED:
        row["reason"] = reason
    row.update(count_events(events, marker, end))
    return row


def append_log_row(row: Dict[str, Any], path: Optional[Path] = None) -> None:
    """Add one finished-lane row to the log."""
    now = utc_now()
    _append(path or log_file(), row, LOG_MAX_ROWS, None, now)
