"""Tests for the gate's parallel run: worker processes, listed order, the serial lane and a worker that dies.

A stand-in gate with a handful of units runs once serially and once in workers, through the same `Plan`. The two
must read the same: the printed text, the tally, the unit report (seconds aside) and the leftover folders. The
schedule and the worker count are checked as plain functions.

Run: `.venv/Scripts/python.exe tests/unit/unit_history/test_parallel_run.py` (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
from acceptance.run_env.temp_dir import TEMP_ENV_VARS  # noqa: E402
from acceptance.run_history import capacity, shared_state  # noqa: E402
from acceptance.run_history.parallel import Schedule  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402
from throwaway_dir import temp_dir  # noqa: E402
from unit_history import ledger  # noqa: E402

_h = CheckHarness()
check = _h.check

RUN_TIMEOUT_S = 300

# argv: `serial` or `parallel` to run the plan, `--worker N` for the pool's own processes.
STAND_IN = f"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path
for part in ("skills/_lib", "tests", "tests/_lib"):
    sys.path.insert(0, str(Path({str(REPO)!r}) / part))
sys.stdout.reconfigure(encoding="utf-8")
from acceptance.run_env import temp_dir
from acceptance.run_history import unit_worker
from acceptance.run_history.fast_tier import Plan
from acceptance.run_history.parallel import Pool
from acceptance.run_history.tally import Tally

SPANS = Path(os.environ["SPANS"])
RED_FAST = os.environ.get("RED_FAST") == "1"

def span(name, seconds):
    started = time.time()
    time.sleep(seconds)
    (SPANS / name).write_text(json.dumps([started, time.time()]), encoding="utf-8")

def slow_first():
    span("slow_first", 0.6)
    print("OK    slow_first é")
    return 0, 1

def patches_env():
    os.environ["LEFT_BEHIND"] = "1"
    subprocess.run([sys.executable, "-c", "print('from a child')"])
    return 0, 2

def shares_a():
    span("shares_a", 0.4)
    return 0, 1

def shares_b():
    span("shares_b", 0.4)
    return 0, 1

def leaves_a_folder():
    (Path(tempfile.gettempdir()) / "left-over").mkdir()
    return 0, 1

def goes_red():
    print("FAIL  goes_red: the reason")
    return 1, 3

def skips():
    return 0, 0, 1

def raises():
    raise RuntimeError("boom-marker")

def after_the_death():
    return 0, 1

def dies():
    if "--worker" in sys.argv:
        os._exit(7)
    return 1, 1

plan = Plan()
for fn in (slow_first, patches_env, shares_a, shares_b, leaves_a_folder, goes_red):
    plan.run_unit(fn)
plan.run_unit3(skips)
if os.environ.get("ROUGH") == "1":
    plan.run_unit(raises)
    plan.run_unit(dies)
    plan.run_unit(after_the_death)

if sys.argv[1] == "--worker":
    sys.exit(unit_worker.serve(plan.steps(), int(sys.argv[2])))
tally = Tally()
env = dict(os.environ)
with temp_dir.isolated_temp_dir():
    pool = None
    if sys.argv[1] == "parallel":
        pool = Pool([sys.executable, __file__, "--worker"], 3, env, {{"shares_a", "shares_b"}}, {{"slow_first": 9.0}})
    fast = {{"goes_red", "skips"}} if RED_FAST else set()
    stopped = plan.run(tally, fast, True, pool)
    if pool:
        pool.__exit__()
    print("SUMMARY " + json.dumps([stopped, tally.failures, tally.total, tally.skipped, tally.failed_units,
                                   temp_dir._recorded_leaks]))
"""


def run(folder: Path, mode: str, **extra: str) -> dict:
    """One run of the stand-in gate: its text, its summary line, its unit report and when its units ran."""
    work = folder / "-".join([mode, *extra])
    (work / "spans").mkdir(parents=True)
    (work / "temp").mkdir()  # a worker that is ended on purpose cannot remove its own folders
    report = work / "units.jsonl"
    env = {**os.environ, "SPANS": str(work / "spans"), ledger.UNIT_REPORT_ENV: str(report), **extra,
           **dict.fromkeys(TEMP_ENV_VARS, str(work / "temp"))}
    for name in (ledger.ONLY_ENV, ledger.CURRENT_UNIT_ENV, ledger.EARLY_STOP_ENV):
        env.pop(name, None)
    res = subprocess.run([sys.executable, str(folder / "stand_in.py"), mode], capture_output=True, env=env,
                         text=True, encoding="utf-8", timeout=RUN_TIMEOUT_S, creationflags=NO_WINDOW)
    text, _, summary = res.stdout.partition("SUMMARY ")
    check(bool(summary), f"{mode} {extra}: the stand-in gate reached its end ({res.returncode}, {res.stderr[-600:]})")
    rows = [json.loads(line) for line in report.read_text(encoding="utf-8").splitlines()]
    spans = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in (work / "spans").iterdir()}
    return {"text": text, "summary": json.loads(summary or "[]"), "rows": rows, "spans": spans}


