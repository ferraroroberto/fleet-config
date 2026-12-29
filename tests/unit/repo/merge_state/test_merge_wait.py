"""Unit tests for skills/_lib/merge_state/wait.py.

`classify` against the `gh pr view` readings probed on a throwaway PR (UNKNOWN right after creation, then
CONFLICTING/DIRTY or MERGEABLE/CLEAN), and `wait` with a scripted `gh`, a fake clock and a recording sleep:
no network, no real waiting.

Run: `<root>/.venv/Scripts/python.exe tests/unit/repo/merge_state/test_merge_wait.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from merge_state import wait as ms  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402

_h = CheckHarness()
check = _h.check


def view(state: str = "OPEN", mergeable: str = "MERGEABLE", status: str = "CLEAN", **extra: Any) -> Dict[str, Any]:
    return {"state": state, "isDraft": False, "mergeable": mergeable, "mergeStateStatus": status, **extra}


# ---- classify ----

check(ms.classify(view(mergeable="UNKNOWN", status="UNKNOWN"))[0] == "transient",
      "classify: UNKNOWN/UNKNOWN right after a push is transient")
check(ms.classify(view(mergeable="MERGEABLE", status="UNKNOWN"))[0] == "transient",
      "classify: an UNKNOWN merge state alone is transient")
check(ms.classify(view(mergeable="UNKNOWN", status="CLEAN"))[0] == "transient",
      "classify: an UNKNOWN mergeable alone is transient")
check(ms.classify(view(mergeable="MERGEABLE", status="CLEAN"))[0] == "ready", "classify: MERGEABLE/CLEAN is ready")
check(ms.classify(view(status="UNSTABLE"))[0] == "ready", "classify: a failing non-required check does not block")
check(ms.classify(view(mergeable="CONFLICTING", status="DIRTY"))[0] == "blocked", "classify: a conflict is terminal")
check(ms.classify(view(state="MERGED", mergeable="UNKNOWN", status="UNKNOWN"))[0] == "merged",
      "classify: a merged PR is merged even though GitHub reads its merge state UNKNOWN")
check(ms.classify(view(state="CLOSED"))[0] == "blocked", "classify: a closed PR is terminal")
check(ms.classify(view(isDraft=True))[0] == "blocked", "classify: a draft is terminal")
check(ms.classify(view(status="BEHIND"))[0] == "blocked", "classify: a branch behind its base is terminal")

pending = [{"status": "IN_PROGRESS"}, {"state": "SUCCESS"}]
failed = [{"status": "COMPLETED", "conclusion": "FAILURE"}]
check(ms.classify(view(status="BLOCKED", statusCheckRollup=pending))[0] == "transient",
      "classify: BLOCKED with a check still running is transient")
check(ms.classify(view(status="BLOCKED", statusCheckRollup=[{"state": "PENDING"}]))[0] == "transient",
      "classify: BLOCKED with a pending status context is transient")
check(ms.classify(view(status="BLOCKED", statusCheckRollup=failed))[0] == "blocked",
      "classify: BLOCKED with every check finished is terminal")
check(ms.classify(view(status="BLOCKED"))[0] == "blocked", "classify: BLOCKED with no checks is terminal (a missing review)")
check(ms.classify({})[0] == "transient", "classify: an empty reading is not a verdict, so it waits")


# ---- wait ----

class Script:
    """A scripted `gh`, clock and sleep: each `gh pr view` pops the next reading."""

    def __init__(self, readings: List[Any]) -> None:
        self.readings, self.calls, self.slept, self.now = list(readings), 0, [], 0.0

    def gh(self, args: List[str]) -> subprocess.CompletedProcess:
        self.calls += 1
        item = self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]
        if isinstance(item, int):
            return subprocess.CompletedProcess(args, item, "", "boom")
        return subprocess.CompletedProcess(args, 0, json.dumps(item), "")

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds

    def clock(self) -> float:
        return self.now

    def run(self, **kw: Any):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            out = ms.wait("7", "o/r", self.gh, sleep=self.sleep, clock=self.clock, **kw)
        return out, err.getvalue()


unknown, clean = view(mergeable="UNKNOWN", status="UNKNOWN"), view()
s = Script([unknown, unknown, clean])
(verdict, _), err = s.run(wait_seconds=600, poll_seconds=15)
check(verdict == "ready" and s.calls == 3 and s.slept == [15, 15],
      "wait: a transient state is polled at the poll interval until it settles")
check(err.count("MERGE_WAIT=") == 2, "wait: one MERGE_WAIT line per poll goes to stderr")

s = Script([unknown, view(mergeable="CONFLICTING", status="DIRTY")])
(verdict, reason), _ = s.run(wait_seconds=600, poll_seconds=15)
check(verdict == "blocked" and "conflict" in reason and s.calls == 2,
      "wait: a transient state that settles into a conflict is reported blocked, not ready")

s = Script([view(mergeable="CONFLICTING", status="DIRTY")])
(verdict, _), _ = s.run(wait_seconds=600, poll_seconds=15)
check(verdict == "blocked" and s.slept == [], "wait: a terminal state is never waited on")

s = Script([unknown])
(verdict, reason), _ = s.run(wait_seconds=60, poll_seconds=15)
check(verdict == "transient" and "still transient after 60s" in reason and s.slept == [15, 15, 15, 15],
      "wait: a state still transient at the deadline says so and is not folded into ready or blocked")

s = Script([unknown, view(state="MERGED", mergeable="UNKNOWN", status="UNKNOWN")])
(verdict, _), _ = s.run(wait_seconds=600, poll_seconds=15)
check(verdict == "merged", "wait: a PR merged by auto-merge mid-wait is merged")

s = Script([1])
try:
    s.run(wait_seconds=600, poll_seconds=15)
    check(False, "wait: a gh failure raises Unknown")
except ms.Unknown as exc:
    check("gh pr view failed: boom" in str(exc), "wait: a gh failure raises Unknown carrying gh's own message")


# ---- CLI ----

def _cli(readings: List[Any]) -> "tuple[str, int]":
    out = io.StringIO()
    s = Script(readings)
    ns = ms.argparse.Namespace(pr="7", repo="o/r")
    real = ms.wait
    ms.wait = lambda pr, repo, gh=None: real(pr, repo, s.gh, sleep=s.sleep, clock=s.clock, wait_seconds=30, poll_seconds=15)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = ms.cmd_wait(ns)
    finally:
        ms.wait = real
    return out.getvalue().strip(), code


line, code = _cli([unknown, clean])
check(line == "MERGE_STATE=ready" and code == 0, "cli: ready prints MERGE_STATE=ready and exits 0")
line, code = _cli([view(mergeable="CONFLICTING", status="DIRTY")])
check(line.startswith("MERGE_STATE=blocked reason=") and code == 1, "cli: blocked exits 1 with a reason")
line, code = _cli([unknown])
check(line.startswith("MERGE_STATE=transient reason=") and "still transient" in line and code == 1,
      "cli: a state still transient after the wait exits 1 and says so")
line, code = _cli([1])
check(line.startswith("MERGE_STATE=unknown reason=gh pr view failed") and code == 3,
      "cli: an unreadable gh answer is its own state and exit code, never ready")

_h.report_and_exit("test_merge_wait")
