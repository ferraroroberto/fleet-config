"""Spec role -> app custom-property mapping (the `tokens` lens).

Owns the alias table that says which `--var` names an app may legitimately use
for each spec role, which roles are optional, and the per-theme drift/missing/
unmapped comparison the LLM half of /design-sync then reasons about.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Tuple

from .css import normalize_value, parse_custom_props
from .files import read_text, rel

# spec role → candidate app custom-property names (without the -- prefix).
ALIASES: Dict[str, List[str]] = {
    "colors.canvas": ["bg", "canvas", "background"],
    "colors.canvas-subtle": ["card-off", "canvas-subtle", "bg-subtle", "surface-subtle"],
    "colors.card": ["card", "surface"],
    "colors.border": ["line", "border"],
    "colors.border-muted": ["line-muted", "border-muted"],
    "colors.fg": ["ink", "fg", "text"],
    "colors.fg-muted": ["muted", "fg-muted", "text-muted"],
    "colors.accent": ["accent", "link", "primary"],
    "colors.accent-fg": ["accent-fg", "on-accent"],
    "colors.accent-soft": ["accent-soft"],
    "colors.accent-border-soft": ["accent-border-soft"],
    "colors.accent-border-strong": ["accent-border-strong"],
    "colors.accent-fill": ["accent-fill"],
    "colors.accent-text": ["accent-text"],
    "colors.success": ["on", "success", "ok"],
    "colors.danger": ["deficit", "danger", "error"],
    "colors.attention": ["attention", "warning"],
    "colors.success-text": ["success-text"],
    "colors.danger-text": ["danger-text"],
    "colors.attention-text": ["attention-text"],
    "colors.control-border": ["control-border"],
    "colors.neutral-soft": ["neutral-soft"],
    "colors.state-hover": ["state-hover"],
    "colors.state-hover-muted": ["state-hover-muted"],
    "colors.state-pressed": ["state-pressed"],
    "colors.state-pressed-muted": ["state-pressed-muted"],
    "colors.state-selected": ["state-selected"],
    "colors.state-selected-muted": ["state-selected-muted"],
    "colors.tile-green": ["tile-green"],
    "colors.tile-blue": ["tile-blue"],
    "colors.tile-purple": ["tile-purple"],
    "colors.tile-orange": ["tile-orange"],
    "colors.tile-yellow": ["tile-yellow"],
    "rounded.sm": ["radius-sm"],
    "rounded.md": ["radius-md"],
    "rounded.lg": ["radius", "radius-lg"],
    "rounded.pill": ["radius-pill"],
    "rounded.nav": ["radius-nav"],
    "rounded.group": ["radius-group"],
    "rounded.code": ["radius-code"],
    "spacing.xs": ["space-xs"],
    "spacing.sm": ["space-sm"],
    "spacing.md": ["space-md"],
    "spacing.lg": ["space-lg"],
    "spacing.xl": ["space-xl"],
    "spacing.gutter": ["gap", "gutter"],
    "typography.heading-xl.fontSize": ["font-heading-xl"],
    "typography.heading-lg.fontSize": ["font-heading-lg"],
    "typography.heading-md.fontSize": ["font-heading-md"],
    "typography.body.fontSize": ["font-body"],
    "typography.body-sm.fontSize": ["font-body-sm"],
    "typography.label.fontSize": ["font-label"],
    "typography.caption.fontSize": ["font-caption"],
    "typography.overline.fontSize": ["font-overline"],
    "components.control.height": ["control-h"],
    "icons.size.inline": ["icon-inline"],
    "icons.size.title": ["icon-title"],
    "icons.size.feature": ["icon-feature"],
}

# tokens whose absence is *not* a finding (optional adoptions)
OPTIONAL_ROLES = {
    "rounded.sm",  # home-automation deliberately dropped it
    "rounded.group", "rounded.code",  # only an app with its own settings group or inline code
    "icons.size.inline", "icons.size.title", "icons.size.feature",
    "colors.tile-green", "colors.tile-blue", "colors.tile-purple",
    "colors.tile-orange", "colors.tile-yellow",
    # accent derivatives — only apps that ship a tint tier define them
    "colors.accent-soft", "colors.accent-border-soft",
    "colors.accent-border-strong",
    # contrast-safe roles — optional until each app adopts them in its own lane
    "colors.accent-fill", "colors.accent-text", "colors.success-text",
    "colors.danger-text", "colors.attention-text", "colors.control-border",
    "colors.neutral-soft",
    # interaction states — the shared tokens.css defines them
    "colors.state-hover", "colors.state-hover-muted", "colors.state-pressed",
    "colors.state-pressed-muted", "colors.state-selected", "colors.state-selected-muted",
    # type roles added with the whole-pixel scale — optional until adopted
    "typography.heading-md.fontSize", "typography.body-sm.fontSize",
    "typography.overline.fontSize",
}


_VAR_REF_RE = re.compile(r"var\(\s*(--[\w-]+)")


def _spec_refs(value: str, spec_name: Dict[str, str]) -> str:
    """`value` with each `var(--x)` renamed to the spec role the app's `--x` maps to.

    A derived token is written against the app's own names — `color-mix(… var(--muted) …)`
    where `--muted` is the app's fg-muted — while the spec writes `var(--fg-muted)`.
    """
    return _VAR_REF_RE.sub(lambda m: "var(" + spec_name.get(m.group(1), m.group(1)), value)


def app_props(root: Path, css_files: List[Path]) -> Tuple[Dict[str, Dict[str, Tuple[str, int]]], str]:
    """Merge custom props across stylesheets; the file with the most wins naming."""
    merged: Dict[str, Dict[str, Tuple[str, int]]] = {"light": {}, "dark": {}}
    main_file, main_count = "", -1
    for path in css_files:
        themes = parse_custom_props(read_text(path), path.name)
        count = len(themes["light"]) + len(themes["dark"])
        if count > main_count:
            main_file, main_count = rel(root, path), count
        for theme in ("light", "dark"):
            for k, v in themes[theme].items():
                merged[theme].setdefault(k, v)
    return merged, main_file


def map_tokens(
    spec_light: Dict[str, str],
    spec_dark: Dict[str, str],
    app: Dict[str, Dict[str, Tuple[str, int]]],
    fname: str,
) -> Dict[str, object]:
    matches: List[dict] = []
    drift: List[dict] = []
    missing: List[dict] = []
    claimed: set = set()
    # role -> the app var carrying it, resolved before any comparison so a derived value
    # can name another role through the app's alias (`_spec_refs`).
    chosen: Dict[str, str] = {}
    for role, candidates in ALIASES.items():
        var = next((f"--{c}" for c in candidates if f"--{c}" in app["light"] or f"--{c}" in app["dark"]), None)
        if var is not None:
            chosen[role] = var
    spec_name = {var: "--" + role.split(".", 1)[1] for role, var in chosen.items()}
    for role, candidates in ALIASES.items():
        spec_vals = {"light": spec_light.get(role), "dark": spec_dark.get(role)}
        # During a rollout the spec names the value it is leaving (`<key>Outgoing`) and an app
        # may carry either. A retired role has only that one.
        outgoing = {"light": spec_light.get(f"{role}Outgoing"), "dark": spec_dark.get(f"{role}Outgoing")}
        retired = spec_vals["light"] is None and spec_vals["dark"] is None
        if retired and outgoing["light"] is None and outgoing["dark"] is None:
            continue
        var = chosen.get(role)
        if var is None:
            if role not in OPTIONAL_ROLES and not retired:
                missing.append({"role": role, "candidates": candidates})
            continue
        claimed.add(var)
        for theme in ("light", "dark"):
            accepted = [v for v in (spec_vals[theme], outgoing[theme]) if v is not None]
            if not accepted:
                continue
            spec_v = accepted[0]
            got = app[theme].get(var)
            if got is None:
                # dark themes inherit theme-invariant structural tokens from
                # :root (radii, spacing) — but a token whose spec value
                # DIFFERS per theme (colors) genuinely needs the dark
                # override, so its absence is a finding.
                if (theme == "dark" and var in app["light"]
                        and normalize_value(spec_vals["light"] or "")
                        == normalize_value(spec_vals["dark"] or "")):
                    continue
                drift.append({"role": role, "var": var, "theme": theme,
                              "app": None, "spec": spec_v, "accepted": accepted,
                              "file": fname, "line": 0, "kind": "missing-theme-value"})
                continue
            app_v, line = got
            if normalize_value(_spec_refs(app_v, spec_name)) not in {normalize_value(v) for v in accepted}:
                drift.append({"role": role, "var": var, "theme": theme,
                              "app": app_v, "spec": spec_v, "accepted": accepted,
                              "file": fname, "line": line, "kind": "value-drift"})
            else:
                matches.append({"role": role, "var": var, "theme": theme})
    unmapped = sorted(
        v for v in set(app["light"]) | set(app["dark"]) if v not in claimed
    )
    return {"matched": matches, "drift": drift, "missing": missing,
            "unmapped": unmapped}
