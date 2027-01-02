"""The `spacing-step` contract: a px or rem typed into a padding, margin or gap is a spacing step of the spec.

Allowed are the spec's `spacing.*` values, `0`, a 1px hairline, and the component
values design.md's spacing paragraph names, each on that component only. A
negative value is read by its size, a `calc()` by its literals.

One row per file naming each stray value with its count, as `10pxx3`: the form
the design lint ratchet holds by value, so a baseline can only shrink. The
ratchet reads whole px, so a fraction (a rem) is rounded to one.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import List, Optional, Set, Tuple

from ..exemptions import exemptions
from ..files import read_text, rel
from ._ctx import _ContractsCtx, _result
from ._decls import Declaration, declarations, split

RULE = "spacing-step"

_PROP_RE = re.compile(r"(?:padding|margin)(?:-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?)?"
                      r"|(?:grid-)?(?:row-|column-)?gap")
_NAME_RE = re.compile(r"--[\w-]+")
_LITERAL_RE = re.compile(r"(?<![\w.])(\d*\.?\d+)(px|rem)(?![\w%])", re.I)
_NOT_RE = re.compile(r":not\((?:[^()]|\([^()]*\))*\)")
_HAIRLINE = 1.0

# The component values design.md's spacing paragraph names: (what its selector reads like, the values).
# A class matches whole; a `*` in the pattern takes the component's own parts (`.segmented-item`).
_COMPONENTS: Tuple[Tuple[str, Tuple[float, ...]], ...] = (
    (r"\.(?:(?!file-)[\w-]+-)?chip|\.reference-pill", (2,)),
    (r"\.code-inline|(?<![\w.#-])code(?![\w-])", (6,)),
    (r"\.file-chip", (5,)),
    (r"\.(?:home-head|page-header|disclosure|collapse)[\w-]*|(?<![\w.#-])(?:summary|details)(?![\w-])", (14,)),
    (r"\.(?:[\w-]+-)?toast[\w-]*", (18,)),
    (r"\.segmented[\w-]*", (3,)),
    (r"\.row-menu[\w-]*|(?<![\w.#-])QMenu(?![\w-])", (2, 10)),
    (r"\.tabs?(?![\w-])|(?<![\w.#-])nav(?![\w-])", (21,)),
    # The bottom reserve for the nav bar: its height, its margin, and the sum the spec states.
    (r"\.app(?![\w-])|(?<![\w.#-])body(?![\w-])", (21, 61, 115)),
    (r"\.settings-(?:group|page)[\w-]*", (20,)),
)
_COMPONENT_RES = tuple((re.compile(rf"(?:{pattern})(?![\w-])"), values) for pattern, values in _COMPONENTS)


def _component_values(selector: str) -> Set[float]:
    """The values every selector of the list is allowed as a component, beyond the steps."""
    allowed: Optional[Set[float]] = None
    for part in split(selector, ","):
        bare = _NOT_RE.sub("", part)
        mine = {float(v) for pattern, values in _COMPONENT_RES if pattern.search(bare) for v in values}
        allowed = mine if allowed is None else allowed & mine
    return allowed or set()


def _strays(d: Declaration, steps: Set[float]) -> List[float]:
    """The sizes in px one spacing declaration types by hand that are no step and no named value."""
    allowed = steps | _component_values(d.selector)
    sizes = (float(number) * (16 if unit.lower() == "rem" else 1)
             for number, unit in _LITERAL_RE.findall(_NAME_RE.sub("", d.value)))
    return [px for px in sizes if px > _HAIRLINE and px not in allowed]


def _sheet_row(ctx: _ContractsCtx, path: Path, found: List[Declaration], steps: Set[float]) -> Optional[dict]:
    """One WARN row for a stylesheet: each stray value with its count, and each marker with no reason."""
    where = rel(ctx.root, path)
    marks = exemptions(read_text(path), "css", RULE)
    counts: Counter = Counter()
    lines = set(marks.bare)
    for d in found:
        if d.line in marks.reasons:
            continue
        for px in _strays(d, steps):
            counts[int(px + 0.5)] += 1
            lines.add(d.line)
    notes = [f"{RULE}-exempt marker without a reason at {where}:{line}" for line in sorted(marks.bare)]
    if counts:
        values = ", ".join(f"{px}pxx{n}" for px, n in sorted(counts.items()))
        notes.insert(0, f"padding, margin or gap off the spacing steps (design.md Layout) in {where}: {values}")
    return _result(RULE, "WARN", "; ".join(notes), f"{where}:{min(lines)}") if notes else None


def _check_spacing_step(ctx: _ContractsCtx) -> List[dict]:
    steps = {float(v[:-2]) for k, v in ctx.spec_light.items() if k.startswith("spacing.") and v.endswith("px")}
    if not steps:
        return [_result(RULE, "NA", "the spec names no spacing steps")]
    # `_vendored/` bytes belong to the `vendored` lens: their values are not judged here.
    by_file = [(p, [d for d in declarations(read_text(p)) if _PROP_RE.fullmatch(d.prop)])
               for p in ctx.own(ctx.css_files)]
    if not any(found for _path, found in by_file):
        return [_result(RULE, "NA", "no padding, margin or gap found")]
    rows = [row for p, found in by_file if (row := _sheet_row(ctx, p, found, steps))]
    return rows or [_result(RULE, "PASS", "every typed padding, margin and gap is a spacing step, a named "
                                          "component value, or a declared exception")]
