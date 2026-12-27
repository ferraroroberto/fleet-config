"""The `shadow-layer` contract: a shadow marks a floating layer, and only through a shadow token.

Cards lift by surface and hairline. A `box-shadow`, `text-shadow` or
`drop-shadow()` is depth, so it names one of the spec's three shadow tokens on a
selector that names a floating component. A zero-blur layer is a drawn line (a
ring, an inset boundary), which is a border and passes. No shadow is pure black.

Whether a selector floats cannot be read from CSS alone: the words below are the
declared list, a `shadow-layer-exempt: <reason>` comment declares the rest, and
the rendered review judges what is left.

One row per file, naming every stray and stating no total, so a gate baseline
held to the row's words sees one stray swapped for another.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional

from ..exemptions import blank_comments, exemptions
from ..files import is_third_party, read_text, rel
from ._ctx import _ContractsCtx, _result

RULE = "shadow-layer"
TOKENS = ("--shadow", "--tabbar-shadow", "--segment-shadow")
# The floating components (design.md Elevation), as words of a class, id, element or attribute.
FLOATING_WORDS = frozenset({
    "menu", "popover", "popup", "pop", "dropdown", "flyout", "tooltip", "tip", "toast", "dialog", "modal", "sheet", "drawer",
    "nav", "tabbar", "segmented", "segment", "switch", "thumb",
})

_SHADOW_PROPS = frozenset({"box-shadow", "-webkit-box-shadow", "text-shadow"})
_FILTER_PROPS = frozenset({"filter", "-webkit-filter"})
_KEYWORDS = frozenset({"none", "inherit", "initial", "unset", "revert", "revert-layer"})
_OPAQUE_RE = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|url\([^)\"']*\)")
_DECL_RE = re.compile(r"\s*(-{0,2}[A-Za-z][\w-]*)\s*:(.*)", re.S)
_CONDITION_RE = re.compile(r":(?:not|has)\((?:[^()]|\([^()]*\))*\)")
_WORD_RE = re.compile(r"[a-z]+")
_LENGTH_RE = re.compile(r"[+-]?(?:\d*\.)?\d+(?:px|rem|em|vw|vh|%)?")
_CALL_RE = re.compile(r"([\w-]+)\(([^()]*)\)")
_BLACK_RE = re.compile(
    r"(?<![\w-])black(?![\w-])"
    r"|#(?:000[0-9a-f]?|000000(?:[0-9a-f]{2})?)(?![0-9a-f])"
    r"|(?<![\w-])rgba?\(\s*(?:0%?(?![\d.])[\s,]*){3}"
    r"|(?<![\w-])hsla?\(\s*[^\s,()]+[\s,]+[^\s,()]+[\s,]+0%?(?![\d.])"
    r"|(?<![\w-])okl(?:ch|ab)\(\s*0%?(?![\d.])",
    re.I)
_TINTING_MIX_RE = re.compile(r"color-mix\((?:[^()]|\([^()]*\))*var\((?:[^()]|\([^()]*\))*\)(?:[^()]|\([^()]*\))*\)")
# What an expanded `var()` of a shadow token leaves in the value.
_TOKEN = "\x01"


@dataclass(frozen=True)
class _Declaration:
    prop: str
    value: str
    selector: str
    line: int


def _declarations(text: str) -> Iterator[_Declaration]:
    """Every declaration in a stylesheet with the selector it sits under, nesting included."""
    code = blank_comments(text, "css")
    plain = _OPAQUE_RE.sub(lambda m: " " * len(m.group(0)), code)
    preludes: List[str] = []
    pos = 0
    for delim in re.finditer(r"[{};]", plain):
        m = _DECL_RE.fullmatch(plain, pos, delim.start())
        if m and delim.group() != "{":
            selector = " ".join(p.strip() for p in preludes if not p.strip().startswith("@"))
            prop = m.group(1) if m.group(1).startswith("--") else m.group(1).lower()
            yield _Declaration(prop, " ".join(m.group(2).split()), selector,
                               text.count("\n", 0, m.start(1)) + 1)
        elif delim.group() == "{":
            preludes.append(code[pos:delim.start()])
        if delim.group() == "}" and preludes:
            preludes.pop()
        pos = delim.end()


def _split(value: str, separator: str) -> List[str]:
    """`value` split on `separator` outside parentheses."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(value):
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if ch == separator and depth == 0:
            parts.append(value[start:i])
            start = i + 1
    parts.append(value[start:])
    return [p.strip() for p in parts if p.strip()]


def _floats(selector: str) -> bool:
    """True when every selector of the list names a floating component."""
    parts = _split(_CONDITION_RE.sub("", selector).lower(), ",")
    return bool(parts) and all(FLOATING_WORDS & set(_WORD_RE.findall(p)) for p in parts)


def _is_pure_black(value: str) -> bool:
    return bool(_BLACK_RE.search(_TINTING_MIX_RE.sub("", value)))


