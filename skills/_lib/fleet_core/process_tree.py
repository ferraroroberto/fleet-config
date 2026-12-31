"""End a child process together with everything it started."""

from __future__ import annotations

import subprocess
import sys

from no_window import NO_WINDOW

# taskkill answers in well under a second; past this the tree is reported as possibly still alive.
END_TIMEOUT_SECONDS = 60


def end_tree(proc: subprocess.Popen) -> str:
    """End ``proc`` and its children; ``""``, or why the tree may still be running."""
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=END_TIMEOUT_SECONDS)
        else:
            proc.kill()
        proc.wait(timeout=END_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError) as exc:
        # security-exempt: returned to a local command-line caller, which prints it for the operator
        return str(exc)
    return ""
