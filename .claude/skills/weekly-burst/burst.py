"""The weekly burst: the burn/load/wall-clock units, the hermetic re-run and the runtime medians.

    python .claude/skills/weekly-burst/burst.py [--median-runs N] [--skip-hermetic]

The engine is project-scaffolding's vendored `weekly_burst.py` (`skills/_lib/unit_history/weekly_burst.py`,
`[vendored]` in `.fleet.toml`); this file says what it runs here and where it writes. Each leg runs
through `gate_evidence run --units`, so it is recorded in the unit ledger under its own label and the
per-unit medians can tell it apart from the per-change gate (`gate`):

  units     `tests/run_weekly_units.py` in this working tree  (label `weekly-units`)
  hermetic  a fresh detached clone of this checkout's HEAD runs `tests/run_weekly_units.py` and the
            full `tests/run_acceptance.py`, so a unit that leans on a gitignored file, the
            checkout folder name or a `.venv` this tree happens to have goes red here
            (labels `weekly-hermetic-units`, `weekly-hermetic-gate`)
  coverage  the hermetic gate leg runs under the spawn probe's coverage half; its report becomes the
            weekly coverage map (`<hooks state dir>/test-value-coverage-map.json`) the test-value
            ratchet's `new-test-value` rule reads
  hermetic-rule  the test-value ratchet's `hermetic` rule over the ledger: a unit red in the fresh
            clone but green in the primary checkout fails unless baselined
  medians   per-unit median seconds over the last N `gate` runs in the ledger

Results go to `<hooks state dir>/weekly-burst/<utc>.json` plus one log per leg, never next to the
code; the last `KEEP_RUNS` runs are kept. Exit 0 when every leg is green, 1 when any unit is red,
3 when a leg could not be established (no clone, no ledger rows, a leg past its ceiling): its own
state, never a pass. No model is involved, so the launcher calls this script directly rather than
`claude_progress.py`.

What this file adds around the engine, because the launcher ends a job that prints nothing for an hour
and a loaded box can take longer than that over the hermetic gate:

  - each leg runs unbuffered, so its log shows where it is while it runs;
  - a heartbeat line every `HEARTBEAT_S` while a leg runs;
  - each test leg runs under `leg_guard.py`, which ends its process tree after `LEG_CEILING_S`; that leg
    is `not-confirmed`, and no coverage map is built from a gate leg that did not finish;
  - a provisional summary is written before and after every leg, the running leg `not-confirmed`
    ("started, never finished"); the engine's final summary replaces it, so a run ended from outside
    still leaves its `<utc>.json`.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from fleet_core import hooks_state, runtime_files  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from unit_history import ledger, weekly_burst  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import leg_guard  # noqa: E402

KEEP_RUNS = weekly_burst.KEEP_RUNS
GATE_EVIDENCE = REPO / "skills" / "_lib" / "gate_evidence.py"
TEST_VALUE = REPO / "scripts" / "test_value_ratchet.py"
LEG_GUARD = Path(__file__).resolve().with_name("leg_guard.py")
_prune = weekly_burst.prune
# The unloaded hermetic gate takes about 45 minutes and a loaded box has taken over an hour; this is
# twice the slow case with room left, and still ends a leg that would otherwise never end.
LEG_CEILING_S = 150 * 60
# Well inside the launcher's one hour of silence before it ends a job.
HEARTBEAT_S = 600
UNFINISHED = "started, never finished"
_engine_run_leg = weekly_burst.run_leg
_engine_ratchet_leg = weekly_burst.ratchet_leg


def results_dir() -> Path:
    return runtime_files.make_dirs(hooks_state.state_dir() / "weekly-burst", parents=True, exist_ok=True)


def _gate_evidence_leg(label: str, tree: Path, command: List[str]) -> List[str]:
    """Each leg runs through the evidence helper, which records its units in the hooks-state ledger."""
    return [sys.executable, str(LEG_GUARD), str(LEG_CEILING_S), "--",
            sys.executable, str(GATE_EVIDENCE), "run", "--label", label, "--units", "--repo", str(tree), "--", *command]


@contextlib.contextmanager
def _heartbeat(name: str, log: Path, every: float) -> Iterator[None]:
    """Print that `name` is still running every `every` seconds until the block ends."""
    done = threading.Event()
    started = time.monotonic()

    def beat() -> None:
        while not done.wait(every):
            try:
                size = f"{log.stat().st_size // 1024} KB"
            except OSError:
                size = "not written yet"
            print(f"⏳ {name}: still running, {(time.monotonic() - started) / 60:.0f} min, log {size}", flush=True)

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


class _Progress:
    """The run's summary so far, rewritten around every leg so a run ended from outside still leaves one."""

    def __init__(self, folder: Path, stamp: str) -> None:
        self.stamp = stamp
        self.target = folder / f"{stamp}.json"
        self.legs: List[Dict[str, Any]] = []
        self.timed_out: set = set()

    def write(self, running: Optional[str] = None) -> None:
        legs = self.legs + ([{"leg": running, "state": weekly_burst.UNKNOWN, "reason": UNFINISHED}] if running else [])
        states = {leg["state"] for leg in legs}
        verdict = weekly_burst.RED if weekly_burst.RED in states else weekly_burst.UNKNOWN
        summary = {"utc": self.stamp, "verdict": verdict, "finished": False, "legs": legs}
        tmp = self.target.with_suffix(".json.tmp")
        # runtime-write-exempt: the summary sits in the hooks state dir, outside the code folders
        tmp.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.target)  # must-use-exempt: one writer per summary, this run

    def run_leg(self, burst: weekly_burst.Burst, name: str, label: str, spec: List[str], tree: Path, log: Path,
                extra_env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        self.write(name)
        with _heartbeat(name, log, HEARTBEAT_S):
            leg = _engine_run_leg(burst, name, label, spec, tree, log, extra_env)
        if leg.get("exit") == leg_guard.TIMED_OUT_EXIT:
            leg.update(state=weekly_burst.UNKNOWN, reason=f"no end within {LEG_CEILING_S // 60} min, process tree ended")
            self.timed_out.add(name)
            print(f"❌ {name}: not-confirmed, no end within {LEG_CEILING_S // 60} min", flush=True)
        self.legs.append(leg)
        self.write()
        return leg

    def ratchet_leg(self, burst: weekly_burst.Burst, name: str, args: List[str], tree: Path,
                    log: Path) -> Dict[str, Any]:
        if name == "coverage-map" and "hermetic-gate" in self.timed_out:
            # A gate that was cut short recorded part of its coverage; a map built from it would be wrong.
            print("❌ coverage-map: not built, the hermetic gate leg did not finish", flush=True)
            leg: Dict[str, Any] = {"leg": name, "state": weekly_burst.UNKNOWN, "reason": "the gate leg did not finish"}
        else:
            self.write(name)
            leg = _engine_ratchet_leg(burst, name, args, tree, log)
        self.legs.append(leg)
        self.write()
        return leg


@contextlib.contextmanager
def _routed_through(progress: _Progress) -> Iterator[None]:
    """Route the engine's legs and stamp through `progress`, with unbuffered legs, for one run."""
    saved = (weekly_burst.run_leg, weekly_burst.ratchet_leg, weekly_burst._stamp)
    unbuffered = os.environ.get("PYTHONUNBUFFERED")
    weekly_burst.run_leg, weekly_burst.ratchet_leg = progress.run_leg, progress.ratchet_leg
    weekly_burst._stamp = lambda: progress.stamp
    # A pipe is block-buffered in large chunks, which leaves a leg's log far behind the leg.
    os.environ["PYTHONUNBUFFERED"] = "1"
    try:
        yield
    finally:
        weekly_burst.run_leg, weekly_burst.ratchet_leg, weekly_burst._stamp = saved
        if unbuffered is None:
            os.environ.pop("PYTHONUNBUFFERED", None)
        else:
            os.environ["PYTHONUNBUFFERED"] = unbuffered


def main(argv: Optional[List[str]] = None) -> int:
    ensure_utf8_stdio()
    burst = weekly_burst.Burst(repo=REPO, ledger=ledger.ledger_path(), coverage_map=ledger.coverage_map_path(),
                               results_dir=results_dir(), ratchet=TEST_VALUE, gate=["tests/run_acceptance.py"],
                               weekly=["tests/run_weekly_units.py"], leg_argv=_gate_evidence_leg)
    with _routed_through(_Progress(burst.results_dir, weekly_burst._stamp())):
        return weekly_burst.main(argv, burst)


if __name__ == "__main__":
    sys.exit(main())
