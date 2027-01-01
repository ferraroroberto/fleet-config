"""Foundation contracts: the palette, the type scale, the font stack and touch panning.

These read the app's own CSS outside `_vendored/`, whose bytes the `vendored`
lens owns; in the repo that publishes the components they read `_vendored/`. Every row states a total and names no evidence file, so fixing one
site can only lower the finding a gate baseline holds.
"""
from __future__ import annotations

import re
from typing import Dict, Iterator, List, Optional, Set, Tuple

from ..css import _ANY_DECL_RE, _BLOCK_RE, _COLOR_LITERAL_RE, normalize_value
from ..selectors import selector_group
from ..tokens import ALIASES, app_props, map_tokens
from ._ctx import _ContractsCtx, _loc_at, _result

_VAR_ONLY_RE = re.compile(r"var\(\s*(--[\w-]+)\s*\)")
# A shadow, a filter or a mask draws depth or a shape, not a palette surface.
_NOT_PALETTE_PROPS = frozenset({"box-shadow", "text-shadow", "filter", "backdrop-filter", "-webkit-backdrop-filter",
                                "mask", "mask-image", "-webkit-mask", "-webkit-mask-image"})
_SIZE_RE = re.compile(r"(\d*\.?\d+)(px|rem)")
_MONO_RE = re.compile(r"mono|\bcode\b|\bpre\b", re.I)
# Roles whose size is on the scale only where the role is: Footnote is mono code, and the
# tab label's outgoing size was the nav tabs' alone.
_SCOPED_SIZES = {"typography.footnote.fontSize": _MONO_RE,
                 "typography.tab-label.fontSizeOutgoing": re.compile(r"tab", re.I)}
_SYSTEM_FONT_RE = re.compile(r"system-ui|-apple-system|monospace|inherit|initial|var\(", re.I)
_WEB_FONT_RE = re.compile(r"@font-face|fonts\.(?:googleapis|gstatic|bunny)\.")
_TILE_VAR_RE = re.compile(r"var\(\s*--tile-(?:green|blue|purple|orange|yellow)\b")
_ROOT_PX = 16


def in_vendored(ctx: _ContractsCtx, blob: str, pos: int) -> bool:
    """True when `pos` in a `/*FILE ...*/` blob lies in the app's copy of a scaffold component."""
    return ctx.is_copy(_loc_at(blob, pos).rsplit(":", 1)[0].split("/"))


def _own_decls(ctx: _ContractsCtx) -> Iterator[Tuple[str, str, str, str, str]]:
    """(selector, body, property, value, file:line) for every app-authored declaration
    outside `_vendored/`, custom property definitions left out."""
    for m in _BLOCK_RE.finditer(ctx.css_own):
        if in_vendored(ctx, ctx.css_own, m.start(2)):
            continue
        sel, body = selector_group(m.group(1)), m.group(2) + ";"
        for d in _ANY_DECL_RE.finditer(body):
            if not d.group(1).startswith("--"):
                yield sel, body, d.group(1).lower(), d.group(2).strip(), _loc_at(ctx.css_own, m.start(2) + d.start())


def _report(check_id: str, sites: List[str], what: str, ok: str) -> List[dict]:
    if not sites:
        return [_result(check_id, "PASS", ok)]
    more = f" (showing 6 of {len(sites)})" if len(sites) > 6 else ""
    return [_result(check_id, "WARN", f"{len(sites)} {what}: " + "; ".join(sites[:6]) + more)]


def _follow(name: str, props: Dict[str, Tuple[str, int]], root: Dict[str, Tuple[str, int]]) -> str:
    """The value at the end of a plain `var(--x)` chain, the dark theme inheriting `:root`."""
    value = f"var({name})"
    for _ in range(6):
        m = _VAR_ONLY_RE.fullmatch(value.strip())
        if not m:
            break
        value = (props.get(m.group(1)) or root.get(m.group(1)) or ("", 0))[0]
    return normalize_value(value)


def _check_token_values(ctx: _ContractsCtx) -> List[dict]:
    # The app's custom properties carry the spec's values in both themes. An app
    # may name one role twice (`--deficit` beside `--danger`), so a role drifts
    # only when no name it may use resolves to the spec value.
    if not ctx.css_own.strip():
        return [_result("token-values", "NA", "no CSS found")]
    app, fname = app_props(ctx.root, ctx.css_files)
    report = map_tokens(ctx.spec_light, ctx.spec_dark or {}, app, fname)
    sites: List[str] = []
    for d in report["drift"]:  # type: ignore[attr-defined]
        theme = d["theme"]
        values = {_follow(f"--{name}", app[theme], app["light"]) for name in ALIASES[d["role"]]}
        if values.isdisjoint(normalize_value(v) for v in d["accepted"]):
            sites.append(f"{d['var']} ({theme}) is {d['app'] or 'unset'}, {d['role']} is {d['spec']}")
    sites += [f"no custom property for {m['role']}" for m in report["missing"]]  # type: ignore[attr-defined]
    return _report("token-values", sites, "design token(s) off the spec (design.md Colors)",
                   "every mapped token carries the spec value in both themes")


