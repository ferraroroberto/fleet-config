"""The `color-role` contract: words and their grounds take the colour roles the spec's table gives them.

`token-values` and `palette-role` settle that a colour is a named one with the
spec's value; this reads where it is used. The table under design.md "Colour
roles" says what each role may colour. A `var()` chain is followed to the role
it ends at, in the light and in the dark definitions; a `color-mix()` or a
relative colour derives a new colour and is not a use of the role.

Two properties are judged. `color` colours words, so its role needs `text` in
the table. `background` is a ground only where the same rule sets `color`: a
dot, a bar or a track with no words is a shape, which any role may fill. Borders,
outlines, `fill` and `stroke` draw shapes and edges, and are not judged.

An icon is not words: a rule whose selector names one (or a dot or a ring), that
paints through a mask, or that styles a class markup or a script puts beside an
icon class (`icon-button` included), may colour it with any role, and
`currentColor` names no role at all.

One rule that sets both `fg-muted` words and their ground is also measured, and
fails under AA's 4.5:1 with the spec's own values. A rule for a disabled control
is not: WCAG 1.4.3 leaves an inactive component out, as `spec-contrast` does.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Tuple

from ..colormath import AA_NORMAL, composite, contrast, parse_color
from ..css import DARK_SELECTOR_HINTS
from ..exemptions import exemptions
from ..files import read_text, rel
from ..tokens import ALIASES
from ._ctx import _ContractsCtx, _file_row, _result
from ._decls import Declaration, call_end, declarations, split, words
from .palette import _definitions

RULE = "color-role"
_THEMES = ("light", "dark")
_ROLE_OF = {f"--{name}": role[len("colors."):]
            for role, names in ALIASES.items() if role.startswith("colors.") for name in names}
_STATUS = frozenset({"success", "danger", "attention"})
_INK = ("color", "-webkit-text-fill-color")
_GROUND = ("background", "background-color")
_ICON_RE = re.compile(r"icon|glyph|\bsvg\b|chevron|caret|spinner|(?<![a-z])(?:dot|ring)(?![a-z])", re.I)
_CLASS_LIST_RE = re.compile(r"\bclass(?:Name)?\s*\+?=\s*\\?[\"'`]([^\"'`<>]*)")
_DISABLED_RE = re.compile(r"(?<!:not\():disabled|\[(?:aria-)?disabled|\.(?:is-)?disabled\b")
_VAR_OPEN_RE = re.compile(r"var\(\s*", re.I)

Env = Dict[str, Set[str]]


def _spec_mays(spec: Dict[str, str]) -> Dict[str, Set[str]]:
    """Role name to everything any row of the table lets it colour."""
    mays: Dict[str, Set[str]] = {}
    for key, names in spec.items():
        if not (key.startswith("color-roles.") and key.endswith(".roles")):
            continue
        may = spec.get(key[:-len("roles")] + "may", "")
        for name in filter(None, names.split(",")):
            mays.setdefault(name, set()).update(w.strip() for w in may.split(","))
    return mays


def _environments(paths: List[Path]) -> Dict[str, Env]:
    """Every value each custom property takes, per theme; dark falls back to light."""
    defined: Dict[str, Env] = {theme: {} for theme in _THEMES}
    for path in paths:
        for d in _definitions(read_text(path)):
            defined[d.theme].setdefault(d.name, set()).add(re.sub(r"\s*!\s*important$", "", d.shown, flags=re.I))
    return {"light": defined["light"], "dark": {**defined["light"], **defined["dark"]}}


def _var_parts(token: str) -> Optional[Tuple[str, str]]:
    """(name, fallback) when `token` is one whole `var()`, else None."""
    m = _VAR_OPEN_RE.match(token)
    if not m or call_end(token, m.end()) != len(token) - 1:
        return None
    name, _, fallback = token[m.end():-1].partition(",")
    return name.strip(), fallback.strip()


def _roles(token: str, env: Env, seen: Tuple[str, ...] = ()) -> Set[str]:
    """The palette roles a value token can end at; empty when it names none."""
    parts = _var_parts(token)
    if not parts:
        return set()
    name, fallback = parts
    if name in _ROLE_OF:
        return {_ROLE_OF[name]}
    if name in seen:
        return set()
    values = env.get(name) or ({fallback} if fallback else set())
    return {role for value in values for role in _roles(value.strip(), env, seen + (name,))}


def _tokens(value: str) -> Iterator[str]:
    for layer in split(re.sub(r"\s*!\s*important$", "", value, flags=re.I), ","):
        yield from words(layer)


def _fault(role: str, prop: str, may: Set[str]) -> str:
    """Why `role` may not be used in `prop`; empty when it may."""
    if prop == "background":
        return "" if "background" in may else f"`{role}` as the ground of words"
    if "text" in may:
        return ""
    return f"`{role}` on words, which take `{role}-text`" if role in _STATUS else f"`{role}` on words"


def _icon_classes(markup: str) -> Set[str]:
    """The classes put beside an icon class, whose `color` colours a glyph.

    A name ending in `-` is a prefix: a script completes it at run time."""
    found: Set[str] = set()
    for m in _CLASS_LIST_RE.finditer(markup):
        names = m.group(1).split()
        if any(_ICON_RE.search(name) for name in names):
            found.update(name for name in names if not _ICON_RE.search(name))
    return found


def _is_icon(rule: List[Declaration], icon_classes: Set[str]) -> bool:
    selector = rule[0].selector
    if _ICON_RE.search(selector):
        return True
    if any(d.prop in ("mask", "mask-image", "-webkit-mask", "-webkit-mask-image") for d in rule):
        return True
    subjects = [words(part)[-1] for part in split(selector, ",")]
    return all(any(name == icon or (icon.endswith("-") and name.startswith(icon))
                   for name in re.findall(r"\.([\w-]+)", subject) for icon in icon_classes)
               for subject in subjects)


def _ground(value: str, env: Env) -> str:
    """`value` with each app variable renamed to the spec's own, so the spec can price it."""
    def rename(name: str, seen: Tuple[str, ...] = ()) -> str:
        if name in _ROLE_OF:
            return f"var(--{_ROLE_OF[name]})"
        values = env.get(name)
        if not values or len(values) != 1 or name in seen:
            return f"var({name})"
        return expand(next(iter(values)), seen + (name,))

    def expand(text: str, seen: Tuple[str, ...] = ()) -> str:
        return re.sub(r"var\(\s*(--[\w-]+)\s*\)", lambda m: rename(m.group(1), seen), text)

    return expand(re.sub(r"\s*!\s*important$", "", value, flags=re.I))


