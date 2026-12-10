"""The per-repo hold every chief dispatch takes before it reads the Board's repo occupancy.

The dispatch paths (`chief_ops.py dispatch`, `drain`, and `autopilot`, which the launcher's tick
runs) are separate processes. Each one reads occupancy and then posts the start, and the new lane is
not on the Board until the launcher spawns it. Two callers whose reads fall inside that window would
both see a free repo and start two lanes for one issue. The hold closes the window: one row per repo
in one state file, checked and taken under `state_lock` before the occupancy read, and kept until the
Board lists the new lane. A second caller finds the row and skips the repo with its own reason.

The lock covers only the read-check-write. The slow parts (the Board read, the start POST, the wait
for the listing) run outside it, the same split `owner_hold` uses. A row that is never released runs
out by age. A crashed caller may have sent its POST already, so its row is never reclaimed early.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Dict, Optional

from fleet_core import state_rows

from . import mailbox, rails, stop_mark

LOGGER = logging.getLogger(__name__)

HOLD_FILENAME = "chief-dispatch-holds.json"
# Long enough for a start POST that runs to its own 120 s timeout plus the spawn-settle window after
# it. `keep` restarts the clock once the POST answers, so a row ends one settle window after that.
HOLD_SECONDS = 2 * rails.SPAWN_SETTLE.total_seconds()
# How long a dispatch waits for the Board to list its new lane before it leaves the hold to run out.
# The launcher spawns the PTY before answering the POST, so the first read usually lists it.
LIST_WAIT_SECONDS = 20.0
LIST_POLL_SECONDS = 2.0

SKIP_LINE = "DISPATCH=skipped reason=repo-dispatch-in-flight"


def _key(repo: str) -> str:
    return repo.lower()


def _pending(row: Any, now: float) -> Optional[str]:
    """Why `row` still holds its repo, else None; ValueError for a row that cannot be read."""
    try:
        age = now - float(row["at"])
        ref, sid = str(row["ref"]), row.get("sid")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError(f"malformed hold row ({type(exc).__name__})") from exc
    if age >= HOLD_SECONDS:
        return None
    if sid and (mailbox.chief_inbox_dir() / stop_mark.STOPPED_STAMP.format(sid=sid)).exists():
        return None
    who = f"session {str(sid)[:8]}" if sid else "session not confirmed yet"
    return (f"{ref} ({who}) was started {max(int(age), 0)}s ago and the Board does not list it yet; "
            f"retry in {int(HOLD_SECONDS - age) + 1}s")


def take(repo: str, ref: str, token: str) -> Optional[str]:
    """Take `repo`'s hold for `ref` under this dispatch's `token`, or return why the dispatch must not go on.
    A hold file that cannot be read or written is a refusal, never a free repo."""
    path = state_rows.state_file(HOLD_FILENAME)
    try:
        with state_rows.state_lock(path):
            rows, error = state_rows.read_rows_checked(path)
            if rows is None:
                return f"repo dispatch hold not confirmed: {error}"
            now = time.time()
            try:
                busy = _pending(rows[_key(repo)], now) if _key(repo) in rows else None
            except ValueError as exc:
                return f"repo dispatch hold not confirmed: {repo} {exc}"
            if busy is not None:
                return f"repo busy: another dispatch for {repo} is in flight: {busy}"
            rows[_key(repo)] = {"at": now, "ref": ref, "sid": None, "pid": os.getpid(), "token": token}
            state_rows.write_rows(path, rows)
    except OSError as exc:  # a busy lock (TimeoutError) included: the hold is not taken
        return f"repo dispatch hold not confirmed: {path.name} not writable ({type(exc).__name__})"
    return None


def is_busy_refusal(reason: str) -> bool:
    """Whether a `take` refusal is another dispatch in flight, as opposed to an unreadable hold."""
    return reason.startswith("repo busy:")


def keep(repo: str, token: str, ref: str, sid: Optional[str]) -> None:
    """Restart `repo`'s hold once the start answered: `sid` names the lane, None an unconfirmed start.
    A failed write leaves the row `take` made, which holds on until it runs out."""
    _rewrite(repo, token, {"at": time.time(), "ref": ref, "sid": sid, "pid": os.getpid(), "token": token})


def release(repo: str, token: str) -> None:
    """Drop `repo`'s hold: nothing was spawned, or the Board now lists the lane."""
    _rewrite(repo, token, None)


def _rewrite(repo: str, token: str, row: Optional[Dict[str, Any]]) -> None:
    """Replace or drop this dispatch's own row. A row another dispatch has since taken is left alone."""
    path = state_rows.state_file(HOLD_FILENAME)
    try:
        with state_rows.state_lock(path):
            rows, error = state_rows.read_rows_checked(path)
            if rows is None:
                LOGGER.warning("⚠️ chief repo hold: %s unreadable, left as is (%s)", path.name, error)
                return
            current = rows.get(_key(repo))
            if not isinstance(current, dict) or current.get("token") != token:
                return
            if row is None:
                rows.pop(_key(repo), None)
            else:
                rows[_key(repo)] = row
            state_rows.write_rows(path, rows)
    except OSError as exc:
        # The row stays and runs out by age: a skip too long, never a second lane.
        LOGGER.warning("⚠️ chief repo hold: %s not updated (%s)", path.name, type(exc).__name__)


def await_listed(
    is_listed: Callable[[], Optional[bool]],
    *,
    wait_seconds: float = LIST_WAIT_SECONDS,
    poll_seconds: float = LIST_POLL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """True once `is_listed()` answers True within `wait_seconds`. A None answer (the Board was not
    read) counts as not listed yet; the hold then stays and runs out by age."""
    deadline = clock() + wait_seconds
    while True:
        if is_listed():
            return True
        if clock() >= deadline:
            return False
        sleep(poll_seconds)