def _call_end(value: str, opened: int) -> int:
    """The index of the `)` closing the call whose arguments start at `opened`."""
    depth = 1
    for i in range(opened, len(value)):
        depth += {"(": 1, ")": -1}.get(value[i], 0)
        if not depth:
            return i
    return len(value)


def _expand(value: str, defined: Dict[str, str], seen: frozenset = frozenset()) -> str:
    """`value` with each `var()` replaced by what it stands for; a shadow token stays a token."""
    start = value.find("var(")
    if start < 0:
        return value
    end = _call_end(value, start + 4)
    args = value[start + 4:end]
    name, _, fallback = args.partition(",")
    name = name.strip()
    if name in TOKENS:
        found = _TOKEN
    elif name in defined and name not in seen:
        found = _expand(defined[name], defined, seen | {name})
    elif fallback.strip():
        found = _expand(fallback.strip(), defined, seen)
    else:
        found = "?"
    return value[:start] + f" {found} " + _expand(value[end + 1:], defined, seen)


def _is_drawn_line(layer: str) -> bool:
    """True for a layer with offsets and no blur: a ring or a boundary, not depth."""
    while True:
        # A computed length counts as a non-zero one; a colour function is not a length.
        flat = _CALL_RE.sub(lambda m: " 1px " if m.group(1) in ("calc", "min", "max", "clamp") else " colour ", layer)
        if flat == layer:
            break
        layer = flat
    lengths = [w for w in layer.split() if _LENGTH_RE.fullmatch(w)]
    return len(lengths) >= 2 and (len(lengths) < 3 or float(re.match(r"[+-]?[\d.]+", lengths[2]).group()) == 0)


def _shadow_lists(d: _Declaration) -> List[str]:
    """The shadow lists a declaration holds: its value, or each `drop-shadow()` in a filter."""
    if d.prop in _SHADOW_PROPS:
        return [re.sub(r"\s*!important$", "", d.value)]
    if d.prop not in _FILTER_PROPS:
        return []
    lowered = d.value.lower()
    return [d.value[m.end():_call_end(d.value, m.end())] for m in re.finditer(r"drop-shadow\(", lowered)]


def _problem(d: _Declaration, value: str, defined: Dict[str, str]) -> Optional[str]:
    """Why one shadow list is a finding, or None."""
    for layer in _split(_expand(value, defined), ","):
        if layer.lower() in _KEYWORDS:
            continue
        if _TOKEN in layer:
            if not set(layer.split()) <= {_TOKEN, "inset"}:
                return "a shadow token mixed with a literal"
            if not _floats(d.selector):
                return "a shadow on a selector that names no floating component"
        elif not _is_drawn_line(layer):
            return "a shadow that is not a shadow token"
    return "a pure black shadow" if _is_pure_black(value) and "var(" in value else None


def _file_row(ctx: _ContractsCtx, path: Path, declarations: List[_Declaration],
              defined: Dict[str, str]) -> Optional[dict]:
    where = rel(ctx.root, path)
    marks = exemptions(read_text(path), "css", RULE)
    sites = []
    for d in declarations:
        if d.line in marks.reasons:
            continue
        if d.prop.startswith("--"):
            if "shadow" in d.prop and _is_pure_black(d.value):
                sites.append((d.line, f"a pure black shadow token {d.prop}: {d.value[:60]} at {where}:{d.line}"))
            continue
        for value in _shadow_lists(d):
            why = _problem(d, value, defined)
            if why:
                selector = " ".join(d.selector.split())[:60]
                sites.append((d.line, f"{why}: {selector} {{ {d.prop}: {d.value[:60]} }} at {where}:{d.line}"))
                break
    sites += [(line, f"{RULE}-exempt marker without a reason at {where}:{line}") for line in marks.bare]
    if not sites:
        return None
    sites.sort()
    return _result(RULE, "WARN", "shadows off the floating layers (design.md Elevation & Depth): "
                   + "; ".join(text for _line, text in sites), f"{where}:{sites[0][0]}")


def _check_shadow_layer(ctx: _ContractsCtx) -> List[dict]:
    by_file = {p: list(_declarations(read_text(p))) for p in ctx.css_files}
    # `_vendored/` bytes belong to the `vendored` lens: their names resolve, their values are not judged.
    own = [p for p in ctx.css_files if not is_third_party(p) and "_vendored" not in p.parts]
    if not any(_shadow_lists(d) or (d.prop.startswith("--") and "shadow" in d.prop)
               for p in own for d in by_file[p]):
        return [_result(RULE, "NA", "no shadow found")]
    defined: Dict[str, str] = {}
    for found in by_file.values():
        for d in found:
            if d.prop.startswith("--"):
                defined.setdefault(d.prop, d.value)
    rows = [row for p in own if (row := _file_row(ctx, p, by_file[p], defined))]
    return rows or [_result(RULE, "PASS", "every shadow is a shadow token on a floating layer, "
                                          "a drawn line, or a declared exception")]
