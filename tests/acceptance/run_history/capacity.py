"""How many units the gate runs at once: from the core count and how busy the machine is at the start."""
from __future__ import annotations

import ctypes
import os
import sys
import time
from typing import Optional, Tuple

# One unit is a tree of short-lived processes; measured over a whole run, a worker keeps about 1.3 cores busy.
CORES_PER_WORKER = 1.5
# Past this the longest unit, not the worker count, sets the run's length, while ports and disk use keep growing.
MAX_WORKERS = 8
MIN_WORKERS = 2
# A busy machine is mostly another gate, which ends or waits on its own children: a quarter of the cores shares it.
CORES_PER_BUSY_WORKER = 4
# Long enough that one short burst does not set the whole run's pace.
SAMPLE_SECONDS = 3.0


def _cpu_times() -> Tuple[int, int]:
    """`(idle, total)` CPU time of the machine so far, in 100 ns units (Windows)."""
    idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        raise OSError("GetSystemTimes failed")
    return idle.value, kernel.value + user.value  # kernel time includes idle time


def cpu_busy() -> Optional[float]:
    """The share of the machine's CPU in use now, 0 to 1; None when it cannot be read."""
    try:
        if sys.platform != "win32":
            return min(1.0, os.getloadavg()[0] / (os.cpu_count() or 1))
        idle, total = _cpu_times()
        time.sleep(SAMPLE_SECONDS)
        idle_after, total_after = _cpu_times()
    except (OSError, AttributeError):
        return None
    spent = total_after - total
    return max(0.0, min(1.0, 1 - (idle_after - idle) / spent)) if spent > 0 else None


def worker_count(cores: int, busy: Optional[float]) -> int:
    """Workers for a machine with `cores`, of which the share `busy` is taken. An unread load counts as fully busy."""
    least = max(MIN_WORKERS, min(MAX_WORKERS, cores // CORES_PER_BUSY_WORKER))
    return max(least, min(MAX_WORKERS, round(cores * (1 - (1.0 if busy is None else busy)) / CORES_PER_WORKER)))
