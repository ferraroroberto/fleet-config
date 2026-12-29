"""Browser leg of the design-review suite (fleet-config#971).

Drives `measure` and the walk against the static fixture pages in
`tests/fixtures/design_review/` through whichever sibling fleet checkout has Playwright in its
`.venv` (project-scaffolding, then app-launcher). The full run is about 78 walks, each two real browser
launches (light + dark): ~34 minutes. The merge gate runs it only when the design-review surface changed
(`tests/acceptance/gate_routing.py`), and then only the smoke walks, one part per rule family (`SMOKE_PARTS`
below); the rest is reported as not run, so the gate shows it as partly run and never as a pass. The full run
lives in the nightly job (`.claude/skills/design-review-nightly/`) and on `GATE_FULL=1`, which a lane changing the
measurement code sets to prove it before merging. No sibling Playwright is reported as a skip -- never a pass.

The pure-logic leg is the suites in `tests/unit/design_review/`.

The walks are ordered modules in this folder, imported one after another: they share the sibling interpreter,
the throwaway state dir and a few results (`by_id`), so each part imports what an earlier one built (see `_suite.py`).
A part that has smoke walks runs them first and then calls `smoke_cut()`, which ends it in a smoke run. A smoke run
runs its parts as child processes, `SMOKE_WORKERS` at a time, each one a full entry run of that single part
(`DESIGN_REVIEW_PART`), so the walks overlap instead of queueing; a full run keeps one process and the order.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/e2e/design_review_browser/test_design_review_browser.py`  (also invoked by tests/run_acceptance.py; set `GATE_FULL=1` for every walk)
"""
from __future__ import annotations

import importlib
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from _suite import FULL, SmokeCut, _h, interp
from acceptance.shared import SKIP_EXIT
from check_harness import PARTLY_EXIT
from no_window import NO_WINDOW

# Every part in run order, with its rule family; `smoke` parts run in a smoke run (up to their `smoke_cut()`), the rest only in a full one.
PARTS = (
    ("measure_fixture", "measure CLI and the fixture's screens", False),
    ("layout_rules", "layout", True),
    ("text_rules", "text", True),
    ("type_and_overlay_rules", "type and overlay", True),
    ("popovers_and_walks", "popovers", True),
    ("inventory_and_e2e", "inventory and the end-to-end walk", False),
    ("sheet_fit", "sheet fit", False),
    ("spacing_rules", "spacing", True),
    ("boundary_rules", "boundary", False),
    ("tells_rules", "tells", False),
    ("surface_map_walk", "the surface-map walk", True),
)
# Browsers launched at once in a smoke run: enough to finish the longest part's time, few enough not to starve a box that other lanes share.
SMOKE_WORKERS = 3
# Started first: it is the longest part (two devices, two themes), so starting it last would end the run after it alone.
LONGEST_PART = "surface_map_walk"
PART_ENV = "DESIGN_REVIEW_PART"
PART_TIMEOUT_S = 900


def _run_part(name: str, family: str) -> None:
    """Import `name`, ending quietly at its `smoke_cut()` and recording that the rest did not run."""
    try:
        importlib.import_module(name)
    except SmokeCut:
        _h.skip(f"smoke run: {family} ({name}) ran its smoke walks only -- the rest runs nightly and on GATE_FULL=1")


def _spawn_part(name: str) -> "subprocess.CompletedProcess[str]":
    """One smoke part as its own run of this file; a part past its timeout is a failed part, not a raised error."""
    argv = [sys.executable, str(Path(__file__).resolve())]
    try:
        return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=PART_TIMEOUT_S, env={**os.environ, PART_ENV: name}, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, stdout="", stderr=f"part timed out after {PART_TIMEOUT_S}s")


def _smoke_run() -> None:
    smoke = sorted(((n, f) for n, f, is_smoke in PARTS if is_smoke), key=lambda nf: nf[0] != LONGEST_PART)
    with ThreadPoolExecutor(max_workers=SMOKE_WORKERS) as pool:
        results = list(pool.map(lambda nf: _spawn_part(nf[0]), smoke))
    for (name, family), proc in zip(smoke, results):
        if proc.returncode in (0, PARTLY_EXIT):
            _h.check(True, f"smoke part {name} passed")
            if proc.returncode == PARTLY_EXIT:
                _h.skip(f"smoke run: {family} ({name}) ran its smoke walks only -- the rest runs nightly and on GATE_FULL=1")
        else:
            tail = "\n".join(((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()[-25:])
            _h.check(False, f"smoke part {name} ({family}) exited {proc.returncode}:\n{tail}")
    for name, family, is_smoke in PARTS:
        if not is_smoke:
            _h.skip(f"smoke run: {family} ({name}) NOT run -- the nightly run and GATE_FULL=1 run it")


if interp is None:
    _h.skip("browser leg: no sibling .venv with Playwright (project-scaffolding, app-launcher) -- fixture walk NOT verified")
elif os.environ.get(PART_ENV):
    _only = os.environ[PART_ENV]
    _run_part(_only, next(f for n, f, _ in PARTS if n == _only))
elif FULL:
    for _name, _family, _smoke in PARTS:
        _run_part(_name, _family)
else:
    _smoke_run()

_h.report_and_exit("test_design_review_browser", skip_code=SKIP_EXIT)
