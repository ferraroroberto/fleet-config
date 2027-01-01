"""Browser leg of the design-review suite (fleet-config#971).

Drives `measure` and the walk against the static fixture pages in
`tests/fixtures/design_review/` through whichever sibling fleet checkout has Playwright in its
`.venv` (project-scaffolding, then app-launcher). The full run is about 78 walks, each two real browser
launches (light + dark): ~14 minutes with the parts in parallel. The merge gate runs it only when the design-review surface changed
(`tests/acceptance/gate_routing.py`), and then only the smoke walks, one part per rule family (`PARTS`
below); the rest is reported as not run, so the gate shows it as partly run and never as a pass. The full run
lives in the nightly job (`.claude/skills/design-review-nightly/`) and on `GATE_FULL=1`, which a lane changing the
measurement code sets to prove it before merging. No sibling Playwright is reported as a skip -- never a pass.

The pure-logic leg is the suites in `tests/unit/design_review/`.

Each part is a module in this folder that stands alone: its own process, throwaway state dir, browsers and, where a
fixture needs HTTP, server on a free port. No part reads what another one built. The entry runs the parts as child
processes (`DESIGN_REVIEW_PART` names the one to run), `SMOKE_WORKERS` or `FULL_WORKERS` at a time. A part that has
smoke walks runs them first and then calls `smoke_cut()`, which ends it there in a smoke run.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/e2e/design_review_browser/test_design_review_browser.py`  (also invoked by tests/run_acceptance.py; set `GATE_FULL=1` for every walk)
"""
from __future__ import annotations

import importlib
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from _suite import FULL, SmokeCut, _h, interp
from acceptance.run_history import capacity
from acceptance.shared import SKIP_EXIT
from check_harness import PARTLY_EXIT
from no_window import NO_WINDOW

# Every part with its rule family, the longest full run first so none is left to run alone at the end. `smoke` parts
# run in a smoke run (up to their `smoke_cut()`), the rest only in a full one.
PARTS = (
    ("layout_rules", "layout", True),
    ("surface_coverage_rules", "Settings gear, overlay coverage and surface ids", False),
    ("sheet_fit", "sheet fit", False),
    ("glance_rules", "glance card growth", False),
    ("type_and_overlay_rules", "type and overlay", True),
    ("dialog_and_casing_rules", "dialogs and casing", False),
    ("text_rules", "text", True),
    ("measure_fixture", "measure CLI and the fixture's screens", False),
    ("popovers_and_walks", "popovers", True),
    ("inventory_and_e2e", "inventory and the end-to-end walk", False),
    ("tells_rules", "tells", False),
    ("row_state_rules", "row states", False),
    ("surface_map_walk", "the surface-map walk", True),
    ("boundary_rules", "boundary", False),
    ("spacing_rules", "spacing", True),
)
# Browsers launched at once in a smoke run: enough to finish the longest part's time, few enough not to starve a box that other lanes share.
SMOKE_WORKERS = 3
# A full run's ceiling; `_full_workers` lowers it to the gate's own worker limit on a small machine.
FULL_WORKERS = 4
# Started first in a smoke run: it is the longest part there (two devices, two themes), so starting it last would end the run after it alone.
LONGEST_PART = "surface_map_walk"
PART_ENV = "DESIGN_REVIEW_PART"
# About three times the longest part on a busy box, so only a stuck part is ended.
PART_TIMEOUT_S = 1500


def _run_part(name: str, family: str) -> None:
    """Import `name`, ending quietly at its `smoke_cut()` and recording that the rest did not run."""
    try:
        importlib.import_module(name)
    except SmokeCut:
        _h.skip(f"smoke run: {family} ({name}) ran its smoke walks only -- the rest runs nightly and on GATE_FULL=1")


def _full_workers() -> int:
    return min(FULL_WORKERS, capacity.worker_count(os.cpu_count() or 1, capacity.cpu_busy()))


def _spawn_part(name: str) -> "subprocess.CompletedProcess[str]":
    """One part as its own run of this file; a part past its timeout is a failed part, not a raised error."""
    argv = [sys.executable, str(Path(__file__).resolve())]
    started = time.monotonic()
    try:
        return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=PART_TIMEOUT_S, env={**os.environ, PART_ENV: name}, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, stdout="", stderr=f"part timed out after {PART_TIMEOUT_S}s")
    finally:
        print(f"part {name}: {time.monotonic() - started:.0f}s", flush=True)


def _run_parts(parts: "list[tuple[str, str]]", workers: int) -> None:
    """Run `parts` as child processes, `workers` at a time; one that skipped a walk is recorded as such, never as a clean pass."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda nf: _spawn_part(nf[0]), parts))
    for (name, family), proc in zip(parts, results):
        if proc.returncode in (0, PARTLY_EXIT):
            _h.check(True, f"part {name} passed")
        if proc.returncode in (PARTLY_EXIT, SKIP_EXIT):
            reasons = [line.strip()[2:] for line in (proc.stdout or "").splitlines() if line.startswith("  - ")]
            _h.skip(f"{name}: " + ("; ".join(reasons) or f"exit {proc.returncode} with no reason printed"))
        elif proc.returncode != 0:
            tail = "\n".join(((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()[-25:])
            _h.check(False, f"part {name} ({family}) exited {proc.returncode}:\n{tail}")


def _smoke_run() -> None:
    _run_parts(sorted(((n, f) for n, f, is_smoke in PARTS if is_smoke), key=lambda nf: nf[0] != LONGEST_PART), SMOKE_WORKERS)
    for name, family, is_smoke in PARTS:
        if not is_smoke:
            _h.skip(f"smoke run: {family} ({name}) NOT run -- the nightly run and GATE_FULL=1 run it")


def _check_every_part_listed() -> None:
    """A part module missing from `PARTS` would never run, and nothing else would say so."""
    here = Path(__file__).resolve()
    modules = {p.stem for p in here.parent.glob("*.py")} - {here.stem, "_suite"}
    listed = [n for n, _, _ in PARTS]
    _h.check(sorted(listed) == sorted(modules), f"PARTS lists every part module once -- {sorted(modules.symmetric_difference(listed))}")


if interp is None:
    _h.skip("browser leg: no sibling .venv with Playwright (project-scaffolding, app-launcher) -- fixture walk NOT verified")
elif os.environ.get(PART_ENV):
    _only = os.environ[PART_ENV]
    _run_part(_only, next(f for n, f, _ in PARTS if n == _only))
else:
    _check_every_part_listed()
    if FULL:
        _run_parts([(n, f) for n, f, _ in PARTS], _full_workers())
    else:
        _smoke_run()

_h.report_and_exit("test_design_review_browser", skip_code=SKIP_EXIT)
