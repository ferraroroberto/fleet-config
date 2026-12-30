"""The gate's run order: units recorded as fast run first, and a red among them ends the run.

The phase functions of `tests/run_acceptance.py` register their units on a `Plan` in the order they are listed;
`Plan.run` runs them in two blocks. The fast tier is every unit whose recorded median is `FAST_SECONDS` or less,
read from the unit ledger, so no list of fast units exists to maintain. A unit with no recorded time is not fast:
it runs in the second block until a run has timed it, and a machine with no ledger runs everything as listed.

The whole fast tier always runs, a unit that raises included, so one run names every fast failure. A red one then
stops the run: `Plan.run` returns the reason, which `report_early_stop` hands to `gate_evidence`, where it makes the
run a failure whatever the exit code says. The units that did not run were never checked.
"""
from __future__ import annotations

import os
import statistics
import traceback
from collections import defaultdict, deque
from pathlib import Path
from typing import (
    AbstractSet,
    Any,
    Callable,
    Deque,
    Dict,
    FrozenSet,
    Iterable,
    List,
    Mapping,
    Optional,
    Tuple,
)

from fleet_core import runtime_files
from unit_history import ledger

from acceptance.run_env.temp_dir import add_unit_leaks
from acceptance.run_history.parallel import Pool, write_rows
from acceptance.run_history.tally import Tally

FAST_SECONDS = 10.0
# A unit's last runs: enough that one loaded-box run does not move the median, recent enough to follow a change.
HISTORY_RUNS = 20
GATE_LABEL = "gate"


def recorded_medians(rows: Iterable[Mapping[str, Any]]) -> Dict[str, float]:
    """Each unit's median seconds over its last gate runs. A failed run is left out: it may have ended early."""
    recent: Dict[str, Deque[float]] = defaultdict(lambda: deque(maxlen=HISTORY_RUNS))
    for row in rows:
        seconds = row.get("seconds")
        if (row.get("kind") == "unit" and row.get("label") == GATE_LABEL and row.get("status") != ledger.FAIL
                and isinstance(seconds, (int, float))):
            recent[str(row.get("unit"))].append(float(seconds))
    return {unit: statistics.median(times) for unit, times in recent.items()}


def fast_units(medians: Mapping[str, float]) -> FrozenSet[str]:
    return frozenset(unit for unit, median in medians.items() if median <= FAST_SECONDS)


class Plan:
    """The units of one run, registered with the same three calls `Tally` runs them with."""

    def __init__(self) -> None:
        self._steps: List[Tuple[str, Callable[[Tally], None]]] = []

    def run_unit(self, check_fn: Callable[[], Tuple[int, int]]) -> None:
        self._steps.append((check_fn.__name__, lambda tally: tally.run_unit(check_fn)))

    def run_unit3(self, check_fn: Callable[[], Tuple[int, int, int]]) -> None:
        self._steps.append((check_fn.__name__, lambda tally: tally.run_unit3(check_fn)))

    def run_suite(self, label: str, test_file: str) -> None:
        self._steps.append((label, lambda tally: tally.run_suite(label, test_file)))

    def steps(self) -> Dict[str, Callable[[Tally], None]]:
        """Every unit by name. A name taken twice is an error: a worker could not tell the two apart."""
        names = [name for name, _step in self._steps]
        if len(set(names)) != len(names):
            raise ValueError(f"units registered twice: {sorted({n for n in names if names.count(n) > 1})}")
        return dict(self._steps)

    @staticmethod
    def _run_in(pool: Pool, block: List[Tuple[str, Callable[[Tally], None]]], tally: Tally) -> None:
        for answer in pool.run([name for name, _step in block]):
            print(answer["output"], end="", flush=True)
            write_rows(answer["rows"])
            add_unit_leaks(answer["unit"], answer["leaks"])
            tally.add(*answer["result"], unit=answer["unit"])

    def blocks(self, fast: AbstractSet[str]) -> Tuple[List[Tuple[str, Callable[[Tally], None]]], ...]:
        """`(fast tier, the rest)`, each in the listed order."""
        return ([step for step in self._steps if step[0] in fast],
                [step for step in self._steps if step[0] not in fast])

    def block_names(self, fast: AbstractSet[str]) -> List[str]:
        """What `run` hands `enter` as each block that has units starts, in that order."""
        first, rest = self.blocks(fast)
        later = "slower units" if first else "units"
        return [name for name, block in (("fast units", first), (later, rest)) if block]

    def run(self, tally: Tally, fast: AbstractSet[str], fail_fast: bool = True, pool: Optional[Pool] = None,
            enter: Callable[[str], None] = lambda _name: None) -> str:
        """Run the fast tier, then the rest, in `pool` when there is one; the early-stop reason, or "" when every
        unit ran."""
        first, rest = self.blocks(fast)
        names = self.block_names(fast)
        if first:
            print(f"Fast tier: {len(first)} units with a recorded median of {FAST_SECONDS:g} s or less run first, "
                  f"then {len(rest)} others", flush=True)
        failed_before = len(tally.failed_units)
        if first:
            enter(names[0])
        if pool:
            self._run_in(pool, first, tally)
        else:
            for name, step in first:
                try:
                    step(tally)
                except Exception:  # noqa: BLE001 -- one broken unit must not hide the other fast failures
                    traceback.print_exc()
                    tally.add(1, 1, unit=name)
        failed = tally.failed_units[failed_before:]
        if failed and rest and fail_fast:
            return (f"{len(failed)} of {len(first)} fast units failed ({', '.join(failed)}); "
                    f"{len(rest)} slower units did not run")
        if rest:
            enter(names[-1])
        if pool:
            self._run_in(pool, rest, tally)
        else:
            for _name, step in rest:
                step(tally)
        return ""


def report_early_stop(reason: str) -> None:
    """Tell `gate_evidence` the run stopped early; a plain run has nobody to tell, and exits 1 all the same."""
    path = os.environ.get(ledger.EARLY_STOP_ENV)
    if not path:
        return
    try:
        runtime_files.save_text(Path(path), reason, encoding="utf-8")
    except OSError as exc:
        print(f"⚠️ early stop not reported to gate_evidence ({type(exc).__name__}); the run still fails")
