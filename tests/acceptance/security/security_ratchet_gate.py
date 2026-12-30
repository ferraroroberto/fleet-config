"""Security ratchet stage.

Runs `fleet_ratchets.security_ratchet` against this repo: ruff's bandit codes, Semgrep
(the registry packs plus the package's `security_rules/`), pip-audit and gitleaks, keyed into one finding
list. It fails on a new High finding anywhere, or a new finding in a file the change touches,
beyond the committed `.ratchets/security.json`. The output names the tool, rule, file and line,
never the matched text.

Its own check, not a row in `standalone_dispatch`: exit 3 (a listed tool that did not run, or a
new finding that could not be judged) must fail as NOT CONFIRMED, never read as a skip.
"""
from __future__ import annotations

from typing import Tuple

from acceptance.shared import run_ratchet_module

MODULE = "fleet_ratchets.security_ratchet"

# Most of a run is Semgrep, registry packs included, and it takes several times longer on a box
# running other gates (over 9 minutes seen). The bound only turns a hung scanner into NOT CONFIRMED.
RUN_TIMEOUT_S = 1500

_NOT_CONFIRMED = "NOT CONFIRMED -- a listed scanner did not run, or a new finding could not be judged"


def classify_exit(code: int) -> Tuple[bool, str]:
    """`(ok, label)` for one script exit code. Only 0 passes; 3 is its own
    failing state and never reads as a pass or a skip."""
    labels = {
        0: "no blocking finding beyond the baseline",
        1: "a blocking security finding beyond the baseline (or the baseline is missing)",
        2: "bad [security_ratchet] table, baseline or arguments",
        3: _NOT_CONFIRMED,
    }
    return code == 0, labels.get(code, f"unexpected exit {code}")


# test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold
def _security_ratchet_check() -> Tuple[int, int]:
    return run_ratchet_module(MODULE, RUN_TIMEOUT_S, classify_exit)
