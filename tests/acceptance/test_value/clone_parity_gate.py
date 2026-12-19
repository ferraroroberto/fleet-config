"""Fresh-clone spawn parity stage.

A unit whose spawn count is higher in a fresh clone than its baseline entry passes in this tree
and fails the weekly burst's fresh-clone gate days later. This stage reads the run's live
spawn report and the fresh-clone counts `clone_baseline.py refresh` recorded for this tree, and fails such
a unit by name with both counts; with no record for this tree, a spawn baseline changed in this diff fails
until a refresh measures it. The rules: `skills/_lib/unit_history/clone_baseline.py`.

It runs next to the test-value ratchet, after every other unit, so the live spawn report holds the run.
No live report (a bare `run_acceptance.py`) is NOT CONFIRMED and fails, as the ratchet does.
"""
from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path
from typing import Dict, Tuple

from unit_history import clone_baseline, ledger

from acceptance.shared import REPO, _Checker


def live_spawns(report: Path) -> Dict[str, int]:
    """Per-unit spawns of this run so far, from the probe's live report."""
    spawns: Dict[str, int] = defaultdict(int)
    for row in ledger.read_report(report):
        spawns[str(row.get("unit") or "")] += 1
    return dict(spawns)


def _clone_spawn_parity_check() -> Tuple[int, int]:
    check = _Checker()
    tree, report = os.environ.get(ledger.TREE_ENV), os.environ.get(ledger.SPAWN_REPORT_ENV)
    if not (tree and report):
        check("clone spawn parity: NOT CONFIRMED -- no live spawn report or tree hash; run the gate "
              "through gate_evidence.py run", False)
        return check.failures, check.total
    ok, lines = clone_baseline.gate_verdict(REPO, tree, live_spawns(Path(report)))
    state = "OK" if ok else "NOT CONFIRMED" if ok is None else "FAIL"
    check(f"clone spawn parity: {state}", ok is True, "\n".join(lines))
    if ok:
        for line in lines:
            print(f"        | {line}")
    return check.failures, check.total
