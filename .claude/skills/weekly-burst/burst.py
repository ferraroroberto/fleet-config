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
  trend     the spawn and flake rules the merge gate no longer runs: units whose median spawns rose
            against the week before and the open flakes with their age (`unit_history/trend.py`),
            printed and written to the summary's `trend`; a reading only, it never changes the verdict

Results go to `<hooks state dir>/weekly-burst/<utc>.json` plus one log per leg, never next to the
code; the last `KEEP_RUNS` runs are kept. Exit 0 when every leg is green, 1 when any unit is red,
3 when a leg could not be established (no clone, no ledger rows, a leg past its ceiling): its own
state, never a pass. No model is involved, so the launcher calls this script directly rather than
`claude_progress.py`.

What this file adds around the engine, because the launcher ends a job that prints nothing for an hour
and a loaded box can take longer than that over the hermetic gate:

  - each leg runs unbuffered, so its log shows where it is while it runs;
  - a heartbeat line every `HEARTBEAT_S` while a leg runs;
  - the evidence helper ends a test leg's process tree after `LEG_CEILING_S` (`--timeout-s`); that leg
    is `not-confirmed`, and no coverage map is built from a gate leg that did not finish;
  - a provisional summary is written before and after every leg, the running leg `not-confirmed`
    ("started, never finished"); the engine's final summary replaces it, so a run ended from outside
    still leaves its `<utc>.json`.
"""
from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import gate_evidence  # noqa: E402
from fleet_core import hooks_state, runtime_files  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from unit_history import ledger, trend, weekly_burst  # noqa: E402

KEEP_RUNS = weekly_burst.KEEP_RUNS
GATE_EVIDENCE = REPO / "skills" / "_lib" / "gate_evidence.py"


def _packaged_test_value() -> Path:
    """The pinned `fleet-ratchets` package's test-value ratchet: the engine runs it by file path in each tree."""
    spec = importlib.util.find_spec("fleet_ratchets.test_value_ratchet")
    if spec is None or not spec.origin:
        raise SystemExit("fleet-ratchets is not installed in this venv; run pip install -r requirements.txt")
    return Path(spec.origin)


_prune = weekly_burst.prune
# The unloaded hermetic gate takes about 45 minutes and a loaded box has taken almost two and a half
# hours; the heartbeat keeps the Job alive meanwhile, so this only has to end a leg that would never end.
LEG_CEILING_S = 240 * 60
# Well inside the launcher's one hour of silence before it ends a job.
HEARTBEAT_S = 600
UNFINISHED = "started, never finished"
_engine_run_leg = weekly_burst.run_leg
_engine_ratchet_leg = weekly_burst.ratchet_leg


def results_dir() -> Path:
    return runtime_files.make_dirs(hooks_state.state_dir() / "weekly-burst", parents=True, exist_ok=True)


def _gate_evidence_leg(label: str, tree: Path, command: List[str]) -> List[str]:
    """Each leg runs through the evidence helper, which records its units in the hooks-state ledger."""
    return [sys.executable, str(GATE_EVIDENCE), "run", "--label", label, "--units", "--repo", str(tree),
            "--timeout-s", str(LEG_CEILING_S), "--", *command]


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
        if leg.get("exit") == gate_evidence.TIMED_OUT_EXIT:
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


def _previous_trend(folder: Path, stamp: str) -> Optional[Dict[str, Any]]:
    """The `trend` of the newest earlier summary that holds one; None when there is none."""
    for path in sorted(folder.glob("*.json"), reverse=True):
        if path.stem >= stamp:
            continue
        try:
            earlier = json.loads(path.read_text(encoding="utf-8")).get("trend")
        except (OSError, ValueError):
            continue
        if isinstance(earlier, dict):
            return earlier
    return None


def _add_trend(target: Path) -> None:
    """Add the spawn and flake trend to the finished summary and print it; the verdict is untouched."""
    try:
        summary = json.loads(target.read_text(encoding="utf-8"))
        if summary.get("finished") is False:
            return  # the provisional summary of a run the engine never finished: nothing to add a trend to
        report = trend.build(REPO, ledger.load(), datetime.now(timezone.utc), _previous_trend(target.parent, target.stem))
    except (OSError, ValueError, ImportError, AttributeError) as exc:
        # The ratchet module is loaded by path, so a change to it can break the reading without breaking the burst.
        print(f"⚠️ trend: not confirmed -- {type(exc).__name__}: {exc}", flush=True)
        return
    summary["trend"] = report
    tmp = target.with_suffix(".json.tmp")
    # runtime-write-exempt: the summary sits in the hooks state dir, outside the code folders
    tmp.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)  # must-use-exempt: one writer per summary, this run
    print("📈 trend (a reading, never a verdict):\n" + "\n".join(f"  {line}" for line in trend.render(report)), flush=True)


def main(argv: Optional[List[str]] = None) -> int:
    ensure_utf8_stdio()
    burst = weekly_burst.Burst(repo=REPO, ledger=ledger.ledger_path(), coverage_map=ledger.coverage_map_path(),
                               results_dir=results_dir(), ratchet=_packaged_test_value(),
                               # The coverage map needs every unit, so a red one never ends the leg early.
                               gate=["tests/run_acceptance.py", "--no-fail-fast"],
                               weekly=["tests/run_weekly_units.py"], leg_argv=_gate_evidence_leg)
    progress = _Progress(burst.results_dir, weekly_burst._stamp())
    with _routed_through(progress):
        code = weekly_burst.main(argv, burst)
    # The engine's final summary replaced the provisional one; a run that ended before writing it has none.
    if progress.target.exists():
        _add_trend(progress.target)
    return code


if __name__ == "__main__":
    sys.exit(main())
