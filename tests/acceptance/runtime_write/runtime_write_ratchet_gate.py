"""Runtime write ratchet stage.

Runs `fleet_ratchets.runtime_write_ratchet` against this repo in its two
halves:

- the static check (`_runtime_write_ratchet_check`) fails when a tracked Python
  file gains a write target whose path resolves under a code folder (`hooks`,
  `skills`, `scripts`, `.claude`), or a new one it cannot resolve, beyond the
  committed `.ratchets/runtime-write.json`;
- the runtime bracket: `_runtime_write_snapshot_check` records the untracked and
  ignored files under the code folders before the first acceptance check, and
  `_runtime_write_probe_check`, after the last, fails on any file the run added
  there.

Deliberately its own checks, not rows in `standalone_dispatch`, for the reason
`static_ratchet_gate` gives: `shared._subprocess_unit_check` reads exit
`shared.SKIP_EXIT` (3) as SKIP, and 3 is what the ratchet exits when it could not
establish a target or list the tree. Here 3 fails as NOT CONFIRMED, as does every
other non-zero exit. A probe without its snapshot is exit 3 too, so a snapshot
that failed can never let the probe pass.

Live hook state (`hooks/state/`, which `~/.claude/hooks` resolves to) is excluded
from the probe in `.fleet.toml`: running agent sessions write it during a primary-checkout
run. The exclusion alone would hide a test that leaks into the state dir, so
`state_dir_redirected` points the run's own `CLAUDE_HOOKS_STATE_DIR` at
`hooks/state/gate-run/`, a folder no live session writes, and `_runtime_write_probe_check`
fails on any file left there. A leak through an in-process `state_dir()` is caught by name.

Never path-routed: the bracket has to span the whole run to see what it wrote.
"""
from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Tuple

from acceptance.shared import REPO, remove_dir, run_ratchet_module

MODULE = "fleet_ratchets.runtime_write_ratchet"

# The snapshot sits outside the tree so it is never itself a runtime file in a
# code folder; the pid keeps two concurrent runs from sharing one.
SNAPSHOT = Path(tempfile.gettempdir()) / f"fleet-config-runtime-write-snapshot-{os.getpid()}.json"

# Under the live state dir, where the guarded writers allow a write, but a folder only this run writes.
GATE_STATE_DIR = REPO / "hooks" / "state" / "gate-run"
_STATE_ENV = "CLAUDE_HOOKS_STATE_DIR"

# A few seconds over this tree. The bound only turns a hung child into NOT CONFIRMED.
RUN_TIMEOUT_S = 120

_NOT_CONFIRMED = "NOT CONFIRMED -- the facts could not be established, so nothing was checked"


@contextmanager
def state_dir_redirected(worker: str = "") -> Iterator[Path]:
    """Point this process's hooks-state dir at `GATE_STATE_DIR` for the run's checks, then
    restore it: the box-load lock around the run releases through the live dir it was taken in.
    `worker` names a gate worker's own folder inside it, which the run that started the worker cleared."""
    before = os.environ.get(_STATE_ENV)
    target = GATE_STATE_DIR / worker if worker else GATE_STATE_DIR
    if not worker:
        remove_dir(GATE_STATE_DIR)  # a leak is reported by the run that made it
    os.environ[_STATE_ENV] = str(target)
    try:
        yield target
    finally:
        if before is None:
            os.environ.pop(_STATE_ENV, None)
        else:
            os.environ[_STATE_ENV] = before


def classify_exit(code: int) -> Tuple[bool, str]:
    """`(ok, label)` for one static-check exit code. Only 0 passes; 3 is its own
    failing state and never reads as a pass or a skip."""
    labels = {
        0: "no write target in a code folder above its baseline",
        1: "a write target in a code folder rose above its baseline (or the baseline is missing)",
        2: "bad [runtime_write_ratchet] table, baseline or arguments",
        3: _NOT_CONFIRMED,
    }
    return code == 0, labels.get(code, f"unexpected exit {code}")


def classify_snapshot_exit(code: int) -> Tuple[bool, str]:
    """`(ok, label)` for the pre-run `--snapshot`."""
    labels = {
        0: "runtime files under the code folders recorded before the run",
        2: "bad [runtime_write_ratchet] table or arguments",
        3: _NOT_CONFIRMED,
    }
    return code == 0, labels.get(code, f"unexpected exit {code}")


def classify_probe_exit(code: int) -> Tuple[bool, str]:
    """`(ok, label)` for the post-run `--probe`."""
    labels = {
        0: "the run left no runtime file under a code folder",
        1: "the run left a runtime file under a code folder",
        2: "bad [runtime_write_ratchet] table or arguments",
        3: _NOT_CONFIRMED,
    }
    return code == 0, labels.get(code, f"unexpected exit {code}")


def _runtime_write_ratchet_check() -> Tuple[int, int]:
    return run_ratchet_module(MODULE, RUN_TIMEOUT_S, classify_exit)


def _runtime_write_snapshot_check() -> Tuple[int, int]:
    return run_ratchet_module(MODULE, RUN_TIMEOUT_S, classify_snapshot_exit, ("--snapshot", str(SNAPSHOT)))


def gate_state_leaks() -> list[str]:
    """Files the run's own checks left in `GATE_STATE_DIR`, relative to it."""
    if not GATE_STATE_DIR.is_dir():
        return []
    return sorted(p.relative_to(GATE_STATE_DIR).as_posix() for p in GATE_STATE_DIR.rglob("*") if p.is_file())


def _runtime_write_probe_check() -> Tuple[int, int]:
    failures, total = run_ratchet_module(MODULE, RUN_TIMEOUT_S, classify_probe_exit, ("--probe", str(SNAPSHOT)))
    leaks = gate_state_leaks()
    if leaks:
        # Part of the same unit, so the probe stays one check: a leak fails it whatever the script said.
        print("FAIL  runtime_write_ratchet: the run left a file in its own hooks-state dir")
        print("\n".join(f"        | hooks/state/gate-run/{leak}" for leak in leaks))
        failures = max(failures, 1)
    return failures, total
