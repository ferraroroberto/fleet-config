"""Shared pass/fail harness for the standalone `tests/test_*.py` pure-logic
files (fleet-config#318).

Each of these files runs a flat list of `check(cond, msg)` assertions against
a helper's pure logic, then reports a summary and exits — before this module
existed, eight of them hand-rolled the identical `_fails: list[str] = []` /
`check()` / final report-and-exit trio, byte-for-byte, with only the exit-code
call style (`sys.exit` vs `raise SystemExit`) and the report-banner wording
drifting between copies. One shared harness now owns that.

Usage (matches the existing per-file shape so call sites barely change):

    from check_harness import CheckHarness
    _h = CheckHarness()
    check = _h.check

    check(1 + 1 == 2, "math works")
    ...
    _h.report_and_exit("test_whatever")

A fact the environment cannot always establish (e.g. Windows junction
creation, which needs a privilege this account may lack) is `_h.skip(...)`,
never folded into a plain `check(True, ...)` pass -- see `skip()` below and
fleet-config#730.
"""

from __future__ import annotations

import faulthandler
import os
import tempfile
from pathlib import Path
from typing import List, Optional, TextIO

from loopback import PORT_POOL_HEADLINE, is_port_pool_failure

# The gate sets this to the file a standalone suite writes its stall dump to, so the dump outlives the tree kill
# that ends a stuck suite and the gate can read it back.
STACK_DUMP_ENV = "FLEET_SUITE_STACK_DUMP"

# The exit of a suite that passed some checks and skipped others: neither a pass nor a skip.
PARTLY_EXIT = 4


class CheckHarness:
    def __init__(self) -> None:
        self.passed = 0
        self.fails: List[str] = []
        self.skips: List[str] = []
        self.port_pool: List[str] = []
        self._stall_dump: Optional[TextIO] = None
        self._stall_dump_path: Optional[Path] = None

    def arm_stall_dump(self, after_s: float) -> Path:
        """Dump every thread's stack every `after_s` seconds until `report_and_exit` disarms it.

        A stalled suite is ended by the gate's tree kill, which takes the evidence with it, so the suite
        writes the dump itself: to the gate's `STACK_DUMP_ENV` file, else a fresh temp dir (never the repo
        or `hooks/state/`). A run that finishes in time leaves no file. Returns the dump path.
        """
        env_path = os.environ.get(STACK_DUMP_ENV)
        path = Path(env_path) if env_path else Path(tempfile.mkdtemp(prefix="suite-stacks-")) / "stacks.txt"
        self._stall_dump = open(path, "w", encoding="utf-8")
        self._stall_dump_path = path
        faulthandler.dump_traceback_later(after_s, repeat=True, file=self._stall_dump)
        return path

    def _disarm_stall_dump(self) -> None:
        """Cancel the timer; keep the file only when it holds a dump, and say where it is."""
        if self._stall_dump is None or self._stall_dump_path is None:
            return
        faulthandler.cancel_dump_traceback_later()
        self._stall_dump.close()
        path, self._stall_dump, self._stall_dump_path = self._stall_dump_path, None, None
        if path.stat().st_size:
            print(f"stall dump kept: this suite outlived its threshold; every thread's stack is in {path}")
        else:
            path.unlink()
            if not os.environ.get(STACK_DUMP_ENV):
                path.parent.rmdir()

    def check(self, cond: bool, msg: str) -> None:
        if cond:
            self.passed += 1
        else:
            if is_port_pool_failure(msg):
                # A browser that could not connect because the host ran out of loopback ports failed on capacity,
                # not on the page under test: name it so a gate reader does not debug the page.
                self.port_pool.append(msg)
                msg = f"PORT POOL EXHAUSTED -- {msg}"
            self.fails.append(msg)

    def skip(self, msg: str) -> None:
        """Record that a check could not be run at all -- its own state,
        never folded into a pass. Mirrors `tests/acceptance/shared.py`'s
        `_Checker.advisory`: a skip is reported loudly but does not fail the
        suite, because nothing this repo controls decides whether e.g. this
        account can create Windows junctions. `check(True, "... skipped")`
        reads as a verified pass in the summary even though nothing was
        verified -- the exact "unknown folded into passing" anti-pattern the
        global CLAUDE.md forbids (fleet-config#730)."""
        self.skips.append(msg)

    def report_and_exit(self, label: str, skip_code: int = 0) -> None:
        """Print a pass/fail/skip summary; exit 1 if any check failed, else 0.
        Skips never fail the suite (see `skip()`) but are always listed, so a
        run that verified nothing for a given fact is never silently green.
        A run with both passed and skipped checks and no failure exits
        `PARTLY_EXIT`, which the gate reports as partly run.

        `skip_code` is the exit code when there were skips and nothing ran.
        The acceptance gate only echoes a suite's stdout on a non-zero exit, so
        a suite whose skips must surface there passes `shared.SKIP_EXIT`,
        which the gate reports as SKIP with the listing, not as a bare `OK`
        (fleet-config#952)."""
        self._disarm_stall_dump()
        if self.fails:
            print(f"FAILED {len(self.fails)} check(s):")
            for f in self.fails:
                print(f"  - {f}")
            if self.port_pool:
                print(f"PORT POOL EXHAUSTED ({len(self.port_pool)} of {len(self.fails)} failure(s)):")
                print(f"  {PORT_POOL_HEADLINE}")
            raise SystemExit(1)
        if self.skips:
            print(f"SKIPPED {len(self.skips)} check(s):")
            for s in self.skips:
                print(f"  - {s}")
            if self.passed:
                print(f"{label}: partly run -- checks that ran pass; the skipped ones were NOT verified")
                raise SystemExit(PARTLY_EXIT)
            if skip_code:
                print(f"{label}: nothing ran; the skipped checks were NOT verified")
                raise SystemExit(skip_code)
        print(f"{label}: all checks pass")
        raise SystemExit(0)
