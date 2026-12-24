"""Where a plan row stands: the one set of statuses every module of the plan compares with."""

from __future__ import annotations

import enum


class QueueStatus(enum.StrEnum):
    """Where a queue row stands. The guards that tie a status to a kind or a question live in
    `holds.apply_hold` and `chief_plan._require_question`; the plan file stores the string."""

    QUEUED = "queued"                    # waiting for a free lane
    BUILDING = "building"                # a lane is working it
    GATE = "gate"                        # a lane is running its gate
    MERGED = "merged"                    # shipped; prune_items drops it
    CLOSED = "closed"                    # its issue was closed as not planned
    PARKED = "parked"                    # deliberately not dispatched; needs a kind
    # term-name-exempt: the plan file's own vocabulary
    WAITING_ROBERTO = "waiting-roberto"  # blocked on a plan ask answer


WAITING = QueueStatus.WAITING_ROBERTO  # term-name-exempt: the plan file's own vocabulary
# Nothing moves a row out of these: the work shipped, or its issue was closed as not planned.
FINAL = frozenset({QueueStatus.MERGED, QueueStatus.CLOSED})
# A lane has it or will: what waits on such a row is queued behind it, not blocked.
MOVING = frozenset({QueueStatus.QUEUED, QueueStatus.BUILDING, QueueStatus.GATE})
