"""Log a finished lane: the one call ``active_issue.py remove`` makes after a merge."""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chief_managed  # noqa: E402

from . import store  # noqa: E402

LOGGER = logging.getLogger("lane_log")


def _dispatch_row(marker: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The chief's dispatch mark for the lane's session, None when the chief did not start it."""
    sid = marker.get("owner_session_id")
    marks, reason = chief_managed.read_marks()
    if not sid or marks is None:
        if marks is None:
            LOGGER.warning("⚠️ lane log: chief marks unreadable (%s); agent and model stay unknown", reason)
        return None
    row = marks.get(sid)
    return row if isinstance(row, dict) else None


def record_merged(marker: Dict[str, Any], now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Append the row for a merged lane and return it; None when it could not be logged.

    A logging problem is reported on the log and never raised: the merge already happened and the
    caller's next step must not depend on the speed log.
    """
    try:
        row = store.build_row(marker, _dispatch_row(marker), store.read_rows(store.events_file()),
                              "merged", now)
        store.append_log_row(row)
    except (OSError, ValueError, TimeoutError) as exc:
        LOGGER.warning("⚠️ lane log: row for %s#%s not written: %s", marker.get("repo"), marker.get("number"), exc)
        return None
    LOGGER.info("✅ lane log: %s#%s %s/%s %.1f min", row["repo"], row["issue"], row["agent"], row["model"],
                row["minutes"])
    return row
