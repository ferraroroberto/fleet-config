"""Chief-managed session marker.

`chief_ops.py dispatch` writes a marker here immediately after spawning a
worker session, and the launcher writes or removes one when the owner hands a
session to the chief or releases it, so the hooks can tell a chief-dispatched worker apart from a
human-started one, and the chief's commands can count it against the repo it
was dispatched for. A different concern from `active_issue.py`'s
issue-branch lifecycle (this is session identity, keyed by session id, not
by repo#issue), so a separate state file rather than overloading that schema
— but the same I/O idiom (24h TTL prune, atomic temp-file replace, a lock dir
serializing the read-modify-write) is reused directly from
`fleet_core.state_rows`, since concurrent dispatches are exactly the race
that module's locking already solves.

The file self-heals on write (`mark` prunes old rows and replaces a corrupt
file). A marker that outlives its session is harmless: no reader trusts it as
proof a session is alive.

Skills code reads it through `read_marks` only, which reports an unreadable
file as `None` with the reason, never as empty. Hooks keep their own read
logic per the hooks/skills_lib tree-independence convention
(`hooks/notify_on_idle.chief_managed_row()` and `hooks/chief_waiter_stop.py`),
so a change to the file's shape has to reach those too.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fleet_core import state_rows  # noqa: E402

STATE_FILENAME = "chief-managed.json"
STAMP_FIELD = "dispatched_at"


def state_file() -> Path:
    return state_rows.state_file(STATE_FILENAME)


def read_marks(path: Optional[Path] = None) -> Tuple[Optional[Dict[str, Any]], str]:
    """The marks (`session_id -> {"repo", "number", ...}`) and why they could not be read.

    A missing file is no marks (nothing dispatched yet); an unreadable or
    malformed one is `(None, reason)`.
    """
    return state_rows.read_rows_checked(path or state_file())


def mark(
    sid: str,
    repo: str,
    number: int,
    *,
    dispatch_id: Optional[str] = None,
    agent: Optional[str] = None,
    model: Optional[str] = None,
    weight: Optional[str] = None,
    now: Optional[datetime] = None,
    path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Record `sid` as chief-managed. Returns the row written.

    `agent` and `model` say what the lane was dispatched on; the lane log reads them at the merge.
    `weight` is the admission weight given to dispatch, which admission counts the lane by.

    `dispatch_id` is the per-dispatch handle
    `hooks/chief_inbox.py` copies into every mailbox event; a row without
    one (a launcher-direct dispatch) yields `dispatch_id: null` events.
    """
    if not sid.strip():
        raise ValueError("sid must not be empty")
    target = path or state_file()
    moment = now or state_rows.utc_now()
    row: Dict[str, Any] = {
        "repo": repo,
        "number": number,
        STAMP_FIELD: state_rows.iso_z(moment),
    }
    if dispatch_id:
        row["dispatch_id"] = dispatch_id
    if agent:
        row["agent"] = agent
    if model:
        row["model"] = model
    if weight:
        row["weight"] = weight
    with state_rows.state_lock(target):
        rows = state_rows.prune_rows(state_rows.read_rows(target), stamp_field=STAMP_FIELD, now=moment)
        rows[sid] = row
        state_rows.write_rows(target, rows)
    return row


def unmark(sid: str, *, path: Optional[Path] = None) -> bool:
    """Remove `sid`'s marker; whether there was one. Other rows stay as they are.

    An unreadable file raises `ValueError` and is left alone, unlike `mark`, which
    replaces it: "could not read" must never pass for "no longer managed".
    """
    if not sid.strip():
        raise ValueError("sid must not be empty")
    target = path or state_file()
    with state_rows.state_lock(target):
        rows, error = state_rows.read_rows_checked(target)
        if rows is None:
            raise ValueError(error)
        if sid not in rows:
            return False
        del rows[sid]
        state_rows.write_rows(target, rows)
    return True


def _main(argv: Optional[list[str]] = None) -> int:
    """Minimal CLI so a caller outside this tree (app-launcher, a different
    repo) can write a marker via subprocess instead of importing across the
    repo boundary -- the same hooks/skills_lib tree-independence convention
    the module docstring describes for the read side.

    ``mark <sid> <repo> <number>`` mirrors `chief_ops.py cmd_dispatch`'s
    existing best-effort call so both the CLI dispatch path and a direct
    launcher-endpoint dispatch land in the same state file the same way.
    ``unmark <sid>`` prints ``UNMARKED`` or, with no such row, ``NOT_MARKED``
    (exit 0 both); an unreadable file is ``ERROR=`` and exit 1.
    """
    import argparse

    parser = argparse.ArgumentParser(prog="chief_managed.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    mark_parser = sub.add_parser("mark", help="record sid as chief-managed")
    mark_parser.add_argument("sid")
    mark_parser.add_argument("repo")
    mark_parser.add_argument("number", type=int)
    unmark_parser = sub.add_parser("unmark", help="remove sid's chief-managed mark")
    unmark_parser.add_argument("sid")
    args = parser.parse_args(argv)

    try:
        if args.cmd == "unmark":
            print(f"{'UNMARKED' if unmark(args.sid) else 'NOT_MARKED'} sid={args.sid}")
            return 0
        mark(args.sid, args.repo, args.number)
    except (ValueError, OSError) as exc:
        print(f"ERROR={exc}", file=sys.stderr)
        return 1
    print(f"MARKED sid={args.sid} repo={args.repo} number={args.number}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
