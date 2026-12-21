"""Personal-data ratchet stage.

Runs `fleet_ratchets.personal_data_ratchet` against this repo and fails when a
tracked file gains personal data (a local user path, an email address, the owner's
handle or a word from the machine-local term list) beyond the committed
`.ratchets/personal-data.json`. The output names each file, the line and the rule,
never the matched text.

Its own check, not a row in `standalone_dispatch`: exit 3 (no term list, git unusable,
an unreadable file) must fail as NOT CONFIRMED, never read as a skip.
"""
from __future__ import annotations

from typing import Tuple

from acceptance.shared import run_ratchet_module

MODULE = "fleet_ratchets.personal_data_ratchet"

# A few seconds over this tree. The bound only turns a hung child into NOT CONFIRMED.
RUN_TIMEOUT_S = 180

_NOT_CONFIRMED = "NOT CONFIRMED -- a rule had no term list or the tree could not be read, so this is not a pass"


def classify_exit(code: int) -> Tuple[bool, str]:
    """`(ok, label)` for one script exit code. Only 0 passes; 3 is its own
    failing state and never reads as a pass or a skip."""
    labels = {
        0: "no personal data beyond its baseline",
        1: "new personal data (or the baseline is missing)",
        2: "bad [personal_data_ratchet] table, term list, baseline or arguments",
        3: _NOT_CONFIRMED,
    }
    return code == 0, labels.get(code, f"unexpected exit {code}")


# test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold
def _personal_data_ratchet_check() -> Tuple[int, int]:
    return run_ratchet_module(MODULE, RUN_TIMEOUT_S, classify_exit)
