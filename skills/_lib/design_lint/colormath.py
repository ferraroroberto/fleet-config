"""Colour maths shared by `design_lint` and `design_review`.

Parsing a spec colour string, compositing it over a background, and scoring
WCAG contrast is needed on both sides of the `design_lint` / `design_review`
boundary: `design_lint/contracts/a11y.py`'s `spec-contrast` check (a static
lens over `design.md` alone) and `design_review/mockups.py`'s now-vs-proposed
swatches (rendered review) both want it, and `design_review/evaluate.py`'s
`spec.*` rules are what originated it. `design_review` legitimately depends on
`design_lint` (`rubric.py` already reaches into `design_lint/spec.py` the same
way), but the reverse is a layering inversion: it used to live in
`evaluate.py` and reach back UP into `design_review` via a runtime
`sys.path` insert + call-time import, which meant importing this one function
executed the whole rendered-review package (`design_review/__init__` pulling
in `cli`, `capture`, `fleet`, `report`, ...) just to get colour maths. Living
here, as a stdlib leaf with no dependency on either package, it can be
imported normally (module level, no cycle) from both directions.

stdlib only.
"""
from __future__ import annotations

import colorsys
import re
from typing import Dict, List, Optional, Tuple

AA_NORMAL = 4.5
AA_LARGE = 3.0
TINT_PCT = 16  # the one strength of a tinted fill (design.md `mixes`)

_HEX_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_RGB_RE = re.compile(r"^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([0-9.]+)\s*)?\)$")
_MIX_RE = re.compile(r"^color-mix\(\s*in\s+srgb\s*,\s*var\(--([A-Za-z0-9-]+)\)\s+(\d+(?:\.\d+)?)%\s*,\s*transparent\s*\)$")
_TWO_MIX_RE = re.compile(r"^color-mix\(\s*in\s+srgb\s*,\s*var\(--([A-Za-z0-9-]+)\)\s+(\d+(?:\.\d+)?)%\s*,\s*var\(--([A-Za-z0-9-]+)\)\s*\)$")
_VAR_RE = re.compile(r"^var\(--([A-Za-z0-9-]+)\)$")

RGBA = Tuple[float, float, float, float]


def parse_color(value: str, tokens: Dict[str, str], depth: int = 0) -> Optional[RGBA]:
    """A spec colour string -> (r, g, b, a) in 0..255 / 0..1, or None if unknown.

    Understands hex, `rgb()`/`rgba()`, `transparent`, `var(--name)` (resolved
    through `colors.<name>`), and the spec's own `color-mix(in srgb,
    var(--accent) 16%, transparent)` derivative form.
    """
    if depth > 4 or value is None:
        return None
    v = str(value).strip()
    if v == "transparent":
        return (0.0, 0.0, 0.0, 0.0)
    m = _HEX_RE.match(v)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
    m = _RGB_RE.match(v)
    if m:
        return (float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4) or 1))
    m = _VAR_RE.match(v)
    if m:
        return parse_color(tokens.get(f"colors.{m.group(1)}", ""), tokens, depth + 1)
    m = _MIX_RE.match(v)
    if m:
        base = parse_color(tokens.get(f"colors.{m.group(1)}", ""), tokens, depth + 1)
        if base is None:
            return None
        return (base[0], base[1], base[2], float(m.group(2)) / 100.0)
    m = _TWO_MIX_RE.match(v)
    if m:
        first = parse_color(tokens.get(f"colors.{m.group(1)}", ""), tokens, depth + 1)
        second = parse_color(tokens.get(f"colors.{m.group(3)}", ""), tokens, depth + 1)
        if first is None or second is None:
            return None
        share = float(m.group(2)) / 100.0
        return composite((first[0], first[1], first[2], share), second)
    return None


def is_green(c: RGBA) -> bool:
    """Hue 75-170 degrees and HSL saturation >= 0.25 — the success family; `/design-review`'s feedback section applies the same test."""
    h, lightness, s = colorsys.rgb_to_hls(c[0] / 255, c[1] / 255, c[2] / 255)
    return s >= 0.25 and 75 <= h * 360 <= 170 and 0 < lightness < 1


