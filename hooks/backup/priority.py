"""Run the backup at background CPU and I/O priority on Windows.

The 03:00 backup reads and rewrites the whole private tree for about two hours,
and at normal priority it competes equally with everything else on the data
drive. Windows' process background mode (`PROCESS_MODE_BACKGROUND_BEGIN`) drops
the process's CPU, I/O and memory priority to very low, so the drive serves any
other work first and the backup takes whatever is left.

Entering the mode is a courtesy to the rest of the machine, never a condition
of the backup: a refusal is logged and the run goes on at normal priority.
"""

from __future__ import annotations

import contextlib
import logging
import sys
from typing import Iterator

logger = logging.getLogger("backup_private")

# winbase.h: both flags apply to the calling process only (the pseudo-handle).
PROCESS_MODE_BACKGROUND_BEGIN = 0x00100000
PROCESS_MODE_BACKGROUND_END = 0x00200000


def _set_priority_mode(flag: int) -> None:
    """Apply one `PROCESS_MODE_BACKGROUND_*` flag to this process; `OSError` if Windows refuses."""
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.SetPriorityClass.restype = ctypes.c_int
    if not kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), flag):
        raise ctypes.WinError(ctypes.get_last_error())


def _enter() -> bool:
    """Enter background mode; True when it took, False (logged) when it did not."""
    try:
        _set_priority_mode(PROCESS_MODE_BACKGROUND_BEGIN)
    except Exception as exc:  # never fatal: the backup matters more than its priority
        logger.warning("⚠️ could not enter background I/O priority, running at normal "
                       "priority: %s: %s", type(exc).__name__, exc)
        return False
    logger.info("ℹ️ running at background CPU and I/O priority so the drive serves "
                "other work first")
    return True


def _leave() -> None:
    try:
        _set_priority_mode(PROCESS_MODE_BACKGROUND_END)
    except Exception as exc:  # the process is exiting anyway; say so and move on
        logger.warning("⚠️ could not leave background priority: %s: %s",
                       type(exc).__name__, exc)


@contextlib.contextmanager
def background_priority() -> Iterator[bool]:
    """Hold background priority for the block on Windows; yields whether it is held.

    A no-op elsewhere. Neither entering nor leaving can raise.
    """
    held = _enter() if sys.platform == "win32" else False
    try:
        yield held
    finally:
        if held:
            _leave()
