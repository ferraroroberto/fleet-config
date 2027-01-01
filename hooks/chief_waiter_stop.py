"""Stop hook: the chief may not end a turn with work in flight and no waiter armed.

The chief's wake-up is a one-shot background waiter it relaunches at the end of
every turn; a turn that ends without one silently ends all supervision, and a
finished lane then sits unnoticed until a human looks at the Board. Re-arming
was a prose rule the model had to remember on every turn. This is the
mechanism: refuse the turn end through `_lib.block()` when something the chief
supervises is running and no waiter heartbeat is live.

"Something is running" is a chief-managed lane whose Board row says `working`
(read from `sessions-state.json` + `chief-managed.json`, no network), else a
running fleet-wide job (one `chief_ops.py fleet-jobs` read). "A waiter is armed"
is a live file in `state_dir()/chief-waiters/` (written by
`skills/_lib/chief/waiter_heartbeat.py`): its `expected_end` is ahead and, when
it records a pid, that process is alive.

Cheapest check first, so every other session pays almost nothing:

1. a print-mode / scheduled child, or a turn already continuing after a refusal
   (`stop_hook_active`), is allowed before any file is read -- a headless
   `claude -p` has no waiter to arm and must never be held open;
2. a session that is not the chief (`sessions-state.json` row named `chief`) is
   allowed with one small file read -- unless it is a chief-dispatched lane
   ending its turn with its own background task still running, which
   `lane_background.stop_refusal` holds once (one read of its own transcript),
   or over its context threshold, which `lane_compact.stop_refusal` holds once
   for a handoff and a compaction (a few small local reads, no network);
3. only the chief reaches the context gate (hold the turn end once per window
   when its context is at or over the compact threshold), the heartbeat read,
   the lane read and, when it is about to be refused, the launcher reads
   (`wake`, `fleet-jobs`).

The context gate replaces a skill step the chief kept skipping: it asks
`chief_ops.py compact-due` (the line `chief_ops.py inbox` prints too) and holds
the turn end only on `COMPACT_DUE percent=.. threshold=..`; "not due", "off" and
"unknown" allow, and unknown is logged, never reported as fine. Two markers in
the hooks state dir debounce it to one hold per window so it can never loop:
`chief-compact-nudge` (written here) and `chief-compact-queued` (written by
`chief_ops.py self-compact`; the compaction runs when the turn ends, while the
percentage is still over the threshold).

The idle-slot gate comes right after it: `chief_ops.py slots-idle` prints
`SLOTS_IDLE=<n|unknown|0|off>` (the last drain's line when under two minutes old, else a live
count) and `SLOTS_COVERED=<id>` when an open `plan ask --id slots-idle` answers for it, or when
The owner removed that ask with `plan dismiss` and the idle count has not changed since. A count
above zero, or `unknown`, with no cover holds the turn end once per ten minutes
(`chief-slots-nudge`), so the chief can only end the turn by filling the slot or asking the owner.
At worker cap 0 (ad-hoc mode) `slots-idle` prints `SLOTS_IDLE=0`, so nothing holds; with the
launcher's `chief_ask_when_lane_free` not on it prints `SLOTS_IDLE=off reason=ask-off` for slots
nothing queued can fill, which allows too.
It runs before the waiter check because an armed waiter says nothing about idle slots.

It fails open everywhere it cannot establish a fact -- an unreadable session
state, an unreachable launcher -- and says so in the log; the launcher's
doorbell or fallback ring (`wake` -> `WAKE=doorbell` or `WAKE=launcher`) needs no
waiter, so it is allowed too.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib  # noqa: E402
import chief_handover_sessionstart  # noqa: E402
import lane_background  # noqa: E402
import lane_compact  # noqa: E402
import notify_on_idle  # noqa: E402
import session_state  # noqa: E402

logger = logging.getLogger("fleet_hooks")

WAITERS_DIRNAME = "chief-waiters"
MANAGED_FILENAME = "chief-managed.json"
WORKING = "working"
# A `working` row is stamped at prompt submit only; a lane whose process died
# without a SessionEnd would otherwise hold the chief open for the 24h prune.
LANE_WORKING_MAX_AGE = timedelta(hours=12)
REFUSAL = ("No waiter armed while lanes are live: launch the poll (run_in_background) "
           "before ending the turn.")
COMPACT_NUDGE_MARKER = "chief-compact-nudge"
COMPACT_QUEUED_MARKER = "chief-compact-queued"
# The hold window when the launcher's `chief_hold_minutes` cannot be read; equals
# skills/_lib/chief/timings.py's default (hooks do not import skills).
COMPACT_DEBOUNCE_S = 600
SLOTS_NUDGE_MARKER = "chief-slots-nudge"
_HOLD_IN_USE = re.compile(r"hold=(\d+)m\(")
_COMPACT_DUE = re.compile(r"^COMPACT_DUE percent=(\d+) threshold=(\d+)\s*$")
_PROBE_TIMEOUT_S = 25.0


def _parse_stamp(value: object) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def live_waiter(now: datetime, waiters_dir: Optional[Path] = None) -> bool:
    """Is any waiter heartbeat live? Unreadable or malformed files do not count."""
    directory = waiters_dir or _lib.state_dir() / WAITERS_DIRNAME
    try:
        entries = list(directory.glob("*.json"))
    except OSError:
        return False
    for entry in entries:
        try:
            row = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        end = _parse_stamp(row.get("expected_end")) if isinstance(row, dict) else None
        if end is None or end < now:
            continue
        pid = row.get("pid")
        if isinstance(pid, int) and not isinstance(pid, bool) and not lane_compact.pid_alive(pid):
            continue
        return True
    return False


def _read_json_dict(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def working_lanes(now: datetime) -> Optional[Set[str]]:
    """Launcher ids of chief-managed lanes currently `working`; None when unreadable."""
    managed = _read_json_dict(_lib.state_dir() / MANAGED_FILENAME)
    rows = _read_json_dict(session_state.state_file())
    if managed is None or rows is None:
        return None
    lanes: Set[str] = set()
    for row in rows.values():
        if not isinstance(row, dict) or row.get("status") != WORKING:
            continue
        sid = row.get("launcher_session_id")
        stamp = _parse_stamp(row.get("updated_at"))
        if sid in managed and stamp is not None and now - stamp <= LANE_WORKING_MAX_AGE:
            lanes.add(str(sid))
    return lanes


def _chief_ops(*args: str) -> Optional[str]:
    """stdout of a `chief_ops.py` read, or None when it could not run or answer."""
    if not notify_on_idle.CHIEF_OPS_PYTHON.is_file() or not notify_on_idle.CHIEF_OPS.is_file():
        logger.warning("chief_waiter_stop: chief_ops.py or its venv is missing -- allowing the turn end")
        return None
    try:
        proc = subprocess.run(
            [str(notify_on_idle.CHIEF_OPS_PYTHON), str(notify_on_idle.CHIEF_OPS), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, creationflags=_lib.NO_WINDOW,
            cwd=str(notify_on_idle.FLEET_CONFIG_ROOT), timeout=_PROBE_TIMEOUT_S, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("chief_waiter_stop: `chief_ops.py %s` failed to run (%s) -- allowing the turn end", args[0], exc)
        return None
    return proc.stdout


def fleet_job_running() -> Optional[bool]:
    """True/False from the jobs API; None (logged) when it could not be read."""
    out = _chief_ops("fleet-jobs")
    line = next((l for l in (out or "").splitlines() if l.startswith("FLEET_JOBS=")), "")
    value = line.partition("=")[2].split()[0] if line else ""
    if value.isdigit():
        return int(value) > 0
    logger.warning("chief_waiter_stop: running fleet jobs unknown (%s) -- allowing the turn end", line or "no answer")
    return None


# `WAKE=doorbell`: the doorbell rings the chief; `WAKE=launcher`: the launcher's
# own fallback ring does. Either wakes it with no waiter; `WAKE=waiter` needs one.
_NO_WAITER_PREFIXES = ("WAKE=doorbell", "WAKE=launcher")


def launcher_wakes() -> bool:
    """The launcher's doorbell or fallback ring wakes the chief with no waiter; unknown means arm one."""
    out = _chief_ops("wake") or ""
    return any(l.startswith(_NO_WAITER_PREFIXES) for l in out.splitlines())