def _muted_pair(rule: List[Declaration], envs: Dict[str, Env], ctx: _ContractsCtx) -> Optional[Tuple[int, str]]:
    """(line, what) when one rule puts `fg-muted` words on a ground they fall under AA on."""
    last = {("color" if d.prop == "color" else "ground"): d
            for d in rule if d.prop in ("color", *_GROUND)}
    if set(last) != {"color", "ground"}:
        return None
    ink, fill = last["color"], last["ground"]
    dark_only = any(h in ink.selector for h in DARK_SELECTOR_HINTS)
    for theme in ("dark",) if dark_only else _THEMES:
        env = envs[theme]
        if "fg-muted" not in {r for t in _tokens(ink.value) for r in _roles(t, env)}:
            continue
        tokens = {**ctx.spec_light, **((ctx.spec_dark or {}) if theme == "dark" else {})}
        card = parse_color("var(--card)", tokens)
        fg = parse_color("var(--fg-muted)", tokens)
        bg = parse_color(_ground(fill.value, env), tokens)
        if card is None or fg is None or bg is None:
            continue
        ground = composite(bg, card)
        ratio = contrast(composite(fg, ground), ground)
        if ratio < AA_NORMAL:
            return ink.line, f"`fg-muted` on `{fill.value[:50]}` reads {ratio:.2f}:1 ({theme})"
    return None


def _rule_faults(rule: List[Declaration], mays: Dict[str, Set[str]], envs: Dict[str, Env]) -> Iterator[Tuple[int, str]]:
    """(line, what) for each role one rule of words uses outside its job."""
    wordy = any(d.prop in _INK for d in rule)
    for d in rule:
        prop = "color" if d.prop in _INK else "background" if d.prop in _GROUND and wordy else None
        if prop is None:
            continue
        used = {role for token in _tokens(d.value) for theme in _THEMES for role in _roles(token, envs[theme])}
        for role in sorted(used & set(mays)):
            fault = _fault(role, prop, mays[role])
            if fault:
                yield d.line, f"{fault}: {d.selector[-50:]} {{ {d.prop} }}"


def _file_sites(ctx: _ContractsCtx, path: Path, mays: Dict[str, Set[str]], envs: Dict[str, Env],
                icon_classes: Set[str]) -> Optional[dict]:
    where = rel(ctx.root, path)
    text = read_text(path)
    marks = exemptions(text, "css", RULE)
    rules: Dict[int, List[Declaration]] = {}
    for d in declarations(text):
        rules.setdefault(d.block, []).append(d)
    found: List[Tuple[int, str]] = []
    for rule in rules.values():
        if _is_icon(rule, icon_classes):
            continue
        found += _rule_faults(rule, mays, envs)
        pair = None if _DISABLED_RE.search(rule[0].selector) else _muted_pair(rule, envs, ctx)
        if pair:
            found.append(pair)
    sites = [(line, f"{what} at {where}:{line}") for line, what in found if line not in marks.reasons]
    return _file_row(RULE, "colour roles used outside their job (design.md Colour roles)", where, sites, marks)


def _check_color_role(ctx: _ContractsCtx) -> List[dict]:
    mays = _spec_mays(ctx.spec_light)
    own = ctx.own(ctx.css_files)
    if not mays or not own:
        return [_result(RULE, "NA", "no stylesheet, or the spec declares no colour role table")]
    envs = _environments(ctx.css_files)
    icon_classes = _icon_classes(ctx.markup_own)
    rows = [row for p in own if (row := _file_sites(ctx, p, mays, envs, icon_classes))]
    return rows or [_result(RULE, "PASS", "every colour role is used for its job")]
