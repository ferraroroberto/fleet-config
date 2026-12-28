"""The `tint-mix` contract: a palette colour is tinted at the spec's strength, on every surface.

A tint is a colour mixed with `transparent` or with a surface, written as
`color-mix()` or as a relative colour with an alpha (`rgb(from var(--x) r g b / N)`).
A fill takes the strength of `accent-soft`; a hairline may also take those of
`accent-border-soft` and `accent-border-strong`; any other mix is one the spec
names under `mixes:`. Every percentage is read from the spec. A scale whose
strength carries data declares it with a `tint-mix-exempt: <reason>` comment.
A surface mixed with `transparent` is translucency, not a tint, and a percentage
inside a gradient is a position.

One row per file, naming every stray and stating no total, so a gate baseline
held to the row's words sees one stray swapped for another.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Tuple

from ..exemptions import exemptions
from ..files import is_third_party, read_text, rel
from ..tokens import ALIASES
from ._ctx import _ContractsCtx, _result
from ._decls import Declaration, call_end, declarations, split, words
from .gradients import gradient_spans

RULE = "tint-mix"
_FILL_KEY = "colors.accent-soft"
_HAIRLINE_KEYS = ("colors.accent-border-soft", "colors.accent-border-strong")
_SURFACE_ROLES = ("colors.canvas", "colors.canvas-subtle", "colors.card")
_ROLE_OF = {f"--{name}": role for role, names in ALIASES.items() if role.startswith("colors.") for name in names}
_CALL_RE = re.compile(r"(?<![\w-])(color-mix|rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\(", re.I)
_PERCENT_RE = re.compile(r"(\d*\.?\d+)%$")
_NUMBER_RE = re.compile(r"\d*\.?\d+$")
_COMPUTED_RE = re.compile(r"(?:calc|min|max|clamp)\(", re.I)
_HAIRLINE_PROPS = ("border", "outline", "stroke", "box-shadow", "-webkit-box-shadow", "column-rule")
_HAIRLINE_WORDS = frozenset({"border", "line", "hairline", "outline", "ring", "stroke"})
_TEXT_WORDS = frozenset({"text", "ink", "label", "fg", "shadow", "mask"})


@dataclass(frozen=True)
class _Mix:
    base: str                    # the colour being tinted, as a role or a name
    other: str                   # "transparent", a surface's role, or another colour
    share: Optional[float]       # the base's percentage; None when it cannot be read
    tint: bool                   # a palette colour over `transparent` or a surface


def _named(color: str) -> str:
    """A colour as the palette names it: its role, its own name, or the word itself."""
    text = " ".join(color.split())
    if text.lower().startswith("var("):
        name = text[4:-1].partition(",")[0].strip()
        return _ROLE_OF.get(name, name)
    return text.lower()


def _number(token: str, defined: Dict[str, str], scale: float) -> Optional[float]:
    """A strength written as a percentage or a bare alpha, following one `var()` to its value."""
    if token.lower().startswith("var("):
        token = defined.get(token[4:-1].partition(",")[0].strip(), token)
    if m := _PERCENT_RE.match(token):
        return float(m.group(1))
    return float(token) * scale if _NUMBER_RE.match(token) else None


def _is_tint(base: str, other: str, surfaces: Set[str]) -> bool:
    colored = base == "currentcolor" or base.startswith(("--", "colors."))
    return colored and base not in surfaces and (other == "transparent" or other in surfaces)


def _side(part: str) -> Tuple[str, Optional[str]]:
    """One `color-mix()` argument as (colour, strength); the strength stands before or after."""
    tokens = words(part)
    if len(tokens) < 2:
        return _named(part), None
    strength = next((t for t in tokens if t.endswith("%") or _COMPUTED_RE.match(t)), None)
    if strength is None:
        strength = tokens[-1]  # `var(--colour) var(--strength)`
    return _named(next((t for t in tokens if t != strength), "")), strength


def _color_mix(arguments: str, defined: Dict[str, str], surfaces: Set[str]) -> Optional[_Mix]:
    parts = split(arguments, ",")
    if len(parts) != 3:
        return None
    sides = [_side(parts[1]), _side(parts[2])]
    # Read from the tinted side, whichever it is written on.
    if not _is_tint(sides[0][0], sides[1][0], surfaces) and _is_tint(sides[1][0], sides[0][0], surfaces):
        sides.reverse()
    (base, strength), (other, rest) = sides
    if strength is not None:
        share = _number(strength, defined, 1)
    elif rest is not None:
        left = _number(rest, defined, 1)
        share = None if left is None else 100 - left
    else:
        share = 50.0
    return _Mix(base, other, share, _is_tint(base, other, surfaces))


def _relative(arguments: str, defined: Dict[str, str], surfaces: Set[str]) -> Optional[_Mix]:
    """`from <colour> … / <alpha>`: the colour at that strength over `transparent`."""
    halves = split(arguments, "/")
    head = words(halves[0])
    if len(halves) != 2 or len(head) < 2 or head[0].lower() != "from" or halves[1].lower() == "alpha":
        return None
    base = _named(head[1])
    return _Mix(base, "transparent", _number(halves[1], defined, 100), _is_tint(base, "transparent", surfaces))


def _mixes(value: str, defined: Dict[str, str], surfaces: Set[str]) -> Iterator[_Mix]:
    """Every mix a value holds outside its gradients."""
    positions = gradient_spans(value)
    for m in _CALL_RE.finditer(value):
        if any(start <= m.start() < end for start, end in positions):
            continue
        arguments = value[m.end():call_end(value, m.end())]
        read = _color_mix if m.group(1).lower() == "color-mix" else _relative
        if mix := read(arguments, defined, surfaces):
            yield mix


def _use(prop: str) -> Optional[str]:
    """What a declaration paints with: a fill, a hairline, or None for text and the rest."""
    if prop.startswith("--"):
        parts = set(prop.lower().strip("-").split("-"))
        if parts & _HAIRLINE_WORDS:
            return "hairline"
        return None if parts & _TEXT_WORDS else "fill"
    if prop.startswith(_HAIRLINE_PROPS):
        return "hairline"
    return "fill" if prop.startswith("background") or prop == "fill" else None


def _surfaces(values: Dict[str, List[str]]) -> Set[str]:
    """The names that stand for a surface: the spec's, and every variable defined only as one."""
    found = set(_SURFACE_ROLES)
    while True:
        more = {_ROLE_OF.get(name, name) for name, said in values.items()
                if all(v.lower().startswith("var(") and v.endswith(")") and _named(v) in found for v in said)}
        if more <= found:
            return found
        found |= more


