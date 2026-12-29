"""Tests for the weekly burst's bounds on a long or cut-off run (.claude/skills/weekly-burst/burst.py).

A throwaway git repo holds a fake weekly dispatcher; each case drives the real `gate_evidence run --units
--timeout-s` path. A leg past its ceiling has its whole process tree ended (a grandchild stops too) and is
`not-confirmed`, exit 3, while a heartbeat line shows it running; no coverage map is built from a gate leg cut
short; a run ended mid-leg leaves a provisional summary with that leg `not-confirmed`; the run's engine
routing and unbuffered setting are undone after it; a standalone suite still running past its timeout has its
process tree ended and fails with that reason instead of holding the gate open.

Run: `.venv/Scripts/python.exe tests/unit/weekly_burst/test_burst_bounds.py` from the repo root  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path[:0] = [str(REPO / sub) for sub in (".claude/skills/weekly-burst", "tests/_lib", "tests", "skills/_lib")]
STATE = Path(tempfile.mkdtemp(prefix="weekly_burst_bounds_state_"))
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(STATE)
import burst  # noqa: E402
from acceptance import shared  # noqa: E402
from burst_fixture import latest_summary, run_main, seed_gate_history  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

# Reports one unit; with FAKE_TICKS set it starts a grandchild that ticks that file, then never ends.
_FAKE = """\
import json, os, subprocess, sys, time
from pathlib import Path
Path(os.environ['FLEET_GATE_UNIT_REPORT']).write_text(
    json.dumps({'unit': 'steady', 'status': 'pass', 'seconds': 0.1}) + chr(10), encoding='utf-8')
ticks = os.environ.get('FAKE_TICKS')
if ticks:
    subprocess.Popen([sys.executable, '-c',
                      'import time, pathlib' + chr(10) + 'p = pathlib.Path(%r)' % ticks + chr(10)
                      + 'while True:' + chr(10) + '    p.open("a").write("x")' + chr(10) + '    time.sleep(0.1)'])
    time.sleep(600)
