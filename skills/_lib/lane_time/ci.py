"""CI run history per repo, read with `gh`. None means it could not be read."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from no_window import NO_WINDOW

from lane_time.transcript import parse_ts

_LIMIT = 1000


def ci_runs(checkout: Path, since: float, until: float) -> Optional[Dict[str, Any]]:
    """Count and hours of the CI runs a repo's checkout shows in the window."""
    day = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%d")
    argv = ["gh", "run", "list", "--created", f">={day}", "-L", str(_LIMIT),
            "--json", "createdAt,startedAt,updatedAt"]
    try:
        done = subprocess.run(argv, cwd=str(checkout), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=60, creationflags=NO_WINDOW)
        rows = json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if rows is None or len(rows) >= _LIMIT:
        return None
    rows = [r for r in rows if since <= parse_ts(r["createdAt"]) <= until]
    hours = sum(max(0.0, parse_ts(r["updatedAt"]) - parse_ts(r["startedAt"])) for r in rows) / 3600
    return {"runs": len(rows), "hours": hours}
