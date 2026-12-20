"""The owner's dismissal of the `slots-idle` question, as a cover for the idle-slot Stop hook.

`plan dismiss slots-idle` removes the open ask, and without a record the chief's Stop hook
(`hooks/chief_waiter_stop.py`) would hold the next turn end and the chief would re-ask at
once. The record says "the owner removed this on purpose": it covers the idle slots while the
count stays what it was, and is dropped the first time the count differs.

The count is bound at the first numeric reading after the dismissal, not at dismissal time:
`plan dismiss` reads no launcher, and the last drain line may be stale by then. An `unknown`
reading neither binds nor clears it, and is not covered -- an unreadable count is a different
fact from the one the owner dismissed.

The record lives beside the plan file, so a test's `--plan-file` keeps its own.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

from fleet_core.state_rows import iso_z, state_lock, utc_now, write_rows

logger = logging.getLogger(__name__)

# The `plan ask --id` that answers for idle slots when no agreed work is left to queue.
ASK_ID = "slots-idle"
FILENAME = "chief-slots-dismissed.json"


def record_file(plan_path: Path) -> Path:
    return plan_path.with_name(FILENAME)


def record(plan_path: Path) -> None:
    """Note a dismissal; the idle count it covers is bound at the next numeric reading."""
    path = record_file(plan_path)
    with state_lock(path):
        write_rows(path, {"dismissed_at": iso_z(utc_now()), "idle": None})


def _read(path: Path) -> Optional[dict]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("⚠️ chief slots-idle: %s unreadable (%s); treating it as no dismissal", path.name, exc)
        return None
    return doc if isinstance(doc, dict) else None


def covers(plan_path: Path, value: str) -> bool:
    """Does a dismissal cover the idle-slot reading `value` (the word after `SLOTS_IDLE=`)?

    Binds a pending dismissal to the first numeric count it sees, and drops the record
    when the count differs from the bound one. A failed write only costs a re-check.
    """
    if not value.isdigit():
        return False
    path = record_file(plan_path)
    try:
        with state_lock(path):
            doc = _read(path)
            if doc is None:
                return False
            bound = doc.get("idle")
            if bound is None:
                write_rows(path, {**doc, "idle": int(value)})
                return True
            if bound == int(value):
                return True
            path.unlink(missing_ok=True)
            logger.info("ℹ️ chief slots-idle: idle count %s -> %s, dismissal of slots-idle no longer covers", bound, value)
            return False
    except OSError as exc:
        logger.warning("⚠️ chief slots-idle: could not read or update %s (%s); treating it as no dismissal", FILENAME, exc)
        return False
