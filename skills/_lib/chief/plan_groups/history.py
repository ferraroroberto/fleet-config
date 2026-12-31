"""Finished rows live in the plan's `history` list, so `queue` holds only work still to do.

`split` runs when a plan is loaded and again on every settle, so a file written before `history`
existed moves over whole on its first write.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .status import FINAL, QueueStatus

HISTORY = "history"


def all_rows(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every row the plan holds, live ones first: what "is this ref in the plan" must read."""
    return [*doc["queue"], *doc.get(HISTORY, [])]


def split(doc: Dict[str, Any], now: Optional[str] = None) -> None:
    """Put each row in the list its status belongs to. A row that is no longer finished goes to the
    end of the queue; the order within each list is kept.

    A row that finishes is stamped `closed_at` with `now`, the time of the write that moves it; a
    load passes none, since it does not know when the row finished. A live row carries no stamp."""
    queue, past = doc["queue"], doc.get(HISTORY, [])
    for row in [*queue, *past]:
        if row["status"] not in FINAL:
            row.pop("closed_at", None)
    if now:
        for row in queue:
            if row["status"] in FINAL:
                row.setdefault("closed_at", now)
    doc["queue"] = [row for row in queue if row["status"] not in FINAL] + [
        row for row in past if row["status"] not in FINAL]
    doc[HISTORY] = [row for row in past if row["status"] in FINAL] + [
        row for row in queue if row["status"] in FINAL]


def queued_position(doc: Dict[str, Any], repo: str, local: str) -> Tuple[Optional[int], int]:
    """`(1-based place among the queued rows, queued rows)`; the place is None for any other row."""
    queued = [(row["repo"], row["ref"]) for row in doc["queue"] if row["status"] == QueueStatus.QUEUED]
    key = (repo, local)
    return (queued.index(key) + 1 if key in queued else None), len(queued)
