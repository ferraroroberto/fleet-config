"""The `padded-counter` contract: sections, cards, steps and lists are not numbered 01, 02, 03.

Two shapes are read: CSS `decimal-leading-zero`, and an element (or a text
assignment in JavaScript) whose whole text is `01` to `09`. Clock and date parts
are not counters: an `option`, `time`, `code`, `pre`, `kbd` or `samp` element and
an SVG chart label (`text`, `tspan`) are left out, and so is a number that touches
`:`, `/` or `-`. A number padded in
JavaScript (`padStart`) is not read, since clocks and dates are padded that way.

One row per file, naming every stray and stating no total, so a gate baseline
held to the row's words sees one stray swapped for another.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

from ..exemptions import blank_comments, exemptions
from ..files import is_third_party, read_text, rel
from ._ctx import _ContractsCtx, _file_row, _result
from ._decls import declarations

RULE = "padded-counter"
_HEADING = "zero-padded counters (design.md Do's and Don'ts)"

_ELEMENT_RE = re.compile(
    r"<([a-zA-Z][\w-]*)\b(?:=>|\$\{[^{}]*\}|[^<>])*(?<!/)>\s*(0[1-9])\s*</\1\s*>")
_ASSIGNED_RE = re.compile(r"(?:\.(?:textContent|innerText)\s*=|createTextNode\()\s*(['\"`])(0[1-9])\1")
_LEFT_OUT_TAGS = frozenset({"option", "time", "code", "pre", "kbd", "samp", "text", "tspan"})
_JOINERS = frozenset(":/-")


def _markup_sites(code: str) -> List[Tuple[int, str]]:
    """(offset, what was written) for each text that is only a zero-padded number."""
    found = [(m.start(2), m.group(0)) for m in _ELEMENT_RE.finditer(code)
             if m.group(1).lower() not in _LEFT_OUT_TAGS
             and not _JOINERS & {code[max(m.start() - 1, 0):m.start()], code[m.end():m.end() + 1]}]
    found += [(m.start(2), m.group(0)) for m in _ASSIGNED_RE.finditer(code)]
    return sorted(found)


def _css_sites(ctx: _ContractsCtx, path: Path) -> Optional[dict]:
    where = rel(ctx.root, path)
    text = read_text(path)
    marks = exemptions(text, "css", RULE)
    sites = [(d.line, f"{' '.join(d.selector.split())[:60]} {{ {d.prop}: {d.value[:60]} }} at {where}:{d.line}")
             for d in declarations(text)
             if "decimal-leading-zero" in d.value.lower() and d.line not in marks.reasons]
    return _file_row(RULE, _HEADING, where, sites, marks)


def _file_sites(ctx: _ContractsCtx, path: Path) -> Optional[dict]:
    where = rel(ctx.root, path)
    kind = "html" if path.suffix.lower() in (".html", ".htm") else "js"
    text = read_text(path)
    code = blank_comments(text, kind)
    marks = exemptions(text, kind, RULE)
    sites = []
    for offset, written in _markup_sites(code):
        line = code.count("\n", 0, offset) + 1
        if line not in marks.reasons:
            sites.append((line, f"{' '.join(written.split())[:60]} at {where}:{line}"))
    return _file_row(RULE, _HEADING, where, sites, marks)


def _check_padded_counter(ctx: _ContractsCtx) -> List[dict]:
    # `_vendored/` bytes belong to the `vendored` lens, third-party bytes to nobody here.
    def own(paths: List[Path]) -> List[Path]:
        return [p for p in paths if not is_third_party(p) and "_vendored" not in p.parts]

    rows = [row for p in own(ctx.css_files) if (row := _css_sites(ctx, p))]
    rows += [row for p in own(ctx.html_files + ctx.js_files) if (row := _file_sites(ctx, p))]
    return rows or [_result(RULE, "PASS", "no zero-padded counter, or each is a declared exception")]
