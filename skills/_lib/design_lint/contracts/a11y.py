"""Accessibility + reading-comfort contracts.

Keyboard focus, reduced motion, the desktop measure, and the effective
touch-target floor — the checks that are about reaching and perceiving the UI
rather than about any one component.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import List

from ..colormath import role_pairs, spec_pairs
from ..css import _BLOCK_RE
from ..selectors import _compounds, _last_selector_line, _split_top_level_commas
from ._ctx import _ContractsCtx, _evidence, _loc_at, _result

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))  # skills/_lib, as design_lint.files does
from fleet_core import wide_views  # noqa: E402

_FOCUS_VISIBLE_RULE_RE = re.compile(
    r"(?P<pre>[^{}]*?)(?P<fv>:focus-visible)(?P<post>[^{}]*)\{(?P<body>[^{}]*)\}")
_TOKENIZED_OUTLINE_RE = re.compile(r"\boutline(?:-color)?\s*:[^;}]*var\(--")
_BARE_FOCUS_VISIBLE = {":focus-visible", "*:focus-visible"}


def _check_focus_visible_ring(ctx: _ContractsCtx) -> List[dict]:
    # 1. tokenized :focus-visible ring. Every :focus-visible rule is weighed,
    # not just the first: a vendored component's scoped
    # `outline: none` sorting ahead of the global ring must not mask it. A
    # bare (global) tokenized rule is preferred as the evidence.
    css_all = ctx.css_all
    rules = list(_FOCUS_VISIBLE_RULE_RE.finditer(css_all))
    if not rules:
        return [_result("focus-visible-ring", "FAIL", "no :focus-visible rule — keyboard focus falls to the browser default (design.md v2 focus contract)")]
    tokenized = [m for m in rules if _TOKENIZED_OUTLINE_RE.search(m.group("body"))]

    def bare(m: re.Match) -> bool:
        selector = re.sub(r"/\*.*?\*/", "", m.group("pre") + m.group("fv") + m.group("post"), flags=re.S)
        return any(s.strip() in _BARE_FOCUS_VISIBLE for s in selector.split(","))

    if tokenized:
        best = next((m for m in tokenized if bare(m)), tokenized[0])
        return [_result("focus-visible-ring", "PASS", "tokenized :focus-visible outline present",
                         _loc_at(css_all, best.start("fv")))]
    return [_result("focus-visible-ring", "WARN", "a :focus-visible rule exists but its outline is not tokenized",
                     _loc_at(css_all, rules[0].start("fv")))]


def _check_reduced_motion(ctx: _ContractsCtx) -> List[dict]:
    # 2. prefers-reduced-motion
    css_all = ctx.css_all
    if re.search(r"@media[^{]*prefers-reduced-motion", css_all):
        return [_result("reduced-motion", "PASS", "prefers-reduced-motion block present",
                         _evidence(css_all, r"@media[^{]*prefers-reduced-motion"))]
    return [_result("reduced-motion", "FAIL", "no prefers-reduced-motion handling (design.md v2 Motion section)")]


# An at-rule's condition (`@media (max-width: 720px)`) is a breakpoint, never a declaration.
_AT_PRELUDE_RE = re.compile(r"@(?:media|container|supports)\b[^{;]*")


def _check_desktop_measure(ctx: _ContractsCtx) -> List[dict]:
    # 3. desktop measure (centered 772px column, spec `layout.measure`). Only
    # declarations count: at-rule conditions are blanked, length-preserving so
    # evidence lines stay true. A cap through a custom property set to 772px
    # (`max-width: var(--layout-measure)`) is the measure too.
    decls = _AT_PRELUDE_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), ctx.css_all)
    tokens = sorted(set(re.findall(r"(--[\w-]+)\s*:\s*772px", decls)))
    cap_re = r"max-width:\s*(?:772px" + "".join(rf"|var\(\s*{re.escape(t)}\b" for t in tokens) + ")"
    if re.search(cap_re, decls):
        return [_result("desktop-measure", "PASS", "content measure capped at the fleet 772px",
                         _evidence(decls, cap_re))]
    near_re = r"max-width:\s*(6\d\d|7\d\d|8\d\d)px"
    near = re.search(near_re, decls)
    if near:
        return [_result("desktop-measure", "WARN",
                         f"content capped at {near.group(1)}px — spec is 772px",
                         _evidence(decls, near_re))]
    # Width follows the shape of the view: an app that declares wide views has one
    # full-width layout by design, and CSS cannot say which views are which. Its other views'
    # measure is what `/design-review`'s LAYOUT-06 verifies, so this is a WARN, not a FAIL.
    # A declaration that cannot be read stays a FAIL: unknown is never a pass.
    wide, wide_err = wide_views.load_wide_views(ctx.root)
    if wide_err:
        return [_result("desktop-measure", "FAIL", f"no desktop content cap found — spec: centered max-width 772px; {wide_err}")]
    if wide:
        return [_result("desktop-measure", "WARN",
                         f"no 772px cap in the CSS; wide views declared ({', '.join(wide)}) — the measure of the "
                         "other views is verified by /design-review LAYOUT-06")]
    return [_result("desktop-measure", "FAIL", "no desktop content cap found — spec: centered max-width 772px")]


# An outward inset is a negative literal, or a computed `min(…)` / `calc(…)` that tracks
# --hit-min; a computed value's sign is not evaluated here (the rendered leg owns the
# effective geometry).
_OUTWARD = r"(?:-|min\(|calc\()"
_PSEUDO_CLASS_RE =re.compile(r"\.([A-Za-z0-9_-]+)::?(?:before|after)\b")
_CLASS_ATTR_RE = re.compile(r'class=["\']([^"\']+)["\']')
_INTERACTIVE_COMPOUND_RE = re.compile(
    r"(^|[.#\[])(button|[\w-]*(?:btn|button|close|toggle|action|step|del)(?:[\w-]*)?)\b", re.I)


def _expansion_classes(css_own: str) -> set:
    """Classes that carry an outward-inset ::before/::after hit expansion."""
    classes: set = set()
    for bm in _BLOCK_RE.finditer(css_own):
        sel_line = _last_selector_line(bm.group(1))
        body = bm.group(2)
        if not (re.search(rf"(?<![-\w])inset:\s*{_OUTWARD}", body)
                or (re.search(rf"(?<![-\w])top:\s*{_OUTWARD}", body)
                    and re.search(rf"(?<![-\w])left:\s*{_OUTWARD}", body))):
            continue
        classes.update(_PSEUDO_CLASS_RE.findall(sel_line))
    return classes


def _check_hit_target(ctx: _ContractsCtx) -> List[dict]:
    # 21. effective touch targets — every non-navigation pointer target
    #     presents >= components.hit-target.min (44px) effective (design.md
    #     Touch targets). Static view only: a compact
    #     authored square (explicit sub-min width AND height on an
    #     interactive-looking selector) must pair with an invisible-expansion
    #     pseudo on the same class or a co-applied expansion utility in the
    #     markup. Effective rectangles and non-overlap are rendered facts —
    #     the browser leg proves the geometry.
    #     App-authored surfaces only (`files.is_third_party`):
    #     a bundled library's control chrome is sized by
    #     that library and can't be widened in the app that vendored it.
    css_own, markup_own = ctx.css_own, ctx.markup_own
    min_m = re.match(r"(\d+)px", ctx.spec_light.get("components.hit-target.min", ""))
    if not min_m:
        return [_result("hit-target", "NA", "spec declares no components.hit-target token")]
    min_px = int(min_m.group(1))

    expansion_classes = _expansion_classes(css_own)
    markup_class_sets = [set(mm.group(1).split())
                         for mm in _CLASS_ATTR_RE.finditer(markup_own)]

    flagged: List[str] = []
    n_candidates = 0
    for bm in _BLOCK_RE.finditer(css_own):
        sel_line = _last_selector_line(bm.group(1))
        if sel_line.startswith("@") or "nav" in sel_line.lower():
            continue
        body = bm.group(2)
        for sel in _split_top_level_commas(sel_line):
            comps = _compounds(sel)
            if not comps or "::" in comps[-1]:
                continue
            if not _INTERACTIVE_COMPOUND_RE.search(comps[-1]):
                continue
            w_m = re.search(r"(?<![-\w])width:\s*(\d+)px", body)
            h_m = re.search(r"(?<![-\w])height:\s*(\d+)px", body)
            if not (w_m and h_m):
                continue
            n_candidates += 1
            if int(w_m.group(1)) >= min_px and int(h_m.group(1)) >= min_px:
                continue
            # mitigation: min-* floor in the same body
            minw = re.search(r"min-width:\s*(\d+)px", body)
            minh = re.search(r"min-height:\s*(\d+)px", body)
            if minw and minh and int(minw.group(1)) >= min_px and int(minh.group(1)) >= min_px:
                continue
            own_classes = set(re.findall(r"\.([A-Za-z0-9_-]+)", comps[-1]))
            # mitigation: expansion pseudo on one of the control's own classes
            if own_classes & expansion_classes:
                continue
            # mitigation: expansion utility co-applied in the markup
            if any(cs & own_classes and cs & expansion_classes
                   for cs in markup_class_sets):
                continue
            flagged.append(f"{_loc_at(css_own, bm.start())} {comps[-1]} "
                           f"{w_m.group(1)}x{h_m.group(1)}px")
    if flagged:
        return [_result("hit-target", "WARN",
            f"{len(flagged)} compact control(s) authored below the "
            f"{min_px}px effective floor with no ::before expansion or "
            "co-applied hit-area utility (design.md Touch targets): "
            + "; ".join(flagged[:6]))]
    if n_candidates:
        return [_result("hit-target", "PASS",
            f"every fixed-size compact control reaches the {min_px}px "
            "effective floor (authored size, min-* floor, or invisible "
            "expansion) — rendered rectangles/overlap need the browser leg")]
    return [_result("hit-target", "NA",
        "no fixed-size compact pointer-target rules found")]


# A control by its own compound: a control element, `role=button`, or a class ending in a control word.
_CONTROL_COMPOUND_RE = re.compile(
    r"^(?:button|select|textarea|summary|input(?!\[type=[\"']?(?:checkbox|radio|range|hidden|file)))(?![\w-])"
    r"|\[role=[\"']?button|\.[\w-]*(?:btn|button|close|toggle)(?![\w-])", re.I)
_CONTROL_TAG_CLASS_RE = re.compile(r"<(?:button|select|textarea|summary)\b[^<>]*?\bclass=[\"']([^\"']+)[\"']", re.I)


def _px(body: str, prop: str) -> int:
    m = re.search(rf"(?<![-\w]){prop}:\s*(\d+)px", body)
    return int(m.group(1)) if m else 0


def _check_hit_target_axis(ctx: _ContractsCtx) -> List[dict]:
    # 21b. the floor on one axis — `min-height`, `min-width` or a single fixed
    #      dimension under components.hit-target.min on a control. A rule that
    #      authors both `width` and `height` is `hit-target`'s, not this one's.
    #      Opt-in (`opt_in.py`): it reads more than the gates already count.
    min_m = re.match(r"(\d+)px", ctx.spec_light.get("components.hit-target.min", ""))
    if not min_m:
        return [_result("hit-target-axis", "NA", "spec declares no components.hit-target token")]
    min_px = int(min_m.group(1))
    expansion = _expansion_classes(ctx.css_own)
    markup_sets = [set(m.group(1).split()) for m in _CLASS_ATTR_RE.finditer(ctx.markup_own)]
    control_classes = {c for m in _CONTROL_TAG_CLASS_RE.finditer(ctx.markup_own) for c in m.group(1).split()}

    rules = []  # (block start, compound, body)
    for bm in _BLOCK_RE.finditer(ctx.css_own):
        sel_line = _last_selector_line(bm.group(1))
        if sel_line.startswith("@") or "nav" in sel_line.lower():
            continue
        for sel in _split_top_level_commas(sel_line):
            comps = _compounds(sel)
            if comps and "::" not in comps[-1]:
                rules.append((bm.start(), sel.strip(), comps[-1], bm.group(2)))
    # A floor the same selector declares elsewhere (a coarse-pointer block) covers that axis.
    floored = {(sel, axis) for _, sel, _, body in rules for axis in ("width", "height")
               if _px(body, f"min-{axis}") >= min_px}

    flagged: List[str] = []
    n_candidates = 0
    for start, sel, compound, body in rules:
        own = set(re.findall(r"\.([A-Za-z0-9_-]+)", compound))
        if not (_CONTROL_COMPOUND_RE.search(compound) or own & control_classes):
            continue
        if _px(body, "width") and _px(body, "height"):
            continue
        sizes = {axis: max(_px(body, axis), _px(body, f"min-{axis}")) for axis in ("width", "height")}
        if not any(sizes.values()):
            continue
        n_candidates += 1
        low = [f"{axis} {px}px" for axis, px in sizes.items()
               if 0 < px < min_px and (sel, axis) not in floored]
        if not low or own & expansion or any(cs & own and cs & expansion for cs in markup_sets):
            continue
        flagged.append(f"{_loc_at(ctx.css_own, start)} {compound} {', '.join(low)}")
    if flagged:
        return [_result("hit-target-axis", "WARN",
            f"{len(flagged)} control(s) with one dimension below the {min_px}px floor and no larger hit area "
            "(design.md Touch targets): " + "; ".join(flagged[:6]))]
    if n_candidates:
        return [_result("hit-target-axis", "PASS",
            f"every control sized on one axis reaches the {min_px}px floor or carries a larger hit area")]
    return [_result("hit-target-axis", "NA", "no control sized on one axis")]


def _check_spec_contrast(ctx: _ContractsCtx) -> List[dict]:
    # 28. the spec's own pairs clear AA — every `components.<name>` with a
    #     textColor and backgroundColor, composited over `card`, per theme,
    #     from the spec alone (this check found accent-on-accent-soft
    #     at 4.13 / 3.79 when first run). The same for every app, so it flags the spec, not
    #     the app. Colour maths lives in `design_lint/colormath.py` (a leaf
    #     module both `design_lint` and `design_review` import normally).
    low: List[str] = []
    measured = 0
    for theme, tokens in (("light", ctx.spec_light), ("dark", ctx.spec_dark or {})):
        for p in spec_pairs(tokens) + role_pairs(ctx.spec_light, tokens) if tokens else []:
            if p["ratio"] is None:
                continue
            measured += 1
            if p["ratio"] < p["threshold"]:
                low.append(f"{theme} {p['component']} {p['ratio']}:1 < {p['threshold']}")
    if not measured:
        return [_result("spec-contrast", "NA", "spec declares no measurable text/background pair")]
    if low:
        return [_result("spec-contrast", "WARN",
                         f"{len(low)} spec component pair(s) below AA — a spec fix "
                         "(fleet-config design.md), not an app one: " + "; ".join(low[:6]))]
    return [_result("spec-contrast", "PASS",
                     f"all {measured} spec text/background pairs clear AA in both themes")]


def _check_rendered_leg(ctx: _ContractsCtx) -> List[dict]:
    # 29. rendered leg adoption — a static PASS proves authored CSS, not the
    #     rendered box: hit-target passed on app-launcher while rendered
    #     heights were 33-39px. The shared rendered-geometry helper
    #     (`tests/e2e/_geometry.py`) is what measures
    #     it. Without it the rendered leg is unmeasured, and says so here
    #     rather than only in the /design-sync prose.
    if not ctx.index_files:
        return [_result("rendered-leg", "NA", "no index.html — no rendered UI to measure")]
    helper = ctx.root / "tests" / "e2e" / "_geometry.py"
    if helper.is_file():
        return [_result("rendered-leg", "PASS",
                         "rendered-geometry helper present (tests/e2e/_geometry.py) — run it; "
                         "static PASS alone is not rendered conformance")]
    return [_result("rendered-leg", "WARN",
                     "rendered leg unmeasured: no tests/e2e/_geometry.py "
                     "(project-scaffolding#157), so effective hit rectangles, overlap and "
                     "overflow are unproven whatever the static checks say")]
