"""The `accent-stripe` contract: no coloured bar down one side of a rounded box.

A finding is one rule that has a radius and draws exactly one side, the left,
right or top, 2px or wider in an accent, status or tile colour: as a border
(logical names included) or as an unblurred inset shadow. A colour is followed
through `var()` to every value its name holds. Neutral lines pass, and so does a
circle, which is a spinner and not a box.

The rule is read on its own: a bar drawn by a `::before` box, or a radius or
width set in another rule, is left to the rendered review.

One row per file, naming every stray and stating no total, so a gate baseline
held to the row's words sees one stray swapped for another.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from ..colormath import parse_color
from ..exemptions import exemptions
from ..files import is_third_party, read_text, rel
from ..tokens import ALIASES
from ._ctx import _ContractsCtx, _file_row, _result
from ._decls import Declaration, call_end, declarations, split, words
from .palette import _NAMED

RULE = "accent-stripe"

_ROLE_OF = {f"--{name}": role for role, names in ALIASES.items() if role.startswith("colors.") for name in names}
_COLORED_ROLES = ("colors.accent", "colors.success", "colors.danger", "colors.attention", "colors.tile-")
_SIDES = ("top", "right", "bottom", "left")
_LOGICAL = {"block-start": ("top",), "block-end": ("bottom",), "inline-start": ("left",),
            "inline-end": ("right",), "block": ("top", "bottom"), "inline": ("left", "right")}
_BORDER_RE = re.compile(r"border(?:-(top|right|bottom|left|(?:block|inline)(?:-(?:start|end))?))?"
                        r"(?:-(width|color|style))?")
_RADIUS_RE = re.compile(r"(?:-webkit-|-moz-)?border(?:-(?:top|bottom|start|end)-(?:left|right|start|end))?-radius")
_SHADOW_PROPS = frozenset({"box-shadow", "-webkit-box-shadow"})
# A radius that leaves the box square or makes it a circle.
_NO_BOX_RADIUS = frozenset({"0", "0px", "0%", "0rem", "0em", "50%", "100%", "/",
                            "inherit", "initial", "unset", "revert", "revert-layer"})
_STYLES = frozenset({"none", "hidden", "solid", "dashed", "dotted", "double", "groove", "ridge", "inset", "outset"})
_WIDTH_WORDS = {"thin": 1.0, "medium": 3.0, "thick": 5.0}
_LENGTH_RE = re.compile(r"([+-]?(?:\d*\.)?\d+)(px|rem|em)?")
_MATH = ("calc(", "min(", "max(", "clamp(")
_MIN_PX = 2.0
# How far apart a literal's channels stand before it reads as a colour; the spec's greys sit under it.
_CHROMA = 48
_GREY_RE = re.compile(r"black|white|snow|ivory|gainsboro|silver|linen|.*gr[ae]y")
_HSL_RE = re.compile(r"hsla?\(\s*[^\s,]+[\s,]+(\d*\.?\d+)%")
_OKLCH_RE = re.compile(r"oklch\(\s*[\d.]+%?\s+(\d*\.?\d+)")
_RELATIVE_RE = re.compile(r"[a-z]+\(\s*from\s+(.*)\)", re.I | re.S)


@dataclass
class _Side:
    width: Optional[float] = None    # px; None when this rule does not say
    color: str = ""
    lines: List[int] = field(default_factory=list)


def _var(word: str) -> Optional[Tuple[str, str]]:
    """(name, fallback) when `word` is one whole `var()`."""
    if not word.lower().startswith("var(") or call_end(word, 4) != len(word) - 1:
        return None
    name, _, fallback = word[4:-1].partition(",")
    return name.strip(), fallback.strip()


def _is_colored(value: str, defined: Dict[str, List[str]], seen: frozenset = frozenset()) -> bool:
    """True when the colour is an accent, status or tile one, through any name it goes by."""
    text = value.strip()
    lowered = text.lower()
    if found := _var(text):
        name, fallback = found
        if role := _ROLE_OF.get(name):
            return role.startswith(_COLORED_ROLES) and role != "colors.accent-fg"
        if name in defined and name not in seen:
            return any(_is_colored(v, defined, seen | {name}) for v in defined[name])
        return bool(fallback) and _is_colored(fallback, defined, seen)
    if lowered.startswith(("color-mix(", "light-dark(")):
        arguments = text[text.index("(") + 1:-1]
        return any(_is_colored(w, defined, seen) for a in split(arguments, ",") for w in words(a))
    if m := _RELATIVE_RE.fullmatch(text):
        return _is_colored(words(m.group(1))[0], defined, seen)
    if m := _HSL_RE.match(lowered):
        return float(m.group(1)) >= 30
    if m := _OKLCH_RE.match(lowered):
        return float(m.group(1)) >= 0.06
    if lowered in _NAMED:
        return not _GREY_RE.fullmatch(lowered)
    if re.fullmatch(r"#(?:[0-9a-f]{4}|[0-9a-f]{8})", lowered):
        lowered = lowered[:4 if len(lowered) == 5 else 7]
    rgba = parse_color(lowered, {})
    return bool(rgba) and rgba[3] > 0 and max(rgba[:3]) - min(rgba[:3]) > _CHROMA


def _expand(value: str, defined: Dict[str, List[str]], seen: frozenset = frozenset()) -> List[str]:
    """The words of a value, a variable that holds a shorthand or a length replaced by what it holds.

    A variable that holds one colour stays, so all its values are judged.
    """
    out: List[str] = []
    for word in words(re.sub(r"\s*!important$", "", value)):
        found = _var(word)
        if not found or found[0] in _ROLE_OF or found[0] in seen:
            out.append(word)
            continue
        name, fallback = found
        held = defined[name][0] if name in defined else fallback
        parts = _expand(held, defined, seen | {name}) if held else []
        whole = len(parts) > 1 or bool(parts) and (_px(parts[0]) is not None or parts[0].lower() in _STYLES)
        out.extend(parts if whole else [word])
    return out


def _px(word: str) -> Optional[float]:
    text = word.lower()
    if text in _WIDTH_WORDS:
        return _WIDTH_WORDS[text]
    m = _LENGTH_RE.fullmatch(text)
    return float(m.group(1)) * (16 if m.group(2) in ("rem", "em") else 1) if m else None


def _spread(values: List[str]) -> Dict[str, str]:
    """A 1-4 value box shorthand, side by side."""
    top = values[0]
    right = values[1] if len(values) > 1 else top
    bottom = values[2] if len(values) > 2 else top
    left = values[3] if len(values) > 3 else right
    return dict(zip(_SIDES, (top, right, bottom, left)))


def _apply(sides: Dict[str, _Side], d: Declaration, defined: Dict[str, List[str]]) -> None:
    """Put one `border*` declaration on the sides it names."""
    m = _BORDER_RE.fullmatch(d.prop)
    if not m:
        return
    where, part = m.group(1), m.group(2)
    targets = _SIDES if not where else _LOGICAL.get(where, (where,))
    values = _expand(d.value, defined)
    if not values:
        return
    if part:
        per_side = _spread(values) if not where else dict(zip(targets, values * 2))
        for side in targets:
            if part == "width":
                sides[side].width = _px(per_side[side])
            elif part == "color":
                sides[side].color = per_side[side]
            elif per_side[side].lower() in ("none", "hidden"):
                sides[side].width = 0.0
            sides[side].lines.append(d.line)
        return
    width: Optional[float] = None
    style, color, computed = "", "", False
    for word in values:
        if word.lower() in _STYLES:
            style = word.lower()
        elif _px(word) is not None:
            width = _px(word)
        elif word.lower().startswith(_MATH):
            computed = True
        else:
            color = word
    if style in ("", "none", "hidden"):
        width = 0.0
    elif width is None and not computed:
        width = _WIDTH_WORDS["medium"]
    for side in targets:
        sides[side] = _Side(width, color, [d.line])


def _border_stripe(block: List[Declaration], defined: Dict[str, List[str]]) -> Optional[Tuple[str, List[int]]]:
    """(side, its lines) when exactly one side but the bottom is a wide coloured border."""
    sides = {side: _Side() for side in _SIDES}
    for d in block:
        _apply(sides, d, defined)
    marked = [s for s, v in sides.items()
              if v.width is not None and v.width >= _MIN_PX and v.color and _is_colored(v.color, defined)]
    if len(marked) != 1 or marked[0] == "bottom":
        return None
    return marked[0], sides[marked[0]].lines


def _shadow_side(layer: str, defined: Dict[str, List[str]]) -> Optional[str]:
    """The side an inset shadow layer draws a bar on, or None when it is a ring, a blur or neutral."""
    parts = _expand(layer, defined)
    if "inset" not in (p.lower() for p in parts):
        return None
    lengths = [v for p in parts if (v := _px(p)) is not None]
    colors = [p for p in parts if p.lower() != "inset" and _px(p) is None]
    if len(lengths) < 2 or any(lengths[2:]) or not any(_is_colored(c, defined) for c in colors):
        return None
    x, y = lengths[0], lengths[1]
    if abs(x) >= _MIN_PX and not y:
        return "left" if x > 0 else "right"
    return "top" if y >= _MIN_PX and not x else None


def _stripe(block: List[Declaration], defined: Dict[str, List[str]]) -> Optional[Tuple[str, Declaration, Set[int]]]:
    """(side, the declaration that draws it, every line that builds it) for one rule."""
    if found := _border_stripe(block, defined):
        side, lines = found
        return side, next(d for d in reversed(block) if d.line == lines[-1]), set(lines)
    for d in reversed(block):
        if d.prop not in _SHADOW_PROPS:
            continue
        for layer in split(d.value, ","):
            if side := _shadow_side(layer, defined):
                return side, d, {d.line}
        break
    return None


def _is_rounded(block: List[Declaration]) -> bool:
    return any(_RADIUS_RE.fullmatch(d.prop) and
               any(w.lower() not in _NO_BOX_RADIUS for w in words(re.sub(r"\s*!important$", "", d.value)))
               for d in block)


def _file_sites(ctx: _ContractsCtx, path: Path, found: List[Declaration],
                defined: Dict[str, List[str]]) -> Optional[dict]:
    where = rel(ctx.root, path)
    marks = exemptions(read_text(path), "css", RULE)
    blocks: Dict[int, List[Declaration]] = {}
    for d in found:
        blocks.setdefault(d.block, []).append(d)
    sites = []
    for block in blocks.values():
        if not _is_rounded(block) or not (stripe := _stripe(block, defined)):
            continue
        side, d, lines = stripe
        if lines & marks.reasons.keys():
            continue
        selector = " ".join(d.selector.split())[:60]
        sites.append((d.line, f"a coloured {side} stripe: {selector} {{ {d.prop}: {d.value[:60]} }} at {where}:{d.line}"))
    return _file_row(RULE, "accent stripes on rounded boxes (design.md Do's and Don'ts)", where, sites, marks)


def _check_accent_stripe(ctx: _ContractsCtx) -> List[dict]:
    by_file = {p: list(declarations(read_text(p))) for p in ctx.css_files}
    # `_vendored/` bytes belong to the `vendored` lens: their names resolve, their values are not judged.
    own = [p for p in ctx.css_files if not is_third_party(p) and "_vendored" not in p.parts]
    if not any(_BORDER_RE.fullmatch(d.prop) or d.prop in _SHADOW_PROPS for p in own for d in by_file[p]):
        return [_result(RULE, "NA", "no border or shadow found")]
    defined: Dict[str, List[str]] = {}
    for found in by_file.values():
        for d in found:
            if d.prop.startswith("--"):
                defined.setdefault(d.prop, []).append(d.value)
    rows = [row for p in own if (row := _file_sites(ctx, p, by_file[p], defined))]
    return rows or [_result(RULE, "PASS", "no rounded box carries a coloured stripe on one side, "
                                          "or it is a declared exception")]
