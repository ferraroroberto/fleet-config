"""Typography contracts.

Form controls inheriting the body font, uppercase only through a caps role the
spec makes legal (today none), and `word-break: break-all` only on opaque strings. All three
WARN, never FAIL: they landed after the apps they flag, which fix them in
their own lanes.
"""
from __future__ import annotations

import re
from typing import List

from ..css import _ANY_DECL_RE, _BLOCK_RE
from ..rules import BREAK_ALL_OK
from ..selectors import selector_group
from ._ctx import _ContractsCtx, _loc_at, _result

_FORM_TAGS = ("button", "input", "select", "textarea")
# selectors where break-all is right: opaque strings with no word boundaries
_BREAK_ALL_OK_RE = re.compile(BREAK_ALL_OK, re.I)


def _rules(css: str):
    """(selector list, {prop: value}, match start) for every innermost rule."""
    for bm in _BLOCK_RE.finditer(css):
        decls = {p.lower(): v.strip() for p, v in _ANY_DECL_RE.findall(bm.group(2) + ";")}
        yield selector_group(bm.group(1)), decls, bm.start(2)


def _check_form_font_inherit(ctx: _ContractsCtx) -> List[dict]:
    # 25. form controls inherit the body font — UA stylesheets give
    #     button/input/select/textarea their own font, so without a global
    #     `font: inherit` they render in the platform default (Arial on Windows
    #     Chrome). The vendored scaffold base ships the rule
    #     so css_all — vendored included — counts.
    if not ctx.css_all.strip():
        return [_result("form-font-inherit", "NA", "no CSS found")]
    covered: set = set()
    where = None
    for sel, decls, pos in _rules(ctx.css_all):
        inherits = (decls.get("font", "").startswith("inherit")
                    or decls.get("font-family", "") == "inherit")
        if not inherits:
            continue
        # a bare element selector (optionally in a list) — `.card button` is
        # one control's fix, not the global reset
        for part in re.split(r"\s*,\s*", sel):
            tag = (part.strip().splitlines() or [""])[-1].strip().lower()
            if tag in _FORM_TAGS:
                covered.add(tag)
                where = where or _loc_at(ctx.css_all, pos)
    missing = [t for t in _FORM_TAGS if t not in covered]
    if missing:
        return [_result("form-font-inherit", "WARN",
                         "form controls keep the UA font — no global `font: inherit` "
                         f"(or `font-family: inherit`) for: {', '.join(missing)} "
                         "(design.md typography; project-scaffolding#266 base rule)", where)]
    return [_result("form-font-inherit", "PASS",
                     "button, input, select and textarea inherit the body font", where)]


def _check_uppercase_role(ctx: _ContractsCtx) -> List[dict]:
    # 26. caps only through a role the spec makes legal, and design.md
    #     Typography makes none. A list group header (`overline`) still in
    #     capitals is its own opt-in row, so an app that has not adopted the
    #     sentence-case role yet keeps a green gate.
    #     App-authored CSS only: a bundled library's labels aren't the app's.
    legal = [k.split(".")[1] for k, v in ctx.spec_light.items()
             if k.startswith("typography.") and k.endswith(".textTransform") and v == "uppercase"]
    stray: List[str] = []
    heads: List[str] = []
    first = first_head = None
    for sel, decls, pos in _rules(ctx.css_own):
        if decls.get("text-transform", "").lower() != "uppercase":
            continue
        if legal and any(role in sel for role in legal):
            continue
        if "overline" in sel:
            heads.append(sel.splitlines()[-1].strip()[:60])
            first_head = first_head or _loc_at(ctx.css_own, pos)
            continue
        stray.append(sel.splitlines()[-1].strip()[:60])
        first = first or _loc_at(ctx.css_own, pos)
    if heads:
        caps = _result("overline-caps", "WARN",
                       f"{len(heads)} list group header rule(s) still in capitals: the `overline` role is sentence "
                       "case, 15px/600, no added tracking (design.md Typography): " + "; ".join(heads[:6]), first_head)
    else:
        caps = _result("overline-caps", "PASS", "no list group header is set in capitals")
    if stray:
        allowed = ", ".join(legal) if legal else "none — the spec legalizes no caps role"
        return [_result("uppercase-role", "WARN",
                         f"{len(stray)} rule(s) uppercase text outside the legal caps role "
                         f"({allowed}); chips are sentence case and units are never "
                         "transformed (design.md Typography): " + "; ".join(stray[:6]), first), caps]
    return [_result("uppercase-role", "PASS", "no uppercase text outside the legal caps role"), caps]


def _check_break_all(ctx: _ContractsCtx) -> List[dict]:
    # 27. break-all only on opaque strings — `word-break: break-all` splits a
    #     name mid-word ("Accou|nting"); names want `overflow-wrap: anywhere`.
    #     A path/hash/URL/code selector is the legitimate case.
    stray: List[str] = []
    first = None
    for sel, decls, pos in _rules(ctx.css_own):
        if decls.get("word-break", "").lower() != "break-all":
            continue
        if _BREAK_ALL_OK_RE.search(sel):
            continue
        stray.append(sel.splitlines()[-1].strip()[:60])
        first = first or _loc_at(ctx.css_own, pos)
    if stray:
        return [_result("break-all", "WARN",
                         f"{len(stray)} rule(s) use word-break: break-all on text that is not "
                         "a path, hash or URL; use overflow-wrap: anywhere so names never "
                         "break mid-word: " + "; ".join(stray[:6]), first)]
    return [_result("break-all", "PASS", "break-all only on path/hash/URL/code selectors")]
