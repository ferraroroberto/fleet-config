"""Shared state and result helpers for the individual contract checks.

`_ContractsCtx` is built once per run by `contracts()`; `_result` is the single
shape every check returns; `_evidence`/`_loc_at` turn a position in one of the
concatenated `/*FILE ...*/`-delimited blobs back into a `file:line`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from ..exemptions import Exemptions
from ..files import is_third_party


@dataclass
class _ContractsCtx:
    """Shared, precomputed state read by every individual contract check —
    built once in `contracts()` so each `_check_*` function stays a thin,
    independently readable unit instead of a 600-line inline body."""
    root: Path
    css_all: str
    markup_all: str
    # Each `*_own` blob is its `*_all` counterpart minus third-party `vendor/`
    # bundles — what the *app* authored, for checks that judge the app's own
    # design choices. `files.is_third_party` states which blob a new contract
    # should read and why; the choice is deliberate, never incidental.
    css_own: str
    markup_own: str
    spec_light: Dict[str, str]
    spec_dark: Optional[Dict[str, str]]
    html_files: List[Path]
    js_files: List[Path]
    index_files: List[Path]
    vendored_root: Optional[Path]
    modals: List[dict]
    css_files: List[Path]
    # True in the repo the components are authored in: there `_vendored/` is its own source, not a copy.
    publisher: bool = False

    def is_copy(self, parts: Sequence[str]) -> bool:
        """True for a file that is an app's copy of a scaffold component: the `vendored` lens owns its bytes."""
        return not self.publisher and "_vendored" in parts

    def own(self, paths: List[Path]) -> List[Path]:
        """`paths` whose values this repo is held to: no third-party bundle and no component copy."""
        return [p for p in paths if not is_third_party(p) and not self.is_copy(p.parts)]


def _evidence(blob: str, pattern: str, flags: int = 0) -> Optional[str]:
    m = re.search(pattern, blob, flags)
    if not m:
        return None
    return _loc_at(blob, m.start())


def _loc_at(blob: str, pos: int) -> str:
    fh = blob.rfind("/*FILE ", 0, pos)
    if fh < 0:
        fname, start = "?", 0
    else:
        end = blob.find("*/", fh)
        fname = blob[fh + 7:end]
        # Content starts after the newline that ends the marker line — that
        # newline belongs to the marker, not the file.
        start = blob.find("\n", end) + 1
    line = blob.count("\n", start, pos) + 1
    return f"{fname}:{line}"


def _result(check_id: str, status: str, detail: str, ev: Optional[str] = None) -> dict:
    return {"id": check_id, "status": status, "detail": detail, "evidence": ev}


def _file_row(rule: str, heading: str, where: str, sites: List[Tuple[int, str]],
              marks: Exemptions) -> Optional[dict]:
    """One WARN row for a stylesheet, naming every stray and each marker with no reason; None when clean."""
    sites = sites + [(line, f"{rule}-exempt marker without a reason at {where}:{line}") for line in marks.bare]
    if not sites:
        return None
    sites.sort()
    return _result(rule, "WARN", f"{heading}: " + "; ".join(text for _line, text in sites),
                   f"{where}:{sites[0][0]}")
