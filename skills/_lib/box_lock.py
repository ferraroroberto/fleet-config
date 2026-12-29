"""Box-wide advisory lock that keeps CPU-burn proofs and gate runs apart.

A red-under-load proof (``tests/_lib/cpu_burn.py``) saturates the shared box,
and a browser e2e gate running at the same time goes red on timeouts that have
nothing to do with its diff. Many gates may run together, but a burn must run
alone: gates take this lock in **shared** mode, a burn takes it **exclusive**.

The lock is a directory under the hooks-state root (``box-load-lock/``) with
one marker file per holder, ``<mode>.<pid>.<token>.json``, holding pid, repo,
mode and start time. Mode and pid live in the filename so deciding who holds
the lock is a directory listing, never a file read that could race the
holder's own write. Acquiring writes the marker *first* and then looks for a
conflicting holder, backing off (marker removed, jittered retry) if one is
there, so two racing acquirers can both back off but never both proceed.

The lock is **fair**: an acquirer that finds it busy takes a numbered queue
ticket (``wait.<mode>.<pid>.<ns>.<token>.json``) and keeps it until it holds
the lock or gives up. Every acquirer defers to an older ticket whose mode
conflicts with its own, and one without a ticket counts as newest. So a holder
that releases and immediately asks again (the perf sweep, one app after the
next) finds the waiting gate ahead of it and the gate gets the gap. A ticket
whose pid is confirmed gone is reclaimed like a dead holder; an unsettled pid
keeps its place.

A marker whose pid is confirmed gone is reclaimed: a crashed burn or gate
frees the lock on the next look. A pid whose state cannot be established, or a
lock directory that cannot be listed, counts as **held**: an unknown state is
never treated as free. Waiting is bounded; on timeout the caller gets
``BoxLockTimeout`` naming the holders, never an indefinite hang. A timeout
means the lock stayed busy, not that the gate failed: ``run`` reports it as an
``UNKNOWN`` line with exit 3, and the gate's own verdict is not established.

Windows refuses to delete a file another process has open, and every look opens
the markers to read them. So a delete is retried for a short time and logged
when it still fails. A marker left behind anyway blocks nobody for long: its own
process ignores and removes it on the next look, and the others stop counting
it once that process is back in the queue.

A shared holder names its marker in ``HOLDER_ENV`` for the processes it starts. While
that marker is live, such a process gets the shared lock at once: a queued burn already
waits for the parent, so waiting for the burn would block all three.

A **counted** acquire (``limit``) admits at most that many holders at once and
defers to every older ticket. ``port_sampler/guard.py`` uses it, in a folder of
its own, to queue whole gates.

The lock is advisory and machine-local. CLI, for gates outside this repo:

    python skills/_lib/box_lock.py run --mode shared --repo <name>
                                       [--timeout-minutes M] -- <gate command>
    python skills/_lib/box_lock.py status

``run`` exits with the command's own code, or 3 (``UNKNOWN``, the command never
ran) when the lock could not be taken in time. ``status`` lists live holders.

stdlib only.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import random
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Set

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fleet_core import runtime_files  # noqa: E402
from fleet_core.hooks_state import atomic_write_text, state_dir  # noqa: E402
from fleet_core.state_rows import pid_state  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402

LOCK_DIRNAME = "box-load-lock"
SHARED = "gate"
EXCLUSIVE = "burn"
MODES = (SHARED, EXCLUSIVE)
# A gate takes minutes and a burn proof up to its burners' self-exit deadline,
# so half an hour covers a normal wait while still ending a stuck one.
DEFAULT_TIMEOUT_MINUTES = 30.0
POLL_SECONDS = 5.0
# How often a waiter repeats its "waiting on ..." line, so a long wait shows
# it is alive without flooding the log.
REPORT_EVERY_SECONDS = 60.0
TIMEOUT_EXIT = 3
# A reader has a marker open for milliseconds; two seconds of tries also covers a loaded box.
DELETE_TRIES = 20
DELETE_RETRY_SECONDS = 0.1
# A process taking the lock has its marker and its ticket side by side for an instant. Only a marker
# older than this next to a ticket is a leftover; a younger one may be a grant and stays held.
LEFTOVER_AFTER_SECONDS = 10.0
QUEUE = "wait"
# The marker name of the shared holder that started this process.
HOLDER_ENV = "FLEET_BOX_LOCK_HOLDER"

log = logging.getLogger(__name__)

# Files this process has given up but could not delete.
_undeleted: Set[Path] = set()


class BoxLockTimeout(RuntimeError):
    """The lock was not free (or its state not readable) before the deadline."""


def lock_dir() -> Path:
    return state_dir() / LOCK_DIRNAME


def _parse_marker(name: str) -> Optional[Dict[str, object]]:
    parts = name.split(".")
    if len(parts) != 4 or parts[0] not in MODES or not parts[1].isdigit() or parts[3] != "json":
        return None
    return {"mode": parts[0], "pid": int(parts[1]), "name": name}


def _parse_ticket(name: str) -> Optional[Dict[str, object]]:
    parts = name.split(".")
    if (len(parts) != 6 or parts[0] != QUEUE or parts[1] not in MODES
            or not parts[2].isdigit() or not parts[3].isdigit() or parts[5] != "json"):
        return None
    return {"mode": parts[1], "pid": int(parts[2]), "ns": int(parts[3]), "name": name, "queued": True}


def _describe(holder: Dict[str, object], folder: Path) -> Dict[str, object]:
    """Add repo and start time from the marker body, best effort (display only)."""
    try:
        body = json.loads((folder / str(holder["name"])).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        body = {}
    if not isinstance(body, dict):
        body = {}
    return {**holder, "repo": body.get("repo", "?"), "started": body.get("started", "?")}


def _delete(path: Path) -> None:
    """Delete one of this process's own files, retrying while another process has it open."""
    for attempt in range(DELETE_TRIES):
        if attempt:
            time.sleep(DELETE_RETRY_SECONDS)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            error = exc
        else:
            _undeleted.discard(path)
            return
    _undeleted.add(path)
    log.warning("⚠️ box lock: could not delete %s after %d tries (%s); this process retries on its next look",
                path.name, DELETE_TRIES, error)


