"""Glossary ratchet stage.

Runs `fleet_ratchets.glossary_ratchet` against this repo and fails when a
tracked file gains a word that `docs/fleet-glossary.md` or `GLOSSARY.md` lists under
_Avoid_, beyond the committed `.ratchets/glossary.json`, or when a glossary entry is
malformed or contradicts another. The output names each file, the line and the word.

Its own check, not a row in `standalone_dispatch`: exit 3 (git unusable, an unreadable
file, the fleet glossary missing) must fail as NOT CONFIRMED, never read as a skip.
"""
from __future__ import annotations

from typing import Tuple

from acceptance.shared import run_ratchet_module

MODULE = "fleet_ratchets.glossary_ratchet"

# A few seconds over this tree. The bound only turns a hung child into NOT CONFIRMED.
RUN_TIMEOUT_S = 120

_NOT_CONFIRMED = "NOT CONFIRMED -- the tree or a glossary could not be read, so nothing was checked"


def classify_exit(code: int) -> Tuple[bool, str]:
    """`(ok, label)` for one script exit code. Only 0 passes; 3 is its own
    failing state and never reads as a pass or a skip."""
    labels = {
        0: "no avoided word beyond its baseline",
        1: "a new avoided word or a glossary problem (or the baseline is missing)",
        2: "bad [glossary_ratchet] table, baseline or arguments",
        3: _NOT_CONFIRMED,
    }
    return code == 0, labels.get(code, f"unexpected exit {code}")


# test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold
def _glossary_ratchet_check() -> Tuple[int, int]:
    return run_ratchet_module(MODULE, RUN_TIMEOUT_S, classify_exit)