def hold_window_s() -> float:
    """The hold window in seconds: the launcher's `chief_hold_minutes`, else `COMPACT_DEBOUNCE_S`.

    Read through `chief_ops.py timings`, which already degrades an unreadable setting to its default and says so;
    only a verb that did not run at all is logged here.
    """
    out = _chief_ops("timings")
    match = _HOLD_IN_USE.search(out or "")
    if match is None:
        logger.warning("chief_waiter_stop: hold window not read (%s) -- using %ss", (out or "no answer").strip()[:80],
                       COMPACT_DEBOUNCE_S)
        return float(COMPACT_DEBOUNCE_S)
    return int(match.group(1)) * 60.0


def _marker_recent(now: float, *paths: Path) -> bool:
    """Is any marker younger than the hold window? The window is read only once a marker exists to compare."""
    ages = []
    for path in paths:
        try:
            ages.append(now - path.stat().st_mtime)
        except OSError:
            continue
    return bool(ages) and min(ages) < hold_window_s()


def _write_marker(name: str, clock: float) -> bool:
    """Stamp a hold's debounce marker; False (logged) when it cannot be written.

    Without the marker every turn end would hold again, so the caller skips the hold rather than risk a loop.
    """
    state = _lib.state_dir()
    try:
        state.mkdir(parents=True, exist_ok=True)
        (state / name).write_text(str(int(clock)), encoding="utf-8")
    except OSError as exc:
        logger.warning("chief_waiter_stop: cannot write %s (%s) -- allowing the turn end", name, exc)
        return False
    return True