"""


def make_repo() -> Path:
    repo = init_repo()
    (repo / "tests").mkdir()
    (repo / "tests" / "run_weekly_units.py").write_text(_FAKE, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "tests"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "fake dispatcher"], check=True, capture_output=True)
    return repo


made: list[Path] = []
try:
    repo = make_repo()
    made.append(repo)
    seed_gate_history()

    # ---- a leg past its ceiling: its whole tree ended, not-confirmed, heartbeat shown ----
    ticks = Path(tempfile.mkdtemp(prefix="weekly_burst_ticks_"))
    made.append(ticks)
    saved_ceiling, saved_beat = burst.LEG_CEILING_S, burst.HEARTBEAT_S
    unbuffered_before = os.environ.get("PYTHONUNBUFFERED")
    burst.LEG_CEILING_S, burst.HEARTBEAT_S = 20, 1
    try:
        started = time.monotonic()
        code, text = run_main(repo, "--skip-hermetic", env={"FAKE_TICKS": str(ticks / "ticks")})
        took = time.monotonic() - started
    finally:
        burst.LEG_CEILING_S, burst.HEARTBEAT_S = saved_ceiling, saved_beat
    summary = latest_summary(STATE)
    slow = summary["legs"][0]
    check(code == 3 and summary["verdict"] == "not-confirmed" and slow["leg"] == "units"
          and slow["state"] == "not-confirmed" and "process tree ended" in slow.get("reason", "") and took < 300,
          f"a leg past its ceiling is not-confirmed, exit 3, and does not wait it out ({code}, {slow}, {took:.0f} s)")
    size = (ticks / "ticks").stat().st_size if (ticks / "ticks").exists() else -1
    time.sleep(1.0)
    after = (ticks / "ticks").stat().st_size if (ticks / "ticks").exists() else -1
    check(size > 0 and after == size, f"the leg's grandchild was ended with it ({size} -> {after} bytes)")
    check("finished" not in summary, "the engine's final summary replaced the provisional one")
    check("⏳ units: still running" in text, f"a heartbeat shows the running leg ({text[-400:]!r})")
    check(os.environ.get("PYTHONUNBUFFERED") == unbuffered_before and burst.weekly_burst.run_leg is burst._engine_run_leg,
          "the run's unbuffered legs and engine routing are undone after it")

    # ---- no coverage map is built from a gate leg that was cut short ----
    progress = burst._Progress(STATE / "weekly-burst", "20000101T000000Z")
    progress.timed_out.add("hermetic-gate")
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        skipped = progress.ratchet_leg(None, "coverage-map", ["--build-map", "x"], repo, STATE / "never.log")
    check(skipped["state"] == "not-confirmed" and not (STATE / "never.log").exists()
          and "coverage-map: not built" in said.getvalue(),
          f"the coverage map is not built from a gate leg that did not finish ({skipped})")

    # ---- a run ended mid-leg still leaves its summary, the running leg not-confirmed ----
    def _ended_from_outside(*_args, **_kw):
        raise KeyboardInterrupt  # stands in for the launcher ending the job mid-leg

    saved_run_leg = burst._engine_run_leg
    burst._engine_run_leg = _ended_from_outside
    try:
        run_main(repo, "--skip-hermetic")
        check(False, "the interrupted run propagates the interruption")
    except KeyboardInterrupt:
        pass
    finally:
        burst._engine_run_leg = saved_run_leg
    summary = latest_summary(STATE)
    check(summary.get("finished") is False and summary["verdict"] == "not-confirmed"
          and summary["legs"] == [{"leg": "units", "state": "not-confirmed", "reason": burst.UNFINISHED}],
          f"a run ended mid-leg leaves its summary with that leg not-confirmed ({summary})")
    # ---- a stuck standalone suite is ended and fails, it does not hold the gate open ----
    class _StuckSuite:
        """Stands in for a suite process that never ends until its tree is ended."""
        args = ["suite"]
        pid = 0
        returncode = None

        def __init__(self, *_args, **_kw):
            self.calls = 0

        def communicate(self, timeout=None):
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired(self.args, timeout)
            return "last words of the stuck suite\n", ""

    ended: list = []
    said = io.StringIO()
    with mock.patch.object(shared.subprocess, "Popen", _StuckSuite), \
            mock.patch.object(shared, "_end_suite_tree", ended.append), contextlib.redirect_stdout(said):
        result = shared._subprocess_unit_check("stuck_suite", "never_runs.py")
    check(result == (1, 1, 0) and len(ended) == 1
          and f"did not finish within {shared.SUITE_TIMEOUT_S} s" in said.getvalue()
          and "last words of the stuck suite" in said.getvalue(),
          f"a stuck suite is ended and fails with its reason and output ({result}, {said.getvalue()!r})")

    # ---- a suite that outlives its stall threshold leaves every thread's stack where the gate log can name it ----
    suite_dir = Path(tempfile.mkdtemp(prefix="weekly_burst_stall_suite_"))
    made.append(suite_dir)
    stand_in = suite_dir / "stand_in_suite.py"
    stand_in.write_text(
        "import sys, threading, time\n"
        f"sys.path.insert(0, {str(REPO / 'tests' / '_lib')!r})\n"
        "from check_harness import CheckHarness\n"
        "h = CheckHarness()\n"
        "h.arm_stall_dump(1)\n"
        "def wedged_worker_thread():\n"
        "    time.sleep(SLEEP)\n"
        "threading.Thread(target=wedged_worker_thread, daemon=True).start()\n"
        "time.sleep(SLEEP)\n"
        "h.report_and_exit('stand_in_suite')\n", encoding="utf-8")
    dump_dirs: list[Path] = []
    real_mkdtemp = tempfile.mkdtemp

    def recording_mkdtemp(*args, **kw):
        path = Path(real_mkdtemp(*args, **kw))
        if kw.get("prefix") == "suite-stacks-":
            dump_dirs.append(path)
        return path

    def run_stand_in(sleep_s: int, timeout_s: int):
        stand_in.write_text(stand_in.read_text(encoding="utf-8").replace("SLEEP", str(sleep_s)), encoding="utf-8")
        said_here = io.StringIO()
        with mock.patch.object(shared.tempfile, "mkdtemp", recording_mkdtemp), \
                mock.patch.object(shared, "SUITE_TIMEOUT_S", timeout_s), contextlib.redirect_stdout(said_here):
            outcome = shared._subprocess_unit_check("stand_in_suite", str(stand_in))
        return outcome, said_here.getvalue()

    saved_text = stand_in.read_text(encoding="utf-8")
    result, text = run_stand_in(120, 8)
    dump_dir = dump_dirs[-1]
    dump_file = dump_dir / "stacks.txt"
    dump_text = dump_file.read_text(encoding="utf-8") if dump_file.exists() else ""
    check(result == (1, 1, 0) and "wedged_worker_thread" in dump_text and "Thread 0x" in dump_text
          and str(dump_file) in text and "wedged_worker_thread" in text,
          f"a timed-out suite's thread stacks are in the dump file and the gate output ({result}, {text!r})")
    check(dump_dir.is_relative_to(Path(tempfile.gettempdir()))
          and not dump_dir.is_relative_to(REPO),
          f"the dump is under the temp dir, never the repo or hooks/state ({dump_dir})")
    remove_dir(dump_dir)

    stand_in.write_text(saved_text, encoding="utf-8")
    result, text = run_stand_in(3, 60)
    check(result == (0, 1, 0) and dump_dirs[-1].is_dir() and (dump_dirs[-1] / "stacks.txt").stat().st_size > 0
          and "stall dump of stand_in_suite" in text,
          f"a suite that outlives the threshold but finishes still keeps and names its dump ({result}, {text!r})")
    remove_dir(dump_dirs[-1])

    stand_in.write_text(saved_text.replace("h.arm_stall_dump(1)", "h.arm_stall_dump(30)"), encoding="utf-8")
    result, text = run_stand_in(2, 60)
    check(result == (0, 1, 0) and not dump_dirs[-1].exists() and "stall dump" not in text,
          f"a suite that finishes under the threshold leaves no dump file or folder behind ({result}, {text!r})")
finally:
    for path in made:
        remove_dir(path)
    remove_dir(STATE)

_h.report_and_exit("test_burst_bounds")
