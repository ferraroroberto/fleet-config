"""Conventions ratchet stage.

Runs `fleet_ratchets.conventions_ratchet` against this repo and fails when
a file's hit count for an enabled rule rises above the committed
`.ratchets/conventions.json`. The output names each file, the line and the
rule.

The script's `main` runs in the gate's own interpreter (`run_here`), so the
stage's only process spawns are the ratchet's git calls, each bounded by the
script itself. Nothing bounds the run as a whole.

Deliberately its own check, not a row in `standalone_dispatch`, for the reason
`static_ratchet_gate` gives: `shared._subprocess_unit_check` reads exit
`shared.SKIP_EXIT` (3) as SKIP, and 3 is what the ratchet exits when it could
not scan the tree (git unusable, a tracked source file that cannot be read or
parsed). Here 3 fails as NOT CONFIRMED, as does every other non-zero exit.

Never path-routed: it is cheap, and a rule added to `rules` must see the whole tree.
"""
from __future__ import annotations

import contextlib
import importlib
import io
import subprocess
import traceback
from typing import Sequence, Tuple

from acceptance.shared import run_ratchet_module

MODULE = "fleet_ratchets.conventions_ratchet"

_NOT_CONFIRMED = "NOT CONFIRMED -- the tree could not be scanned, so nothing was checked"


def classify_exit(code: int) -> Tuple[bool, str]:
    """`(ok, label)` for one script exit code. Only 0 passes; 3 is its own
    failing state and never reads as a pass or a skip."""
    labels = {
        0: "no convention rule has a file count above its baseline",
        1: "a convention rule count rose above its baseline (or the baseline is missing)",
        2: "bad [conventions_ratchet] table, baseline or arguments",
        3: _NOT_CONFIRMED,
    }
    return code == 0, labels.get(code, f"unexpected exit {code}")


def run_here(argv: Sequence[str], **_run_options: object) -> subprocess.CompletedProcess:
    """`argv` (interpreter, `-m`, module, args) run as the module's `main` in this process,
    shaped like `subprocess.run`. A run that raises is exit 3, NOT CONFIRMED."""
    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        try:
            code = importlib.import_module(argv[2]).main(list(argv[3:]))
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 3
        except Exception:
            traceback.print_exc()
            code = 3
    return subprocess.CompletedProcess(list(argv), code, output.getvalue(), "")


def _conventions_ratchet_check() -> Tuple[int, int]:
    # No whole-run timeout: `run_here` takes none.
    return run_ratchet_module(MODULE, 0, classify_exit, run=run_here)