def _spec_mixes(ctx: _ContractsCtx) -> Tuple[Dict[str, Set[float]], Set[Tuple[str, str, float]]]:
    """The strengths each use allows, and the mixes the spec names, all read from its front matter."""
    surfaces = set(_SURFACE_ROLES)

    def read(key: str) -> Optional[Tuple[str, str, float]]:
        mix = next(_mixes(ctx.spec_light.get(key, ""), {}, surfaces), None)
        return (mix.base, mix.other, mix.share) if mix and mix.share is not None else None

    fill = {m[2] for m in [read(_FILL_KEY)] if m}
    hairline = fill | {m[2] for m in map(read, _HAIRLINE_KEYS) if m}
    named = {m for k in ctx.spec_light if k.startswith("mixes.") if (m := read(k))}
    return {"fill": fill, "hairline": hairline}, named


def _problem(mix: _Mix, use: str, allowed: Dict[str, Set[float]], named: Set[Tuple[str, str, float]]) -> Optional[str]:
    if not mix.tint:
        return None
    if mix.share is None:
        return "a tint whose strength cannot be read"
    if mix.share <= 0 or mix.share >= 100 or (mix.base, mix.other, mix.share) in named:
        return None
    if any(abs(mix.share - strength) < 0.01 for strength in allowed[use]):
        return None
    wanted = " or ".join(f"{s:g}%" for s in sorted(allowed[use]))
    return f"a {mix.share:g}% tint on a {use} that takes {wanted}"


def _file_row(ctx: _ContractsCtx, path: Path, found: List[Declaration], defined: Dict[str, str],
              surfaces: Set[str], spec: Tuple[Dict[str, Set[float]], Set[Tuple[str, str, float]]]) -> Optional[dict]:
    where = rel(ctx.root, path)
    marks = exemptions(read_text(path), "css", RULE)
    sites = []
    for d in found:
        use = _use(d.prop)
        if use is None or "mask" in d.prop or d.line in marks.reasons:
            continue
        for mix in _mixes(d.value, defined, surfaces):
            why = _problem(mix, use, *spec)
            if why:
                selector = " ".join(d.selector.split())[:60]
                sites.append((d.line, f"{why}: {selector} {{ {d.prop}: {d.value[:60]} }} at {where}:{d.line}"))
                break
    sites += [(line, f"{RULE}-exempt marker without a reason at {where}:{line}") for line in marks.bare]
    if not sites:
        return None
    sites.sort()
    return _result(RULE, "WARN", "tints off the spec's strengths (design.md Colors): "
                   + "; ".join(text for _line, text in sites), f"{where}:{sites[0][0]}")


def _check_tint_mix(ctx: _ContractsCtx) -> List[dict]:
    by_file = {p: list(declarations(read_text(p))) for p in ctx.css_files}
    # `_vendored/` bytes belong to the `vendored` lens: their names resolve, their values are not judged.
    own = [p for p in ctx.css_files if not is_third_party(p) and "_vendored" not in p.parts]
    if not any(_CALL_RE.search(d.value) for p in own for d in by_file[p]):
        return [_result(RULE, "NA", "no colour mix found")]
    spec = _spec_mixes(ctx)
    if not spec[0]["fill"]:
        return [_result(RULE, "WARN", f"the spec states no tint strength ({_FILL_KEY}), so no tint was judged")]
    values: Dict[str, List[str]] = {}
    for found in by_file.values():
        for d in found:
            if d.prop.startswith("--"):
                values.setdefault(d.prop, []).append(d.value)
    defined = {name: said[0] for name, said in values.items()}
    surfaces = _surfaces(values)
    rows = [row for p in own if (row := _file_row(ctx, p, by_file[p], defined, surfaces, spec))]
    return rows or [_result(RULE, "PASS", "every tint is at a strength the spec names, "
                                          "or is a declared exception")]
