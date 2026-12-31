"""Move every plan row to where its live state puts it: the rules `chief_plan.update` applies on each write.

Pure on a loaded document and the `Facts` read before the lock. A fact that is absent changes nothing
about a row except its `live` text, which then says `unknown`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from . import conditions
from .facts import Facts, Issue, after_refs, row_ref
from .history import all_rows, split
from .holds import release
from .status import FINAL, MOVING, WAITING, QueueStatus

# Decision records and logs: something to read, never something a lane builds.
RECORD_LABELS = frozenset({"adr", "meta"})
NEEDS_OWNER = "needs-owner"
_OWNER_LABELS = frozenset({NEEDS_OWNER, "needs-validation"})
_MAX_AFTER = 200
# How the journal line for an issue closed as not planned starts; the `closed_at` backfill reads it.
NOT_PLANNED = "closed, not planned: "


@dataclass(frozen=True)
class Change:
    """One row the rules moved. `word` starts the printed line, `kind` and `text` are the journal's."""

    word: str
    ref: str
    detail: str
    kind: str
    text: str

    def line(self, prefix: str) -> str:
        return f"{prefix}_{self.word}={self.ref} {self.detail}"


def children(row: Dict[str, Any], facts: Facts) -> Dict[str, Optional[bool]]:
    """Each child of an umbrella, stored on the row or linked from its issue, and whether it is closed."""
    issue = facts.issue(row_ref(row))
    found: Dict[str, Optional[bool]] = {child: None for child in str(row.get("children") or "").split()}
    found.update(issue.children if issue else {})
    for child, closed in found.items():
        read = facts.issue(child)
        if closed is None and read is not None:
            found[child] = read.closed
    return found


def _is_closed(ref: str, by_ref: Dict[str, Dict[str, Any]], facts: Facts) -> Optional[bool]:
    row = by_ref.get(ref.lower())
    if row is not None and row["status"] in FINAL:
        return True
    issue = facts.issue(ref)
    return None if issue is None else issue.closed


def _cleared(gate: str, row: Dict[str, Any], by_ref: Dict[str, Dict[str, Any]], facts: Facts) -> Optional[bool]:
    """Whether `gate` is met; None when its state could not be read. An umbrella never clears itself."""
    if gate == conditions.CHILDREN:
        return False
    if gate == conditions.OWNER_CHECK:
        issue = facts.issue(row_ref(row))
        return None if issue is None else NEEDS_OWNER not in issue.labels
    if gate.startswith(conditions.DATE):
        return facts.today >= gate[len(conditions.DATE):]
    if gate.startswith(conditions.MACHINE):
        return None if facts.machines is None else facts.machines.get(gate[len(conditions.MACHINE):].lower())
    return _is_closed(gate, by_ref, facts)


def _why_cleared(gate: str) -> str:
    if gate == conditions.OWNER_CHECK:
        return "owner check cleared"
    if gate.startswith(conditions.DATE):
        return f"{gate} reached"
    if gate.startswith(conditions.MACHINE):
        return f"{gate} online"
    return f"blocker {gate} closed"


def _unblocked(ref: str, gate: str, why: str) -> Change:
    return Change("UNBLOCKED", ref, f"blocker={gate}", "note", f"unblocked: {ref} ({why})")


def _settle(doc: Dict[str, Any], facts: Facts) -> List[Change]:
    """Close out rows whose issue is closed, and drop the records."""
    changes: List[Change] = []
    kept: List[Dict[str, Any]] = []
    for row in doc["queue"]:
        ref = row_ref(row)
        issue: Optional[Issue] = None if row["status"] in FINAL else facts.issue(ref)
        if issue is not None and issue.closed:
            row["status"] = QueueStatus.MERGED if issue.completed else QueueStatus.CLOSED
            release(row)
            text = f"merged: {row['title']}" if issue.completed else f"{NOT_PLANNED}{row['title']}"
            changes.append(Change("CLOSED", ref, f"status={row['status']}",
                                  "merged" if issue.completed else "note", text[:200]))
        elif issue is not None and issue.labels & RECORD_LABELS:
            label = sorted(issue.labels & RECORD_LABELS)[0]
            changes.append(Change("DROPPED", ref, f"label={label}", "note",
                                  f"dropped from the plan: {ref} is a record ({label}), not work"))
            continue
        kept.append(row)
    doc["queue"][:] = kept
    return changes


