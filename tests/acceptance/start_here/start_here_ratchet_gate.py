"""Start-here ratchet stage.

Runs the vendored `scripts/start_here_ratchet.py` against this repo and fails when
`docs/start-here.md` or `docs/quick-reference.md` is missing or still holds template text,
when the README does not link the start page, or when a step lacks its `Check:` or
`If it fails:` line, beyond the committed `.ratchets/start-here.json`. The output names
each hit.

Its own check, not a row in `standalone_dispatch`: exit 3 (a page or the README that
cannot be read) must fail as NOT CONFIRMED, never read as a skip.
"""
from __future__ import annotations

from typing import Tuple

from acceptance.shared import REPO, run_ratchet_script

SCRIPT = REPO / "scripts" / "start_here_ratchet.py"

# Reads three small files. The bound only turns a hung child into NOT CONFIRMED.
RUN_TIMEOUT_S = 60

_NOT_CONFIRMED = "NOT CONFIRMED -- a start page or the README could not be read, so nothing was checked"


def classify_exit(code: int) -> Tuple[bool, str]:
    """`(ok, label)` for one script exit code. Only 0 passes; 3 is its own
    failing state and never reads as a pass or a skip."""
    labels = {
        0: "both guide pages present, linked and filled in, or the repo is exempt",
        1: "a guide page problem beyond its baseline (or the baseline is missing)",
        2: "bad [start_here_ratchet] table, baseline or arguments",
        3: _NOT_CONFIRMED,
    }
    return code == 0, labels.get(code, f"unexpected exit {code}")


# test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold
def _start_here_ratchet_check() -> Tuple[int, int]:
    return run_ratchet_script(SCRIPT, RUN_TIMEOUT_S, classify_exit)