def _check_hardcoded_color(ctx: _ContractsCtx) -> List[dict]:
    # A colour is written once, as a custom property. A value derived from a
    # token (`rgb(from var(--x) ...)`, a mix over one) is the token.
    if not ctx.css_own.strip():
        return [_result("hardcoded-color", "NA", "no CSS found")]
    sites = [f"{loc} {prop}: {value[:40]}" for _sel, _body, prop, value, loc in _own_decls(ctx)
             if prop not in _NOT_PALETTE_PROPS and "var(--" not in value and _COLOR_LITERAL_RE.search(value)]
    return _report("hardcoded-color", sites, "colour literal(s) outside a custom property (design.md Colors)",
                   "every colour comes from a custom property")


def _px(value: str) -> Optional[float]:
    """A `px` or `rem` size in px at the 16px root, else None."""
    m = _SIZE_RE.fullmatch(value)
    return float(m.group(1)) * (_ROOT_PX if m.group(2) == "rem" else 1) if m else None


def _check_font_scale(ctx: _ContractsCtx) -> List[dict]:
    # A px or rem `font-size` sits on the type scale; a scoped role's size counts
    # only in a rule of its kind. em and % are relative, so not judged.
    # A size the spec is leaving (`fontSizeOutgoing`) stays on the scale until its rollout closes.
    scale: Set[Optional[float]] = {_px(v) for k, v in ctx.spec_light.items()
                                   if k.startswith("typography.") and k.endswith((".fontSize", ".fontSizeOutgoing"))
                                   and k not in _SCOPED_SIZES}
    if not scale or not ctx.css_own.strip():
        return [_result("font-scale", "NA", "no CSS, or the spec declares no type scale")]
    scoped = {_px(ctx.spec_light[k]): rx for k, rx in _SCOPED_SIZES.items() if k in ctx.spec_light}
    sites: List[str] = []
    for sel, body, prop, value, loc in _own_decls(ctx):
        px = _px(value) if prop == "font-size" else None
        if px is not None and px not in scale and not (px in scoped and scoped[px].search(sel + body)):
            sites.append(f"{loc} {value}")
    return _report("font-scale", sites, "font size(s) off the type scale (design.md Typography)",
                   "every fixed font size is on the type scale")


def _check_font_stack(ctx: _ContractsCtx) -> List[dict]:
    # The system stack everywhere: no web font, no other family.
    if not ctx.css_own.strip():
        return [_result("font-stack", "NA", "no CSS found")]
    sites = [f"{_loc_at(blob, m.start())} {m.group(0)}" for blob in (ctx.css_own, ctx.markup_own)
             for m in _WEB_FONT_RE.finditer(blob) if not in_vendored(ctx, blob, m.start())]
    sites += [f"{loc} {value[:40]}" for sel, _body, prop, value, loc in _own_decls(ctx)
              if prop == "font-family" and "@font-face" not in sel and not _SYSTEM_FONT_RE.search(value)]
    return _report("font-stack", sites, "web font(s) or non-system font family(s) (design.md Typography)",
                   "only the system and mono stacks are used")


def _check_tile_fill_scope(ctx: _ContractsCtx) -> List[dict]:
    # The five saturated tile fills colour an icon tile and nothing else.
    uses = [(sel, loc) for sel, _body, _prop, value, loc in _own_decls(ctx) if _TILE_VAR_RE.search(value)]
    if not uses:
        return [_result("tile-fill-scope", "NA", "no tile-* fill used")]
    return _report("tile-fill-scope", [loc for sel, loc in uses if "tile" not in sel.lower()],
                   "tile-* fill(s) used off an icon tile (design.md Colors)", "tile-* fills only colour icon tiles")


def _check_touch_action(ctx: _ContractsCtx) -> List[dict]:
    # The second half of the zoom lock: no double-tap zoom.
    if not ctx.index_files:
        return [_result("touch-action", "NA", "no index.html found")]
    if re.search(r"touch-action\s*:\s*manipulation", ctx.css_all):
        return [_result("touch-action", "PASS", "touch-action: manipulation declared")]
    return [_result("touch-action", "WARN", "no touch-action: manipulation, so a double tap zooms (design.md Layout)")]