def _sweep_undeleted() -> None:
    for path in list(_undeleted):
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
            _undeleted.discard(path)


def _is_leftover(marker: Path) -> bool:
    """Is this marker of a queued process too old to be a grant in progress? Unreadable is no: held."""
    try:
        return time.time() - marker.stat().st_mtime > LEFTOVER_AFTER_SECONDS
    except OSError:
        return False


def _scan(folder: Path, probe: Callable[[int], Optional[bool]]) -> Optional[tuple]:
    """``(live holders, live queue tickets oldest first)``, or ``None`` when unlistable.

    A marker or ticket whose pid is confirmed gone is reclaimed (unlinked). A pid
    the probe cannot settle stays: unknown is held, never free. A file this process
    already gave up is skipped, and so is the leftover marker of a queued process.
    """
    _sweep_undeleted()
    try:
        names = [entry.name for entry in folder.iterdir()]
    except FileNotFoundError:
        return [], []
    except OSError:
        return None
    live, queue = [], []
    for name in names:
        entry = _parse_marker(name) or _parse_ticket(name)
        if entry is None or folder / name in _undeleted:
            continue
        if probe(int(entry["pid"])) is False:
            with contextlib.suppress(OSError):
                (folder / name).unlink()
            continue
        (queue if entry.get("queued") else live).append(_describe(entry, folder))
    queue.sort(key=lambda t: (t["ns"], t["name"]))
    waiting = {t["pid"] for t in queue}
    live = [h for h in live if h["pid"] not in waiting or not _is_leftover(folder / str(h["name"]))]
    return live, queue


def holders(folder: Optional[Path] = None,
            probe: Callable[[int], Optional[bool]] = pid_state) -> Optional[List[Dict[str, object]]]:
    """Live holders of the lock, or ``None`` when the directory can't be listed."""
    scanned = _scan(folder or lock_dir(), probe)
    return None if scanned is None else scanned[0]


def _conflicts(mode: str, live: List[Dict[str, object]], own: str) -> List[Dict[str, object]]:
    others = [h for h in live if h["name"] != own]
    if mode == EXCLUSIVE:
        return others
    return [h for h in others if h["mode"] == EXCLUSIVE]


def _older(queue: List[Dict[str, object]], ticket: Optional[str]) -> List[Dict[str, object]]:
    """Queued tickets older than ``ticket``: all of them for an acquirer that has not queued yet."""
    older = []
    for entry in queue:
        if entry["name"] == ticket:
            break
        older.append(entry)
    return older