def _strip_after(row: Dict[str, Any], by_ref: Dict[str, Dict[str, Any]], facts: Facts) -> List[str]:
    """Remove the `after` issues that closed; returns them."""
    done = [ref for ref in after_refs(row) if _is_closed(ref, by_ref, facts)]
    if done:
        left = [token for token in row["after"].split() if token not in done]
        if left:
            row["after"] = " ".join(left)
        else:
            row.pop("after")
    return done


def _queue_behind(row: Dict[str, Any], gate: str, by_ref: Dict[str, Dict[str, Any]], facts: Facts) -> bool:
    """Turn `blocked-by X` into `queued, after X` when X is itself queued or in a lane. The row leaves
    Blocked and still starts only once X is done."""
    blocker = by_ref.get(gate.lower())
    issue = facts.issue(gate)
    if blocker is None or blocker["status"] not in MOVING or issue is None or issue.labels & _OWNER_LABELS:
        return False
    if row_ref(row).lower() in {ref.lower() for ref in after_refs(blocker)}:
        return False  # each would wait on the other
    after = " ".join([*str(row.get("after") or "").split(), row_ref(blocker)])
    if len(after) > _MAX_AFTER:
        return False
    row["after"] = after
    return True


def _recompute(row: Dict[str, Any], by_ref: Dict[str, Dict[str, Any]], facts: Facts) -> Optional[Change]:
    """Apply the gate rules to one live row."""
    ref = row_ref(row)
    done = _strip_after(row, by_ref, facts)
    parked = row["status"] == QueueStatus.PARKED
    if parked and row.get("kind"):
        row["clears"] = conditions.for_kind(row["kind"], row.get("blocked_by") or "")
    gate = row.get("clears") if parked or row["status"] == WAITING else None
    if gate and _cleared(gate, row, by_ref, facts):
        why = _why_cleared(gate)
    elif parked and gate and conditions.is_ref(gate) and _queue_behind(row, gate, by_ref, facts):
        why = f"blocker {gate} is {by_ref[gate.lower()]['status']}; queued after it"
    else:
        return _unblocked(ref, done[0], f"after {' '.join(done)} closed"[:120]) if done else None
    row["status"] = QueueStatus.QUEUED
    release(row)
    return _unblocked(ref, gate, why)


def _live(row: Dict[str, Any], by_ref: Dict[str, Dict[str, Any]], facts: Facts) -> str:
    """Why a held row is held right now, read from what holds it."""
    gate = row["clears"]
    if gate == conditions.CHILDREN:
        found = children(row, facts)
        states = list(found.values())
        if not found:
            read = facts.issue(row_ref(row)) is not None
            return "no child issue is linked" if read else "unknown: the issue could not be read"
        unread = f", {states.count(None)} unknown" if None in states else ""
        return f"{states.count(False)} of {len(states)} child issues open{unread}"
    if _cleared(gate, row, by_ref, facts) is None:
        return f"unknown: {gate} could not be read"
    if gate == conditions.OWNER_CHECK:
        return "the needs-owner check is not cleared"
    if gate.startswith(conditions.DATE):
        return f"waits until {gate[len(conditions.DATE):]}"
    if gate.startswith(conditions.MACHINE):
        return f"{gate[len(conditions.MACHINE):]} is offline"
    blocker = by_ref.get(gate.lower())
    return f"{gate} is open" + (f" ({blocker['status']} in the plan)" if blocker else "")


def reconcile(doc: Dict[str, Any], facts: Facts, now: Optional[str] = None) -> List[Change]:
    """Apply the rules to `doc` in place; returns one change per row moved, in the order made.
    `now` is the write's timestamp, stamped on each row this pass finishes."""
    split(doc, now)  # a row a command just reopened is judged with the live ones
    changes = _settle(doc, facts)
    split(doc, now)
    by_ref = {row_ref(row).lower(): row for row in all_rows(doc)}
    # A row that unblocks can free the one behind it, so repeat until a pass moves nothing. Each
    # move removes a gate or a hold, so this ends.
    while True:
        moved = [change for row in doc["queue"]
                 if (change := _recompute(row, by_ref, facts)) is not None]
        changes += moved
        if not moved:
            break
    for row in doc["queue"]:
        if row.get("clears"):
            row["live"] = _live(row, by_ref, facts)[:200]
        else:
            row.pop("live", None)
    return _one_per_row(changes)


def _one_per_row(changes: List[Change]) -> List[Change]:
    """The last change of each row: a row that lost an `after` and then its blocker is one event."""
    last: Dict[Tuple[str, str], Change] = {(change.word, change.ref): change for change in changes}
    return list(last.values())
