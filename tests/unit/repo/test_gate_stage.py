"""The gate's stage marker (skills/_lib/fleet_core/gate_stage.py), its wrapper and the acceptance run's block names.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/repo/test_gate_stage.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
import gate_evidence as ge  # noqa: E402
from acceptance.run_history.fast_tier import Plan  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from fleet_core import gate_stage  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

root = throwaway_dir("gate-stage-")
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(root / "state")
os.environ.pop(gate_stage.STAGE_ENV, None)


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def quiet(*args, **kwargs) -> str:
    """Run `stage`; what it warned."""
    with mock.patch.object(gate_stage.log, "warning") as warned:
        gate_stage.stage(*args, **kwargs)
    return " ".join(str(call.args[0]) for call in warned.call_args_list)


# ---- the helper ----
marker = root / "123.json"
base = {"pid": 123, "repo": "r", "label": "gate", "started": "s"}
marker.write_text(json.dumps(base), encoding="utf-8")

quiet("fast units", 1, 3)
check(read(marker) == base, "no marker named: nothing is written")

os.environ[gate_stage.STAGE_ENV] = str(marker)
quiet("fast units", 1, 3)
row = read(marker)
check({k: row[k] for k in base} == base and (row["stage"], row["stage_index"], row["stage_total"]) == ("fast units", 1, 3)
      and row["stage_started"].endswith("Z"), f"the stage joins the marker's own keys ({row})")

taken = gate_stage.take()
check(taken == marker and gate_stage.STAGE_ENV not in os.environ, "take: the name leaves the environment")
quiet("slower units", 2, 3, taken)
check(read(marker)["stage"] == "slower units", "a taken path is still written")

with mock.patch.object(gate_stage.hooks_state, "atomic_write_text", side_effect=PermissionError("held")):
    said = quiet("closing checks", 3, 3, marker)
check("not published" in said, f"an unwritable marker is said, not raised ({said!r})")

real_write = gate_stage.hooks_state.atomic_write_text
calls: list = []


def fail_once(*args, **kwargs):
    calls.append(1)
    if len(calls) == 1:
        raise PermissionError("held")
    return real_write(*args, **kwargs)


with mock.patch.object(gate_stage.hooks_state, "atomic_write_text", fail_once):
    quiet("closing checks", 3, 3, marker)
check(read(marker) == base, f"a failed stage write leaves no stage rather than the one before ({read(marker)})")

gone = root / "gone.json"
quiet("fast units", 1, 3, gone)
check(not gone.exists(), "a missing marker is never created")
marker.write_text("not json", encoding="utf-8")
said = quiet("fast units", 1, 3, marker)
check(marker.read_text(encoding="utf-8") == "not json" and "not published" in said, "an unreadable marker is left alone")

# ---- the wrapper names its own marker to the command it runs ----
seen: dict = {}


def fake_gate(argv, repo, env, timeout_s=None):
    named = env.get(gate_stage.STAGE_ENV)
    seen["named"] = named
    if named:
        with mock.patch.dict(os.environ, {gate_stage.STAGE_ENV: named}):
            quiet("units", 1, 2)
        seen["row"] = read(Path(named))
    return 3, [], True


def run_wrapped(label: str = "stage-test", nested: bool = True) -> int:
    with mock.patch.object(ge, "_run_gate", fake_gate), \
         mock.patch.object(ge, "tree_hash", lambda _repo: ("t", "")), \
         mock.patch.object(ge, "git_path", lambda _repo, name: root / name), \
         mock.patch.object(ge, "_log_gate_run", lambda *_a, **_k: None), \
         mock.patch.object(ge.port_guard, "nested", lambda: nested), \
         mock.patch.object(ge.port_guard, "slot", lambda *_a, **_k: contextlib.nullcontext({})), \
         mock.patch.dict(os.environ, {gate_stage.STAGE_ENV: str(root / "parent.json")}):
        return ge.run(root, label, ["runner"])[0]


code = run_wrapped()
row = seen.get("row", {})
check(seen["named"] == str(ge._marker_path()) and row.get("stage") == "units" and row.get("pid") == os.getpid(),
      f"run: the command is named this run's marker and can add a stage ({seen})")
check(code == 3 and not ge._marker_path().exists(), "run: the gate's exit stands and the marker is removed")

with mock.patch.object(ge.hooks_state, "atomic_write_text", side_effect=OSError("full")):
    seen.clear()
    with contextlib.suppress(OSError):
        run_wrapped()
check(seen.get("named") is None, f"run: with no marker, a parent gate's is not passed on ({seen})")

# ---- the marker's phase: cheap checks, then the queue ----
def phase_now() -> object:
    return read(ge._marker_path()).get("phase")


phases: list = []


def fake_cheap(_repo, _say):
    phases.append(("cheap checks", phase_now()))
    return []


def fake_routed(*_args, **_kwargs):
    phases.append(("queue", phase_now()))
    return 0, "line"


with mock.patch.object(ge.cheap_checks, "run", fake_cheap), \
     mock.patch.object(ge, "_run_routed", fake_routed), \
     mock.patch.object(ge.gate_settings, "read", lambda: mock.Mock(notes=())):
    run_wrapped("gate", nested=False)
check(phases == [("cheap checks", "cheap"), ("queue", "queued")], f"run: phase is cheap, then queued ({phases})")

run_wrapped()
check(seen.get("row", {}).get("phase") == "queued", f"run: a run with no cheap checks is queued ({seen})")

marker.write_text(json.dumps({**base, "phase": "cheap"}), encoding="utf-8")
calls.clear()
with mock.patch.object(gate_stage.hooks_state, "atomic_write_text", fail_once), \
     mock.patch.object(gate_stage.log, "warning"):
    gate_stage.phase("queued", marker)
check(read(marker) == base, f"a failed phase write leaves no phase rather than the one before ({read(marker)})")

def marker_full(path, *args, **kwargs):
    """Every write of the run's own marker fails; its evidence record still lands."""
    if Path(path) == ge._marker_path() and '"phase"' in args[0]:
        raise OSError("full")
    return real_write(path, *args, **kwargs)


with mock.patch.object(gate_stage.hooks_state, "atomic_write_text", marker_full), \
     mock.patch.object(gate_stage.log, "warning"):
    seen.clear()
    code = run_wrapped()
check(code == 3, f"run: a marker that cannot be written leaves the gate's exit alone ({code})")

# ---- a runner that stops at the fast tier enters only that block ----
class Seen:
    """Stands in for the gate's tally, which would file these two stand-ins as units of the gate running this suite."""

    def __init__(self) -> None:
        self.failed_units: list = []

    def run_unit(self, check_fn) -> None:
        if check_fn()[0]:
            self.failed_units.append(check_fn.__name__)


plan = Plan()


def red():
    return 1, 1


def later():
    return 1, 0


plan.run_unit(later)
plan.run_unit(red)
check(plan.block_names({"red"}) == ["fast units", "slower units"] and plan.block_names(set()) == ["units"],
      "block names: only blocks that have units")
entered: list = []
with contextlib.redirect_stdout(io.StringIO()):
    plan.run(Seen(), {"red"}, enter=entered.append)
check(entered == ["fast units"], f"an early stop never enters the block it skips ({entered})")
entered.clear()
with contextlib.redirect_stdout(io.StringIO()):
    plan.run(Seen(), {"red"}, fail_fast=False, enter=entered.append)
check(entered == ["fast units", "slower units"], f"each block is entered as it starts ({entered})")

_h.report_and_exit("test_gate_stage")
