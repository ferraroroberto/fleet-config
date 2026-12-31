"""Log a lane that ended: merged, closed with no pull request, or stopped unfinished.

The outcome comes from the pull request: a lane is ``merged`` only when a pull request from its branch
merged after it started. The issue's state only tells ``closed-no-pr`` from ``stopped`` once that is ruled
out, and a lookup that fails is ``unknown``.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chief_managed  # noqa: E402
import git_run  # noqa: E402

from . import store  # noqa: E402

LOGGER = logging.getLogger("lane_log")

GH_TIMEOUT_SECONDS = 30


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


def _gh_json(args: List[str]) -> Optional[Any]:
    """The parsed reply of ``gh <args>``, None when it could not be read."""
    try:
        res = git_run.run_gh(args, timeout=GH_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
        return json.loads(res.stdout) if res.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def lane_outcome(marker: Dict[str, Any]) -> str:
    """``merged``, ``closed-no-pr``, ``stopped`` or ``unknown`` for the lane ``marker`` describes."""
    slug, branch, number = marker.get("slug"), marker.get("branch"), marker.get("number")
    start = store.parse_ts(marker.get("started_at"))
    if not slug or not branch or not number or start is None:
        return store.UNKNOWN
    prs = _gh_json(["pr", "list", "--repo", slug, "--head", branch, "--state", "merged",
                    "--json", "mergedAt"])
    if not isinstance(prs, list):
        return store.UNKNOWN
    # A branch name can be reused, so a merge from before this lane started is not its own.
    if any((store.parse_ts(pr.get("mergedAt")) or start) > start for pr in prs if isinstance(pr, dict)):
        return store.MERGED
    issue = _gh_json(["issue", "view", str(number), "--repo", slug, "--json", "state"])
    state = issue.get("state") if isinstance(issue, dict) else None
    return {"CLOSED": store.CLOSED_NO_PR, "OPEN": store.STOPPED}.get(state, store.UNKNOWN)


def record_ended(marker: Dict[str, Any], reason: Optional[str] = None,
                now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Append the row for a lane that ended and return it; None when it could not be logged.

    A logging problem is reported on the log and never raised: the merge or stop already happened and
    the caller's next step must not depend on the speed log.
    """
    try:
        row = store.build_row(marker, _dispatch_row(marker), store.read_rows(store.events_file()),
                              lane_outcome(marker), now, reason)
        store.append_log_row(row)
    except (OSError, ValueError, TimeoutError) as exc:
        LOGGER.warning("⚠️ lane log: row for %s#%s not written: %s", marker.get("repo"), marker.get("number"), exc)
        return None
    LOGGER.info("✅ lane log: %s#%s %s/%s %.1f min %s", row["repo"], row["issue"], row["agent"], row["model"],
                row["minutes"], row["outcome"])
    return row