def compact_refusal(now: Optional[float] = None) -> Optional[str]:
    """The message that holds the chief's turn end at the compact threshold, or None."""
    clock = time.time() if now is None else now
    state = _lib.state_dir()
    if _marker_recent(clock, state / COMPACT_NUDGE_MARKER, state / COMPACT_QUEUED_MARKER):
        return None
    line = next((l for l in (_chief_ops("compact-due") or "").splitlines() if l.startswith("COMPACT_")), "")
    match = _COMPACT_DUE.match(line)
    if match is None:
        if not line.startswith(("COMPACT_NOT_DUE", "COMPACT_OFF")):
            logger.warning("chief_waiter_stop: context use unknown (%s) -- allowing the turn end", line or "no answer")
        return None
    if not _write_marker(COMPACT_NUDGE_MARKER, clock):
        return None
    percent, threshold = match.groups()
    return (f"Context is at {percent}% (compact threshold {threshold}%). At this quiet point refresh the "
            "handover log (`chief_ops.py handover append`) and the plan, then run `chief_ops.py wake` and "
            "`chief_ops.py self-compact`, and end the turn on COMPACT_QUEUED. If a steer or decision is "
            "mid-flight, finish it first.")


def slots_refusal(now: Optional[float] = None) -> Optional[str]:
    """The message that holds the chief's turn end while worker slots sit idle, or None.

    Reads `chief_ops.py slots-idle`: `SLOTS_IDLE=<n>` above zero, or `unknown`, holds unless
    `SLOTS_COVERED=` says an open `plan ask` answers for it. `0` (cap full, or cap 0) and `off` (auto-drain off, or `reason=ask-off`) allow. No
    answer at all allows, logged: this hook cannot hold on a fact it never established.
    """
    clock = time.time() if now is None else now
    state = _lib.state_dir()
    if _marker_recent(clock, state / SLOTS_NUDGE_MARKER):
        return None
    lines = (_chief_ops("slots-idle") or "").splitlines()
    idle = next((l for l in lines if l.startswith("SLOTS_IDLE=")), "")
    words = idle[len("SLOTS_IDLE="):].split()
    value = words[0] if words else ""
    if value == "off" or (value.isdigit() and int(value) == 0):
        return None
    if value != "unknown" and not value.isdigit():
        logger.warning("chief_waiter_stop: idle slots not established (%s) -- allowing the turn end", idle or "no answer")
        return None
    if any(l.startswith("SLOTS_COVERED=") for l in lines):
        return None
    if not _write_marker(SLOTS_NUDGE_MARKER, clock):
        return None
    no_brief = _no_brief_note(lines)
    what = "An idle-slot count that cannot be read is not fine" if value == "unknown" else f"{value} worker slot(s) idle"
    return (f"{what} ({idle.strip()}) and no open `plan ask --id slots-idle` covers it. Fill the slot before "
            "ending the turn: take the next agreed item (an umbrella's open rows, a pending wave), file any "
            "missing per-repo issue with a brief, `plan add` it (`--children` expands an umbrella), then run "
            "`chief_ops.py drain` again. Only when no agreed work is left, file `plan ask --id slots-idle` "
            "with candidates for the owner." + no_brief)