def reported(result: dict) -> list:
    return [{k: v for k, v in row.items() if k != "seconds"} for row in result["rows"]]


def overlap(one: list, two: list) -> bool:
    return one[0] < two[1] and two[0] < one[1]


with temp_dir("parallel_run_") as tmp:
    (tmp / "stand_in.py").write_text(STAND_IN, encoding="utf-8")

    serial, parallel = run(tmp, "serial"), run(tmp, "parallel")
    check(sorted(parallel["text"].splitlines()) == sorted(serial["text"].splitlines())
          and "from a child" in parallel["text"], f"both runs print the same lines, a child's included ({parallel['text']!r})")
    check(parallel["summary"] == serial["summary"] and serial["summary"][1:5] == [1, 9, 1, ["goes_red"]],
          f"both runs give the same totals, failed units and leftover folders ({serial['summary']}, {parallel['summary']})")
    check(serial["summary"][5] == [["leaves_a_folder", ["left-over"]]], "a folder left in a worker's own temp root names its unit")
    check(reported(parallel) == reported(serial) and len(serial["rows"]) == 7,
          f"the unit report holds the same rows in the listed order ({[r['unit'] for r in parallel['rows']]})")
    spans = parallel["spans"]
    check(not overlap(spans["shares_a"], spans["shares_b"]), "two units of the serial lane never run at once")
    check(overlap(spans["slow_first"], spans["shares_a"]) or overlap(spans["slow_first"], spans["shares_b"]),
          "the serial lane runs beside the other units")

    rough = run(tmp, "parallel", ROUGH="1")
    status = {row["unit"]: row["status"] for row in rough["rows"]}
    check(status.get("raises") == "fail" and "boom-marker" in rough["text"], "a unit that raises in a worker is a red unit with its traceback")
    check(status.get("dies") == "fail" and "worker died (exit 7)" in rough["text"], "a unit whose worker died is red, never missing")
    check(status.get("after_the_death") == "pass" and rough["summary"][4] == ["goes_red", "raises", "dies"],
          f"the units after a dead worker still run ({rough['summary']})")

    red = run(tmp, "parallel", RED_FAST="1")
    check("1 of 2 fast units failed (goes_red)" in red["summary"][0] and [r["unit"] for r in red["rows"]] == ["goes_red", "skips"],
          f"a red fast unit stops a parallel run after the fast tier ({red['summary']})")

schedule = Schedule(["quick", "lane_b", "new", "slow", "lane_a"], {"quick": 1, "slow": 9, "lane_a": 8, "lane_b": 2}, {"lane_a", "lane_b"})
first = [schedule.take() for _ in range(3)]
check(first == ["lane_a", "new", "slow"], f"the lane's slowest starts first, then an untimed unit, then the slowest ({first})")
schedule.done("slow")
check(schedule.take() == "quick", "a second lane unit is not handed out while one runs")
schedule.done("lane_a")
check(schedule.take() == "lane_b" and schedule.take() is None, "the lane goes on when its unit ends, and then nothing is left")

check(capacity.worker_count(6, 0.0) == 4 and capacity.worker_count(64, 0.0) == capacity.MAX_WORKERS, "an idle machine gets what its cores carry, up to the cap")
check(capacity.worker_count(16, 0.5) == 5 and capacity.worker_count(16, 1.0) == 4 and capacity.worker_count(4, 1.0) == capacity.MIN_WORKERS,
      "a busy machine gets fewer, never under a quarter of its cores")
check(capacity.worker_count(16, None) == capacity.worker_count(16, 1.0), "a load that cannot be read counts as busy, not as idle")
busy = capacity.cpu_busy()
check(busy is None or 0.0 <= busy <= 1.0, f"the live load is a share or unknown ({busy})")
check(shared_state.unknown_rows([]) == sorted(shared_state.SERIAL_UNITS) and shared_state.unknown_rows(shared_state.SERIAL_UNITS) == [],
      "a serial row that names no unit is reported")

_h.report_and_exit("test_parallel_run")
