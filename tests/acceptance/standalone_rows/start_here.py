"""Standalone test-file row for the start-here ratchet stage.

Split out of `acceptance.standalone_dispatch` so that table stays clear of the structure
ratchet's near-limit band; same row shape (label, test_file, why-standalone),
appended to `_STANDALONE_UNIT_CHECKS` there.
"""
from __future__ import annotations

from typing import Tuple

_START_HERE_UNIT_CHECKS: Tuple[Tuple[str, str, str], ...] = (
    # test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold
    ("start_here_ratchet_gate", "acceptance/start_here/test_start_here_ratchet_gate.py",
     "the start-here ratchet stage's exit-code mapping -- 3 (a page could not be read) fails "
     "as NOT CONFIRMED instead of landing in SKIP -- and the acceptance criteria on "
     "a throwaway git tree: a missing page fails by name, adding it passes, "
     "an unreadable page is exit 3"),
)
