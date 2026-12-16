"""Standalone test-file row for the security ratchet stage.

Split out of `acceptance.standalone_dispatch` so that table stays clear of the structure
ratchet's near-limit band; same row shape (label, test_file, why-standalone),
appended to `_STANDALONE_UNIT_CHECKS` there.
"""
from __future__ import annotations

from typing import Tuple

_SECURITY_UNIT_CHECKS: Tuple[Tuple[str, str, str], ...] = (
    # test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold
    ("security_ratchet_gate", "acceptance/security/test_security_ratchet_gate.py",
     "the security ratchet stage's exit-code mapping -- 3 (a scanner did not run) fails "
     "as NOT CONFIRMED instead of landing in SKIP -- and the acceptance criteria on "
     "a throwaway git tree: a new High finding fails by rule and file, removing it passes"),
)
