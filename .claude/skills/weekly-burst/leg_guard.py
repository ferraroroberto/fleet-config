"""Run one weekly-burst leg's command under a time ceiling, ending its whole process tree past it.

    python leg_guard.py SECONDS -- COMMAND [ARGS...]

The command inherits this process's stdout and stderr (the leg's log), so its output is untouched. Exit is
the command's own code, or `TIMED_OUT_EXIT` once the ceiling passed and the tree was ended: a leg that
never finished is its own state, which `burst.py` records as not confirmed, never as red or green.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skills" / "_lib"))
from no_window import NO_WINDOW  # noqa: E402

TIMED_OUT_EXIT = 124
# taskkill answers in well under a second; past this the tree is reported as possibly still alive.
KILL_TIMEOUT_S = 60


def end_tree(proc: subprocess.Popen) -> None:
    """End `proc` and every process it started: the gate's suites outlive a plain kill of the parent."""
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=KILL_TIMEOUT_S, check=False)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"leg guard: could not end the process tree of {proc.pid}: {exc}", flush=True)
    try:
        proc.wait(timeout=KILL_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        print(f"leg guard: process {proc.pid} still running after the kill", flush=True)


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 3 or args[1] != "--":
        print("usage: leg_guard.py SECONDS -- COMMAND [ARGS...]", file=sys.stderr)
        return 2
    seconds = float(args[0])
    sys.stdout.flush()
    # Explicit handles: with CREATE_NO_WINDOW and none passed, a console child loses the inherited streams.
    proc = subprocess.Popen(args[2:], stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr,
                            creationflags=NO_WINDOW, start_new_session=sys.platform != "win32")
    try:
        return proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        print(f"leg guard: no end after {seconds:.0f} s, ending the process tree", flush=True)
        end_tree(proc)
        return TIMED_OUT_EXIT
    except BaseException:
        end_tree(proc)
        raise


if __name__ == "__main__":
    sys.exit(main())