def _blockers(mode: str, live: List[Dict[str, object]], queue: List[Dict[str, object]], own: str,
              ticket: Optional[str], limit: Optional[int]) -> List[Dict[str, object]]:
    """The holders and older tickets an acquirer must wait for; with ``limit``, mode does not matter."""
    older = _older(queue, ticket)
    if limit is None:
        return _conflicts(mode, live, own) + _conflicts(mode, older, "")
    others = [h for h in live if h["name"] != own]
    return (others if len(others) >= limit else []) + older


def _inside_holder(live: List[Dict[str, object]]) -> bool:
    """Did a shared holder that still holds this lock start this process?"""
    name = os.environ.get(HOLDER_ENV)
    return any(h["name"] == name and h["mode"] == SHARED for h in live)


@contextlib.contextmanager
def _named_to_children(marker: Path) -> Iterator[None]:
    before = os.environ.get(HOLDER_ENV)
    os.environ[HOLDER_ENV] = marker.name
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(HOLDER_ENV, None)
        else:
            os.environ[HOLDER_ENV] = before


def counted_blockers(limit: int, folder: Path,
                     probe: Callable[[int], Optional[bool]] = pid_state) -> Optional[List[Dict[str, object]]]:
    """What a counted acquire would wait for if it asked now, taking nothing; ``None`` when unreadable."""
    scanned = _scan(folder, probe)
    return None if scanned is None else _blockers(SHARED, *scanned, "", None, limit)


def describe_holders(live: Optional[List[Dict[str, object]]]) -> str:
    if live is None:
        return "the lock state could not be read (treated as held)"
    if not live:
        return "no holders"
    return "; ".join(
        f"{'queued ' if h.get('queued') else ''}{h['mode']} pid {h['pid']} ({h['repo']}, since {h['started']})"
        for h in live)


