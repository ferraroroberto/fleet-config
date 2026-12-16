"""Standalone test-file rows split out of `standalone_dispatch`, one module per suite family."""
from __future__ import annotations

from typing import Tuple

from acceptance.standalone_rows.chief import _CHIEF_UNIT_CHECKS
from acceptance.standalone_rows.glossary import _GLOSSARY_UNIT_CHECKS
from acceptance.standalone_rows.perf import _PERF_UNIT_CHECKS
from acceptance.standalone_rows.personal_data import _PERSONAL_DATA_UNIT_CHECKS
from acceptance.standalone_rows.security import _SECURITY_UNIT_CHECKS
from acceptance.standalone_rows.start_here import _START_HERE_UNIT_CHECKS

# Every split-out row, in the order `standalone_dispatch` appends them to its table.
SPLIT_UNIT_CHECKS: Tuple[Tuple[str, str, str], ...] = (
    _CHIEF_UNIT_CHECKS + _GLOSSARY_UNIT_CHECKS + _PERF_UNIT_CHECKS + _PERSONAL_DATA_UNIT_CHECKS
    + _START_HERE_UNIT_CHECKS + _SECURITY_UNIT_CHECKS
)
