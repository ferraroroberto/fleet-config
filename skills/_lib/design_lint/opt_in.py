"""Contracts that count only in a repo that switched them on.

The contracts are read live, so one that counted the day it landed would turn
every adopter's next gate red. A contract listed here reports `OPT-IN` in place
of WARN or FAIL, with the real one in `raised_status`: a gate stage or a filing
step that knows only WARN and FAIL leaves it alone, and project-scaffolding's
design lint ratchet counts it where `[design_lint_ratchet] switch_on` names it.
"""
from __future__ import annotations

from typing import List

STATUS = "OPT-IN"
OPT_IN_CONTRACTS = frozenset({"palette-role", "shadow-layer", "decorative-gradient", "tint-mix",
                              "radius-role", "accent-stripe",
                              "padded-counter", "vendored-class-override", "overline-caps",
                              "js-color-literal", "type-style", "hit-target-axis",
                              "color-role", "spacing-step"})


def mark_opt_in(checks: List[dict]) -> List[dict]:
    """`checks` with each opt-in WARN/FAIL row's status moved to `raised_status`.

    Runs after the accepted exceptions, which match on the raised status.
    """
    return [{**row, "status": STATUS, "raised_status": row["status"]}
            if row["id"] in OPT_IN_CONTRACTS and row["status"] in ("WARN", "FAIL") else row
            for row in checks]