def _no_brief_note(lines: List[str]) -> str:
    """The sentence naming queued rows drain can never start, or "" when `slots-idle` reports none."""
    line = next((l for l in lines if l.startswith("NO_BRIEF=")), "")
    value, _, detail = line[len("NO_BRIEF="):].partition(" ")
    if value == "unknown":
        return " Whether queued rows are missing a brief is unknown (" + detail + ")."
    if not value.isdigit() or int(value) == 0:
        return ""
    return (f" {value} queued row(s) have no readable brief, so drain never starts them "
            f"({detail.removeprefix('refs=')}): `plan set <ref> --brief <path>` or park them.")


def lane_hold(payload: Dict[str, Any]) -> None:
    """Hold a chief-dispatched lane's turn end while its own background work runs
    (`lane_background`), else for its handoff-then-compact (`lane_compact`).

    Background work goes first: a lane must read its gate before it compacts.
    On Antigravity the background hold is not needed (agy wakes the lane when
    its task finishes) and the handoff comes back through a hold of its own,
    because agy fires no `SessionStart` after `/compact`. Any failure in any
    path allows the turn end: this hook runs at every session's turn end fleet-wide.
    """
    if _lib.payload_agent(payload) == "antigravity":
        checks = (("lane resume", lane_compact.resume_refusal), ("lane compact", lane_compact.stop_refusal))
    else:
        checks = (("background task", lane_background.stop_refusal), ("lane compact", lane_compact.stop_refusal))
    for name, check in checks:
        try:
            message = check(payload)
        except Exception as exc:  # noqa: BLE001 -- fail open, never break a turn end
            logger.warning("chief_waiter_stop: %s check failed (%s) -- allowing the turn end", name, exc)
            continue
        if message:
            _lib.block(message)


def main() -> None:
    payload = _lib.read_stdin_json()
    if (os.environ.get(_lib.ENTRYPOINT_ENV_VAR, "").strip().lower().startswith("sdk")
            or _lib.is_scheduled_run() or payload.get("stop_hook_active")):
        _lib.allow()

    chief = chief_handover_sessionstart.is_chief_session(payload)
    if chief is None:
        logger.warning("chief_waiter_stop: %s unreadable -- chief-ness unknown, allowing the turn end",
                       session_state.state_file())
    if not chief:
        lane_hold(payload)
        _lib.allow()

    compact_message = compact_refusal()
    if compact_message:
        _lib.block(compact_message)

    slots_message = slots_refusal()
    if slots_message:
        _lib.block(slots_message)

    now = datetime.now(timezone.utc)
    if live_waiter(now):
        _lib.allow()

    lanes = working_lanes(now)
    if lanes is None:
        logger.warning("chief_waiter_stop: lane state unreadable -- allowing the turn end")
        _lib.allow()
    if not lanes and not fleet_job_running():
        _lib.allow()
    if launcher_wakes():
        _lib.allow()
    _lib.block(REFUSAL)


if __name__ == "__main__":
    main()
