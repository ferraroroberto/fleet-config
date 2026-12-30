"""Shared preamble of the browser leg of the design-review suite: import paths, the harness, the throwaway hooks
state and the sibling interpreter the fixture walks run through.

Imported first by every part, each in its own process, and by the entry (the script's own folder is on `sys.path`).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
sys.path.insert(0, str(REPO / "tests"))

from acceptance.shared import seed_fleet_list_env  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from design_review import capture, plan  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

sys.path.insert(0, str(REPO / "skills" / "_lib" / "design_review"))

_h = CheckHarness()
check = _h.check

# Every hooks-state write in this file lands in a throwaway dir, never in the live one.
STATE = throwaway_dir("design-review-test-state-")
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(STATE)

# The machine's fleet list is gitignored, so a worktree has none; the gate seeds this for its children, a direct run does not.
seed_fleet_list_env()

# ---- browser leg: the static fixture page through a sibling venv --------------

FLEET = REPO.parent


def _walk_failure(screen: object) -> str | None:
    """Why a fixture walk's screen cannot be read, or None when it carries metrics (fleet-config#1447).

    A walk that failed or timed out hands back no screen, an `{"error": ...}` stub, or a screen whose
    `metrics` is None. A leg that indexed `screen["metrics"]` raised TypeError there; it names the walk's
    error in one FAIL line instead, and never reads a missing walk as a pass."""
    if not isinstance(screen, dict) or not screen:
        return "no screen came back from the walk"
    if "error" in screen and "metrics" not in screen:
        return f"walk error: {screen['error']}"
    if not isinstance(screen.get("metrics"), dict):
        return f"no metrics (status={screen.get('status')} reason={screen.get('reason')} error={screen.get('error')})"
    return None


def _walk_run(argv: list, **kw) -> "subprocess.CompletedProcess":
    """`subprocess.run` for a fixture walk, where a timeout is a failed walk (rc 124 + stderr), not a raised TimeoutExpired (fleet-config#1447)."""
    try:
        return subprocess.run(argv, **kw)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, stdout="", stderr=f"walk timed out after {kw.get('timeout')}s")


# The merge gate runs the smoke walks only; the nightly run and `GATE_FULL=1` run every walk.
FULL = os.environ.get("GATE_FULL") == "1"


class SmokeCut(Exception):
    """Raised by `smoke_cut` to end a part's import: the rest of its walks belong to the full run."""


def smoke_cut() -> None:
    """End the calling part here in a smoke run. The entry reports the part as partly run, never as a pass."""
    if not FULL:
        raise SmokeCut


interp = None
for sibling in ("project-scaffolding", "app-launcher"):
    cand = capture.resolve_interpreter(plan.Target(name=sibling, root=FLEET / sibling, base_url="file:///"))
    if cand["status"] == "ok":
        interp = cand["python"]
        break
scaffold = FLEET / "project-scaffolding"

# Every part's walks read these resolved floors.
from design_review import measure  # noqa: E402

(STATE / "steps-params.json").write_text(json.dumps(measure.default_params()), encoding="utf-8")


