"""The `decorative-gradient` contract: a gradient does a job, it never decorates.

A gradient that blends two visible colours is a finding. It passes inside a mask,
when only one colour is visible (the others are `transparent`, the page ground or
the same colour at another alpha) and when every change of colour is a hard stop,
which draws a pattern. Anything else declares its job with a
`decorative-gradient-exempt: <reason>` comment.

One row per file, naming every stray and stating no total, so a gate baseline
held to the row's words sees one stray swapped for another.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from ..exemptions import exemptions
from ..files import is_third_party, read_text, rel
from ..tokens import ALIASES
from ._ctx import _ContractsCtx, _result
from ._decls import Declaration, call_end, declarations, split, words
from .palette import _NAMED

RULE = "decorative-gradient"
_GRADIENT_RE = re.compile(r"(?<![\w-])(?:-(?:webkit|moz)-)?(?:repeating-)?(?:linear|radial|conic)-gradient\(", re.I)
_GROUND = frozenset(f"--{name}" for name in ALIASES["colors.canvas"])
_ROLE_OF = {f"--{name}": role for role, names in ALIASES.items() if role.startswith("colors.") for name in names}
_CONFIG_RE = re.compile(r"(?:to|at|from|in|circle|ellipse|closest-\w+|farthest-\w+)(?![\w-])|-?[\d.]|calc\(", re.I)
_COLOR_RE = re.compile(r"(?:#|(?:var|rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix|light-dark)\(|"
                       rf"(?:transparent|currentcolor|{'|'.join(_NAMED)})(?![\w-]))", re.I)
_RELATIVE_RE = re.compile(r"(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\(\s*from\s+(.*)\)$", re.I | re.S)
_ZERO_ALPHA_RE = re.compile(r"#(?:[0-9a-f]{3}0|[0-9a-f]{6}00)$|(?:rgba|hsla)\((?:[^,]+,){3}\s*0(?:\.0+)?%?\s*\)$|"
                            r"[a-z]+\([^)]*/\s*0(?:\.0+)?%?\s*\)$", re.I)
_ZERO_RE = re.compile(r"-?0(?:\.0+)?(?:px|rem|em|%|deg|turn|rad)?$")


def gradient_spans(value: str) -> List[Tuple[int, int]]:
    """(start, end) of the arguments of every gradient call in a value."""
    return [(m.end(), call_end(value, m.end())) for m in _GRADIENT_RE.finditer(value)]


def _identity(color: str, ground_vars: Set[str]) -> Optional[str]:
    """Which colour a stop shows, whatever its alpha; None when it shows nothing over the page."""
    text = " ".join(color.lower().split())
    if text == "transparent" or _ZERO_ALPHA_RE.match(text):
        return None
    if text.startswith("var("):
        name = color[4:-1].partition(",")[0].strip()
        return None if name in ground_vars else _ROLE_OF.get(name, name)
    relative = _RELATIVE_RE.match(color.strip())
    if relative:
        return _identity(words(relative.group(1))[0], ground_vars)
    if text.startswith("color-mix("):
        arguments = split(color[color.index("(") + 1:-1], ",")[1:]
        shown = {_identity(w, ground_vars) for a in arguments for w in words(a) if _COLOR_RE.match(w)} - {None}
        return shown.pop() if len(shown) == 1 else (text if shown else None)
    return text


def _stops(arguments: str, ground_vars: Set[str]) -> List[Tuple[Optional[str], List[str]]]:
    """(colour, positions) of each colour stop; the direction and colour hints are left out."""
    found = []
    for i, part in enumerate(split(arguments, ",")):
        if i == 0 and _CONFIG_RE.match(part):
            continue
        tokens = words(part)
        color = next((t for t in tokens if _COLOR_RE.match(t)), None)
        if color:
            found.append((_identity(color, ground_vars), [t.lower() for t in tokens if t != color]))
    return found


def _is_hard(before: List[str], after: List[str]) -> bool:
    """True when a stop starts where the one before it ended, so no colour is blended."""
    if not after:
        return False
    return bool(_ZERO_RE.match(after[0])) or (bool(before) and after[0] == before[-1])


def _problem(arguments: str, ground_vars: Set[str]) -> Optional[str]:
    stops = _stops(arguments, ground_vars)
    if len(stops) < 2:
        return "a gradient whose stops cannot be read"
    if len({color for color, _ in stops} - {None}) < 2:
        return None
    if all(a[0] == b[0] or _is_hard(a[1], b[1]) for a, b in zip(stops, stops[1:])):
        return None
    return "a gradient that blends two colours"


def _file_row(ctx: _ContractsCtx, path: Path, found: List[Declaration], ground_vars: Set[str]) -> Optional[dict]:
    where = rel(ctx.root, path)
    marks = exemptions(read_text(path), "css", RULE)
    sites = []
    for d in found:
        if "mask" in d.prop or d.line in marks.reasons:
            continue
        for start, end in gradient_spans(d.value):
            why = _problem(d.value[start:end], ground_vars)
            if why:
                selector = " ".join(d.selector.split())[:60]
                sites.append((d.line, f"{why}: {selector} {{ {d.prop}: {d.value[:60]} }} at {where}:{d.line}"))
                break
    sites += [(line, f"{RULE}-exempt marker without a reason at {where}:{line}") for line in marks.bare]
    if not sites:
        return None
    sites.sort()
    return _result(RULE, "WARN", "decorative gradients (design.md Colors): "
                   + "; ".join(text for _line, text in sites), f"{where}:{sites[0][0]}")


def _check_decorative_gradient(ctx: _ContractsCtx) -> List[dict]:
    by_file = {p: list(declarations(read_text(p))) for p in ctx.css_files}
    # `_vendored/` bytes belong to the `vendored` lens: their names resolve, their values are not judged.
    own = [p for p in ctx.css_files if not is_third_party(p) and "_vendored" not in p.parts]
    if not any(gradient_spans(d.value) for p in own for d in by_file[p]):
        return [_result(RULE, "NA", "no gradient found")]
    values: Dict[str, Set[str]] = {}
    for found in by_file.values():
        for d in found:
            if d.prop.startswith("--"):
                values.setdefault(d.prop, set()).add(d.value.lower())
    # A variable that only ever says `transparent` shows nothing either.
    ground_vars = set(_GROUND) | {name for name, said in values.items() if said == {"transparent"}}
    rows = [row for p in own if (row := _file_row(ctx, p, by_file[p], ground_vars))]
    return rows or [_result(RULE, "PASS", "every gradient fades one colour, draws a pattern, masks, "
                                          "or is a declared exception")]