def write_marker(mode: str, repo: str, folder: Path) -> Optional[Path]:
    """Write this process's holder marker without looking for a conflict; ``None`` if it cannot be written."""
    marker = folder / f"{mode}.{os.getpid()}.{uuid.uuid4().hex}.json"
    try:
        runtime_files.make_dirs(folder, parents=True, exist_ok=True)
        atomic_write_text(marker, json.dumps({
            "pid": os.getpid(), "repo": repo, "mode": mode,
            "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }))
    except OSError:
        return None
    return marker


def try_acquire(mode: str, repo: str, folder: Optional[Path] = None,
                probe: Callable[[int], Optional[bool]] = pid_state,
                ticket: Optional[str] = None, limit: Optional[int] = None) -> tuple:
    """One attempt: ``(marker_path, None)`` on success, ``(None, blockers)`` if not.

    ``blockers`` is the conflicting holders plus the older queued tickets this
    acquirer defers to, or ``None`` for an unreadable lock state. ``ticket`` is
    the caller's own queue ticket name from ``enqueue``, if it has one. The own
    marker is written before the look and removed again on a conflict, so a
    racing acquirer always sees it. With ``limit`` the acquire is counted: up to
    that many holders run together.
    """
    if mode not in MODES:
        raise ValueError(f"unknown lock mode {mode!r}")
    folder = folder or lock_dir()
    marker = write_marker(mode, repo, folder)
    if marker is None:
        return None, None
    scanned = _scan(folder, probe)
    blockers = None if scanned is None else _blockers(mode, *scanned, marker.name, ticket, limit)
    # No burn can hold the lock beside a live parent: an exclusive marker seen here is one about to back off.
    if blockers == [] or (scanned and mode == SHARED and limit is None and _inside_holder(scanned[0])):
        return marker, None
    release(marker)
    return None, blockers


def enqueue(mode: str, repo: str, folder: Optional[Path] = None,
            now_ns: Callable[[], int] = time.time_ns) -> Optional[str]:
    """Take a queue ticket and return its file name, or ``None`` if it cannot be written.

    No ticket only costs the fairness: the caller still polls for the lock.
    """
    folder = folder or lock_dir()
    name = f"{QUEUE}.{mode}.{os.getpid()}.{now_ns()}.{uuid.uuid4().hex}.json"
    try:
        runtime_files.make_dirs(folder, parents=True, exist_ok=True)
        atomic_write_text(folder / name, json.dumps({
            "pid": os.getpid(), "repo": repo, "mode": mode,
            "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }))
    except OSError:
        return None
    return name


def dequeue(ticket: Optional[str], folder: Optional[Path] = None) -> None:
    if ticket is not None:
        _delete((folder or lock_dir()) / ticket)


def release(marker: Path) -> None:
    _delete(marker)


@contextlib.contextmanager
def held(mode: str, repo: str, timeout_minutes: float = DEFAULT_TIMEOUT_MINUTES,
         folder: Optional[Path] = None, poll_seconds: float = POLL_SECONDS,
         probe: Callable[[int], Optional[bool]] = pid_state,
         report: Callable[[str], None] = log.info,
         clock: Callable[[], float] = time.monotonic,
         sleep: Callable[[float], None] = time.sleep, limit: Optional[int] = None,
         admit: Callable[[], Optional[str]] = lambda: None, name: str = "box load lock",
         waiting: Callable[[], None] = lambda: None, since_ns: Optional[int] = None) -> Iterator[Path]:
    """Hold the lock in ``mode`` for the body, waiting at most ``timeout_minutes``.

    The first busy look queues a ticket (see the module doc), so the wait is in
    arrival order. Raises ``BoxLockTimeout`` when it is still held (or unreadable)
    at the deadline. ``clock`` and ``sleep`` are injectable so a wait is testable
    without real time. ``limit`` makes it a counted acquire. ``admit`` is asked
    once the lock is free and returns why the caller must still wait, or ``None``;
    the caller keeps its place in the queue meanwhile. ``name`` labels the lines.
    ``waiting`` runs before each sleep and may raise to give up the wait; a caller that
    comes back passes its first arrival as ``since_ns`` and gets its old place.
    """
    deadline = clock() + timeout_minutes * 60
    last_report = None
    ticket = None
    try:
        while True:
            marker, blockers = try_acquire(mode, repo, folder, probe, ticket, limit)
            refusal = None
            if marker is not None:
                refusal = admit()
                if refusal is None:
                    break
                release(marker)
            why = refusal or f"held by {describe_holders(blockers)}"
            if ticket is None:
                ticket = enqueue(mode, repo, folder, time.time_ns if since_ns is None else lambda: since_ns)
            now = clock()
            if now >= deadline:
                raise BoxLockTimeout(
                    f"{name}: no {mode} slot after {timeout_minutes:g} min -- {why}")
            if last_report is None or now - last_report >= REPORT_EVERY_SECONDS:
                report(f"ℹ️ {name}: waiting for a {mode} slot -- {why}")
                last_report = now
            waiting()
            sleep(min(poll_seconds * random.uniform(0.5, 1.5), max(0.0, deadline - now)))
    finally:
        dequeue(ticket, folder)
    try:
        with _named_to_children(marker) if mode == SHARED and limit is None else contextlib.nullcontext():
            yield marker
    finally:
        release(marker)


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="box_lock.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run", help="run a command holding the lock")
    run.add_argument("--mode", choices=("shared", "exclusive"), default="shared")
    run.add_argument("--repo", default=Path.cwd().name)
    run.add_argument("--timeout-minutes", type=float, default=DEFAULT_TIMEOUT_MINUTES)
    run.add_argument("command", nargs=argparse.REMAINDER)
    sub.add_parser("status", help="list live holders")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.action == "status":
        print(describe_holders(holders()), file=sys.stdout)
        return 0
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("no command given (put it after --)")
    program = shutil.which(command[0])
    if program is None:
        parser.error(f"command not found: {command[0]}")
    mode = SHARED if args.mode == "shared" else EXCLUSIVE
    try:
        with held(mode, args.repo, args.timeout_minutes):
            # A windowless child given no std handles writes to its own hidden
            # console, so the gate's output is handed over explicitly.
            sys.stdout.flush()
            sys.stderr.flush()
            # subprocess-timeout-exempt: foreground runner for the caller's own gate command, whose length is the caller's to set
            return subprocess.run([program, *command[1:]], stdout=sys.stdout.fileno(),
                                  stderr=sys.stderr.fileno(), creationflags=NO_WINDOW).returncode
    except BoxLockTimeout as exc:
        print(f"UNKNOWN box_load_lock: {exc}; the command did not run, this is not a failure of it",
              file=sys.stderr, flush=True)
        return TIMEOUT_EXIT


if __name__ == "__main__":
    sys.exit(main())