def composite(fg: RGBA, bg: RGBA) -> RGBA:
    a = fg[3]
    return (fg[0] * a + bg[0] * (1 - a), fg[1] * a + bg[1] * (1 - a), fg[2] * a + bg[2] * (1 - a), 1.0)


def luminance(c: RGBA) -> float:
    def f(v: float) -> float:
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def contrast(a: RGBA, b: RGBA) -> float:
    l1, l2 = luminance(a), luminance(b)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def _hex(c: RGBA) -> str:
    return "#" + "".join(f"{int(round(x)):02x}" for x in c[:3])


def spec_pairs(tokens: Dict[str, str]) -> List[Dict[str, object]]:
    """Every `components.<name>` with both `textColor` and `backgroundColor`,
    composited over `colors.card`, with its WCAG ratio and AA threshold.

    `button-disabled` is left out: an inactive component is exempt from WCAG
    1.4.3, and its measured ratio is recorded in the spec instead."""
    card = parse_color(tokens.get("colors.card", "#ffffff"), tokens) or (255.0, 255.0, 255.0, 1.0)
    out: List[Dict[str, object]] = []
    names = sorted({k.split(".")[1] for k in tokens if k.startswith("components.") and k.count(".") >= 2})
    for name in names:
        if name == "button-disabled":
            continue
        fg_raw = tokens.get(f"components.{name}.textColor")
        bg_raw = tokens.get(f"components.{name}.backgroundColor")
        if not fg_raw or not bg_raw:
            continue
        fg = parse_color(fg_raw, tokens)
        bg = parse_color(bg_raw, tokens)
        if fg is None or bg is None:
            out.append({"component": name, "fg": fg_raw, "bg": bg_raw, "ratio": None, "threshold": AA_NORMAL})
            continue
        bg_c = composite(bg, card)
        fg_c = composite(fg, bg_c)
        typo = tokens.get(f"components.{name}.typography", "")
        large = "heading" in typo
        out.append({"component": name, "fg": _hex(fg_c), "bg": _hex(bg_c),
                    "ratio": round(contrast(fg_c, bg_c), 2), "threshold": AA_LARGE if large else AA_NORMAL})
    return out


def role_pairs(roles: Dict[str, str], tokens: Dict[str, str]) -> List[Dict[str, object]]:
    """Every foreground/ground pair the spec's color role table allows, in one theme's `tokens`.

    `roles` is the parsed spec that carries the table (`color-roles.*`). Words need
    AA's text ratio, a glyph or a boundary the graphic one; a ground is composited
    over the card, and `<colour>-tint` is that colour at the tint strength."""
    card = parse_color("var(--card)", tokens) or (255.0, 255.0, 255.0, 1.0)
    out: List[Dict[str, object]] = []
    for key, names in roles.items():
        if not (key.startswith("color-roles.") and key.endswith(".roles")):
            continue
        stem = key.rsplit(".", 1)[0]
        may, on = roles.get(f"{stem}.may", ""), roles.get(f"{stem}.on", "")
        threshold = AA_NORMAL if "text" in may else AA_LARGE
        for fg_name in filter(None, names.split(",")):
            for bg_name in filter(None, on.split(",")):
                raw = (f"color-mix(in srgb, var(--{bg_name[:-5]}) {TINT_PCT}%, transparent)"
                       if bg_name.endswith("-tint") else f"var(--{bg_name})")
                fg, bg = parse_color(f"var(--{fg_name})", tokens), parse_color(raw, tokens)
                ratio = None
                if fg is not None and bg is not None:
                    ground = composite(bg, card)
                    ratio = round(contrast(composite(fg, ground), ground), 2)
                out.append({"component": f"{fg_name} on {bg_name}", "ratio": ratio, "threshold": threshold})
    return out
