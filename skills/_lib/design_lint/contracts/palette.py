"""The `palette-role` contract: every colour custom property leads to the spec's palette.

`hardcoded-color` stops a literal outside a custom property and `token-values`
holds the mapped roles to the spec. Between them an app could still write
`--brand-x: #d97757`. This contract judges each definition on its own text, in
whatever block and theme it stands: a `var()` to another property passes here
because that property's own definition is judged too, so each stray is reported
once, where it is written.

One row per file, naming every stray and stating no total, so a gate baseline
held to the row's words sees one stray swapped for another.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set

from ..css import DARK_SELECTOR_HINTS, normalize_value
from ..exemptions import blank_comments, exemptions
from ..files import is_third_party, read_text, rel
from ..tokens import ALIASES
from ._ctx import _ContractsCtx, _result

RULE = "palette-role"
_ROLE_OF = {f"--{name}": role for role, names in ALIASES.items() if role.startswith("colors.") for name in names}
# The nav bar's glass, whose values the spec states per theme.
_ROLE_OF.update({"--tabbar-bg": "components.nav-glass.tabbarBg",
                 "--tabbar-border": "components.nav-glass.tabbarBorder",
                 "--tabbar-pill": "components.nav-glass.tabbarPill"})

_OPAQUE_RE = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|url\([^)\"']*\)")
_CUSTOM_PROP_RE = re.compile(r"\s*(--[\w-]+)\s*:(.*)", re.S)
_NOT_RE = re.compile(r":not\([^)]*\)")
_DARK_MEDIA_RE = re.compile(r"prefers-color-scheme\s*:\s*dark")
_CALL_RE = re.compile(r"([\w-]*)\(([^()]*)\)")
_TRAILING_ZERO_RE = re.compile(r"(\.\d*?)0+(?=\D|$)")

# What a resolved call leaves behind: a palette colour, a property nobody defines, a stray colour.
_ROLE, _UNDEFINED, _STRAY = "\x01", "\x02", "\x03"
_COLOR_FUNCS = frozenset({"rgb", "rgba", "hsl", "hsla", "hwb", "lab", "lch", "oklab", "oklch", "color"})
_FROM_ROLE_RE = re.compile(rf"\s*from\s+{_ROLE}")
# Mixing a role towards one of these makes a shade or a tint of the role, not another colour.
_NEUTRAL_RE = re.compile(r"(?<![\w-])(?:white|black)(?![\w-])|#(?:fff(?:fff)?|000(?:000)?)\b", re.I)
_NAMED = """aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown
burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan darkgoldenrod
darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred darksalmon darkseagreen
darkslateblue darkslategray darkslategrey darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue
firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey honeydew
hotpink indianred indigo ivory khaki lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan
lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray
lightslategrey lightsteelblue lightyellow lime limegreen linen magenta maroon mediumaquamarine mediumblue mediumorchid
mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise mediumvioletred midnightblue mintcream
mistyrose moccasin navajowhite navy oldlace olive olivedrab orange orangered orchid palegoldenrod palegreen
paleturquoise palevioletred papayawhip peachpuff peru pink plum powderblue purple rebeccapurple red rosybrown royalblue
saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue slateblue slategray slategrey snow springgreen
steelblue tan teal thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen""".split()
_LITERAL_RE = re.compile(rf"{_STRAY}|#[0-9a-f]{{3,8}}\b|(?<![\w-])(?:{'|'.join(_NAMED)})(?![\w-])", re.I)
# `217 119 87`, the channels an `rgb(var(--x) / 0.2)` elsewhere turns into a colour.
_CHANNELS_RE = re.compile(r"\d{1,3}(?:\s*,\s*|\s+)\d{1,3}(?:\s*,\s*|\s+)\d{1,3}")
_LENGTH_RE = re.compile(r"-?(?:\d*\.)?\d+(px|rem|em)?")


@dataclass(frozen=True)
class _Definition:
    name: str
    shown: str  # the value as written
    value: str  # the same with strings and URLs blanked
    theme: str
    line: int


def _definitions(text: str) -> Iterator[_Definition]:
    """Every custom property definition in a stylesheet, at any nesting depth."""
    code = blank_comments(text, "css")
    plain = _OPAQUE_RE.sub(lambda m: " " * len(m.group(0)), code)
    preludes: List[str] = []
    pos = 0
    for delim in re.finditer(r"[{};]", plain):
        m = _CUSTOM_PROP_RE.fullmatch(plain, pos, delim.start())
        if m and delim.group() != "{":
            scope = _NOT_RE.sub("", " ".join(preludes))
            dark = any(h in scope for h in DARK_SELECTOR_HINTS) or _DARK_MEDIA_RE.search(scope)
            yield _Definition(m.group(1), " ".join(code[m.start(2):m.end(2)].split()), m.group(2).strip(),
                              "dark" if dark else "light", text.count("\n", 0, m.start(1)) + 1)
        elif delim.group() == "{":
            preludes.append(code[pos:delim.start()])
        if delim.group() == "}" and preludes:
            preludes.pop()
        pos = delim.end()


def _resolve_call(name: str, args: str, defined: Set[str]) -> str:
    """What one innermost call comes to, its own nested calls already resolved."""
    name = name.lower()
    if name == "var":
        prop, _, fallback = args.partition(",")
        return _ROLE if prop.strip() in defined else fallback.strip() or _UNDEFINED
    if name == "color-mix":
        return _ROLE if _ROLE in args and not _LITERAL_RE.search(_NEUTRAL_RE.sub("", args)) else _STRAY
    if name in _COLOR_FUNCS:
        return _ROLE if _FROM_ROLE_RE.match(args) else _STRAY
    return f" {args} "


def _is_shadow(value: str) -> bool:
    """A shadow list draws depth, not a palette surface, whatever its colour."""
    for layer in value.split(","):
        words = [w for w in _LITERAL_RE.sub(" ", layer.replace(_ROLE, " ").replace(_UNDEFINED, " ")).split()
                 if w != "inset"]
        lengths = [_LENGTH_RE.fullmatch(w) for w in words]
        if len(words) < 2 or not all(lengths) or not any(m and m.group(1) for m in lengths):
            return False
    return True


def _off_palette(value: str, defined: Set[str]) -> bool:
    """True when `value` holds a colour that is not a role or derived from one."""
    if "drop-shadow(" in value:
        return False
    while True:
        resolved = _CALL_RE.sub(lambda m: _resolve_call(m.group(1), m.group(2), defined), value)
        if resolved == value:
            break
        value = resolved
    if _CHANNELS_RE.fullmatch(value.strip()):
        return True
    return bool(_LITERAL_RE.search(value)) and not _is_shadow(value)


def _canonical(value: str) -> str:
    return re.sub(r"\s*,\s*", ",", _TRAILING_ZERO_RE.sub(r"\1", normalize_value(value)))


def _is_role_value(d: _Definition, ctx: _ContractsCtx) -> bool:
    """True when a role's own property carries the spec's value for it, or its wide-gamut twin."""
    role = _ROLE_OF.get(d.name)
    if role is None:
        return False
    spec: Dict[str, str] = {**ctx.spec_light, **(ctx.spec_dark or {})} if d.theme == "dark" else ctx.spec_light
    return _canonical(d.shown) in {_canonical(spec[key]) for key in (role, f"{role}-p3") if key in spec}


def _file_row(ctx: _ContractsCtx, path: Path, definitions: List[_Definition], defined: Set[str]) -> Optional[dict]:
    where = rel(ctx.root, path)
    marks = exemptions(read_text(path), "css", RULE)
    sites = [(d.line, f"{d.name}: {d.shown[:60]} ({d.theme}) at {where}:{d.line}") for d in definitions
             if _off_palette(d.value, defined) and not _is_role_value(d, ctx) and d.line not in marks.reasons]
    sites += [(line, f"{RULE}-exempt marker without a reason at {where}:{line}") for line in marks.bare]
    if not sites:
        return None
    sites.sort()
    return _result(RULE, "WARN", "colour variables off the palette (design.md Colors): "
                   + "; ".join(text for _line, text in sites), f"{where}:{sites[0][0]}")


def _check_palette_role(ctx: _ContractsCtx) -> List[dict]:
    by_file = {p: list(_definitions(read_text(p))) for p in ctx.css_files}
    # `_vendored/` bytes belong to the `vendored` lens: their names count, their values are not judged.
    own = [p for p in ctx.css_files if not is_third_party(p) and "_vendored" not in p.parts]
    if not any(by_file[p] for p in own):
        return [_result(RULE, "NA", "no custom property found")]
    defined = {d.name for found in by_file.values() for d in found} | set(_ROLE_OF)
    rows = [row for p in own if (row := _file_row(ctx, p, by_file[p], defined))]
    return rows or [_result(RULE, "PASS", "every colour variable is a palette role, derives from one, "
                                          "or is a declared exception")]
