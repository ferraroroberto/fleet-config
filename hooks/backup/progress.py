"""Progress heartbeat for the backup's long steps.

The launcher kills a job whose output stops growing for an hour, so every loop
that scales with the tree calls `beat()` once per unit of finished work, and at
most one line per `HEARTBEAT_SECONDS` reaches the log. The work itself drives it,
never a timer thread: a wedged run stays silent and is still killed. The one
thing it cannot narrate is a single opaque call (copying one file, one git
listing), so those are the longest possible silence.

Lines carry step names and counts only, never paths or file names.
"""

from __future__ import annotations

import logging
import time
from typing import Optional

#: Far inside the launcher's one-hour no-output window, and sparse enough that a
#: multi-hour run adds only a few hundred lines.
HEARTBEAT_SECONDS = 60.0

logger = logging.getLogger("backup_private")

_last_beat = float("-inf")


def beat(step: str, done: Optional[int] = None, total: Optional[int] = None) -> None:
    """Record one unit of finished work in `step`; log it if the last line is old enough."""
    global _last_beat
    now = time.monotonic()
    if 0 <= now - _last_beat < HEARTBEAT_SECONDS:
        return
    _last_beat = now
    if done is None:
        logger.info("   ⏳ still working: %s", step)
    elif total is None:
        logger.info("   ⏳ still working: %s (%d so far)", step, done)
    else:
        logger.info("   ⏳ still working: %s (%d/%d)", step, done, total)
