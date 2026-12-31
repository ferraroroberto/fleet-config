"""`chief_ops.py plan audit`: every plan row that breaks a rule, read live.

`chief_plan.update` already settles what a machine can. What is left here needs a person's word (a
missing reason, an umbrella with no children), so each line says what to run.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from .facts import Facts, row_ref
from .history import HISTORY
from .reconcile import NOT_PLANNED, RECORD_LABELS, children, reconcile
from .status import FINAL, WAITING, QueueStatus


def close_outs(doc: Dict[str, Any], facts: Facts) -> List[str]:
    """Umbrellas whose children are all closed: ready to be closed by a person."""
    found = [(row_ref(row), list(children(row, facts).values())) for row in doc["queue"]
             if row["status"] == QueueStatus.PARKED and row.get("kind") == "umbrella"]
    return [ref for ref, states in found if states and all(state is True for state in states)]


def _row_findings(row: Dict[str, Any], asked: set, facts: Facts) -> Tuple[List[str], bool]:
    """`(violations, unread)` for one live row."""
    ref = row_ref(row)
    issue = facts.issue(ref)
    found: List[str] = []
    if issue is not None and issue.closed:
        found.append(f"rule=1 {ref} is closed but {row['status']}: run plan show")
    if issue is not None and issue.labels & RECORD_LABELS:
        found.append(f"rule=4 {ref} is a record ({sorted(issue.labels & RECORD_LABELS)[0]}): run plan show")
    unread = issue is None or str(row.get("live") or "").startswith("unknown")
    if row["status"] == QueueStatus.PARKED:
        if row.get("kind") == "umbrella" and not children(row, facts):
            if issue is None:
                unread = True
            else:
                found.append(f"rule=3 {ref} is an umbrella with no child issue: plan set {ref} --children "
                             "<repo>#<N>,... or give it another --kind")
        missing = [name for name in ("kind", "reason", "clears") if not row.get(name)]
        if missing:
            found.append(f"rule=5 {ref} stores no {', '.join(missing)}: plan set {ref} --status parked "
                         '--clears <condition> --reason "..."')
    elif row["status"] == WAITING and ref not in asked:
        found.append(f"rule=5 {ref} waits on an answer but no open question names it: plan ask, or plan set --status")
    return found, unread


def audit(doc: Dict[str, Any], facts: Facts) -> Tuple[List[str], List[str]]:
    """`(violations, unread refs)` for the plan exactly as stored. A row the rules would still move is a
    violation of rule 1, 2 or 4; `unread` rows are not confirmed either way."""
    waiting = doc["waiting_on_roberto"]  # term-name-exempt: the plan file's own vocabulary
    asked = {item.get("ref") for item in waiting if item.get("question")}
    violations: List[str] = []
    unread: List[str] = []
    for row in doc["queue"]:
        if row["status"] in FINAL:
            continue
        found, unknown = _row_findings(row, asked, facts)
        violations += found
        if unknown:
            unread.append(row_ref(row))
    ahead = {**doc, "queue": [dict(row) for row in doc["queue"]]}
    violations += [f"rule=2 {change.ref} is still held but its gate cleared ({change.detail}): run plan show"
                   for change in reconcile(ahead, facts) if change.word == "UNBLOCKED"]
    return violations, unread


def migrate(doc: Dict[str, Any]) -> List[str]:
    """Give each held row with no reason the note that already explains it; returns the refs filled."""
    filled = [row for row in doc["queue"] if row["status"] == QueueStatus.PARKED and not row.get("reason") and row.get("note")]
    for row in filled:
        row["reason"] = row["note"]
    return [row_ref(row) for row in filled]


def _closes(row: Dict[str, Any], entry: Dict[str, Any]) -> bool:
    """Whether a journal line is the one that moved a row to its finished status."""
    if entry.get("ref") != row_ref(row):
        return False
    if row["status"] == QueueStatus.MERGED:
        return entry["kind"] == "merged"
    return entry["kind"] == "note" and entry["text"].startswith(NOT_PLANNED)


def backfill_closed_at(doc: Dict[str, Any], entries: List[Dict[str, Any]]) -> List[str]:
    """Give each history row with no `closed_at` the time of its newest closing journal line (`entries`
    is oldest first). A row the journal does not cover stays without; returns the refs filled."""
    filled: List[str] = []
    for row in doc.get(HISTORY, []):
        if "closed_at" in row:
            continue
        times = [entry["ts"] for entry in entries if _closes(row, entry)]
        if times:
            row["closed_at"] = times[-1]
            filled.append(row_ref(row))
    return filled
