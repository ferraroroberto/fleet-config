"""The `radius-role` contract: every corner is a radius token, and the element's own one where that is clear.

A `border-radius` value or corner longhand is a radius token (by the app's
alias, a variable that resolves to one, or a `calc()` over one), `0`, `50%` or a
CSS-wide keyword. The prompt bubble's small corner is read from the spec
(`chat-turn.promptRounded`). A token's own value is `token-values`' business.

Where the subject of a selector names its role (`.card`, `.chip`,
`.settings-group`, `.code-inline`, or a bare `button`, `input`, `select`,
`textarea`), the token must be that role's. Any other element keeps its choice
for the rendered review.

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
from ._ctx import _ContractsCtx, _file_row, _result
from ._decls import Declaration, call_end, declarations, split, words

RULE = "radius-role"

_PROP_RE = re.compile(r"(?:-webkit-|-moz-)?border(?:-(?:top|bottom|start|end)-(?:left|right|start|end))?-radius")
_ROLE_OF = {f"--{name}": role for role, names in ALIASES.items() if role.startswith("rounded.") for name in names}
_LEGAL = frozenset({"0", "0px", "0%", "50%", "inherit", "initial", "unset", "revert", "revert-layer"})
_MATH_RE = re.compile(r"(?:-webkit-)?(?:calc|min|max|clamp)\(", re.I)
_PROMPT_KEY = "components.chat-turn.promptRounded"

# The class that names an element's role, most specific first; then the native tags.
_CLASS_ROLES = (
    ("settings-group", "rounded.group"),
    ("code-inline", "rounded.code"),
    ("chip", "rounded.pill"),
    ("card", "rounded.lg"),
)
_TAG_ROLES = {tag: "rounded.md" for tag in ("button", "input", "select", "textarea")}
_PSEUDO_CLASS_RE = re.compile(r":[\w-]+(?:\((?:[^()]|\([^()]*\))*\))?")
# Spaces inside `:not(…)` or `:is(…)` are not combinators.
_PSEUDO_ARGS_RE = re.compile(r"(?<=\()[^()]*(?=\))")


def _role_of_selector(part: str) -> Optional[str]:
    """The role one selector's subject names, or None when it is not clear.

    A tag counts only alone: under an ancestor (a menu item) or with a class or
    attribute (a checkbox, an icon button) it is some other component.
    """
    compounds = re.split(r"\s*[>+~]\s*|\s+", _PSEUDO_ARGS_RE.sub("", part.strip()))
    subject = compounds[-1]
    if "::" in subject:
        return None
    bare = _PSEUDO_CLASS_RE.sub("", subject)
    classes = set(re.findall(r"\.([\w-]+)", re.sub(r"\[[^\]]*\]", "", bare)))
    for name, role in _CLASS_ROLES:
        if name in classes:
            return role
    return _TAG_ROLES.get(bare.lower()) if len(compounds) == 1 else None


def _tokens_in(value: str, defined: Dict[str, str], seen: frozenset = frozenset()) -> Tuple[Set[str], bool]:
    """`(radius roles the value reads, True when nothing else sets a size)` for one corner."""
    text = value.strip()
    if text.lower() in _LEGAL:
        return set(), True
    lowered = text.lower()
    if lowered.startswith("var(") and call_end(text, 4) == len(text) - 1:
        name, _, fallback = text[4:-1].partition(",")
        name = name.strip()
        if name in _ROLE_OF:
            return {_ROLE_OF[name]}, True
        if name in defined and name not in seen:
            return _corners(defined[name], defined, seen | {name})
        return _corners(fallback, defined, seen) if fallback.strip() else (set(), False)
    if _MATH_RE.match(lowered):
        roles: Set[str] = set()
        for m in re.finditer(r"var\(", text):
            found, _ = _tokens_in(text[m.start():call_end(text, m.end()) + 1], defined, seen)
            roles |= found
        return roles, bool(roles)
    return set(), False


def _corners(value: str, defined: Dict[str, str], seen: frozenset = frozenset()) -> Tuple[Set[str], bool]:
    """`_tokens_in` over every corner of a shorthand, both radii of `a / b` included."""
    roles: Set[str] = set()
    ok = True
    parts = [w for half in split(value, "/") for w in words(half)]
    for part in parts:
        found, fine = _tokens_in(part, defined, seen)
        roles |= found
        ok = ok and fine
    return roles, ok and bool(parts)


def _is_prompt_bubble(value: str, shape: List[str], tokens: Set[str], defined: Dict[str, str]) -> bool:
    """True when the value is the spec's bubble: its literal corner, a radius token on the others."""
    corners = words(value)
    if len(corners) != 4 or len(shape) != 4:
        return False
    return all(mine.lower() == spec if spec not in tokens else _tokens_in(mine, defined)[1]
               for mine, spec in zip(corners, shape))


def _problem(d: Declaration, defined: Dict[str, str], shape: List[str], sizes: Set[str]) -> Optional[str]:
    """Why one declaration is a finding, or None."""
    value = re.sub(r"\s*!important$", "", d.value)
    roles, fine = _corners(value, defined)
    if not fine:
        if _is_prompt_bubble(value, shape, sizes, defined):
            return None
        return "a corner that is not a radius token"
    for part in split(d.selector, ","):
        wanted = _role_of_selector(part)
        if wanted and roles - {wanted}:
            return f"a corner that is not its role's token ({wanted})"
    return None


def _file_sites(ctx: _ContractsCtx, path: Path, found: List[Declaration], defined: Dict[str, str],
                shape: List[str], sizes: Set[str]) -> Optional[dict]:
    where = rel(ctx.root, path)
    marks = exemptions(read_text(path), "css", RULE)
    sites = []
    for d in found:
        if d.line in marks.reasons or not _PROP_RE.fullmatch(d.prop):
            continue
        why = _problem(d, defined, shape, sizes)
        if why:
            selector = " ".join(d.selector.split())[:60]
            sites.append((d.line, f"{why}: {selector} {{ {d.prop}: {d.value[:60]} }} at {where}:{d.line}"))
    return _file_row(RULE, "corners off their role's token (design.md Shapes)", where, sites, marks)


def _check_radius_role(ctx: _ContractsCtx) -> List[dict]:
    by_file = {p: list(declarations(read_text(p))) for p in ctx.css_files}
    # `_vendored/` bytes belong to the `vendored` lens: their names resolve, their values are not judged.
    own = [p for p in ctx.css_files if not is_third_party(p) and "_vendored" not in p.parts]
    if not any(_PROP_RE.fullmatch(d.prop) for p in own for d in by_file[p]):
        return [_result(RULE, "NA", "no corner radius found")]
    defined: Dict[str, str] = {}
    for found in by_file.values():
        for d in found:
            if d.prop.startswith("--"):
                defined.setdefault(d.prop, d.value)
    shape = ctx.spec_light.get(_PROMPT_KEY, "").lower().split()
    # The spec's role sizes: a bubble corner holding one of these takes the token, not the number.
    sizes = {v.lower() for k, v in ctx.spec_light.items() if k.startswith("rounded.")}
    rows = [row for p in own if (row := _file_sites(ctx, p, by_file[p], defined, shape, sizes))]
    return rows or [_result(RULE, "PASS", "every corner is a radius token, the element's own where its "
                                          "role is clear, or a declared exception")]
