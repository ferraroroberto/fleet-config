"""Navigation shell + viewport contracts.

The nav contract (hide-under-dialog, viewport anchor, safe-area inset, the
installed-app 100lvh bar anchor, and the load-bearing `nav.tabs`-is-a-`<body>`-
sibling rule), the installable-PWA viewport zoom lock and `viewport-fit=auto`,
and the `black-translucent` status-bar style its top glass is written for.
"""
from __future__ import annotations

import re
from typing import List

from ..css import _BLOCK_RE, strip_comments
from ..files import find_component, read_text, rel
from ..markup import (
    nav_nested_in_app,
    standalone_bar_anchor_present,
    standalone_shell_present,
    status_bar_style,
)
from ..selectors import _split_top_level_commas, selector_group
from ._ctx import _ContractsCtx, _loc_at, _result
from .foundations import in_vendored


def _check_nav_contract(ctx: _ContractsCtx) -> List[dict]:
    # 8. nav contract signals — architecture decides, not provenance. A vendored
    #    copy still needs the installed-app bar anchor, and a hand-carried nav
    #    with the full architecture passes on merit. Provenance is the
    #    `vendored` lens's job.
    css_all = ctx.css_all
    signals = {
        "hide-under-dialog (body:has(dialog[open]))": r"body:has\(dialog\[open\]\)",
        "viewport anchor (100dvh)": r"100dvh",
        "safe-area inset": r"safe-area-inset-bottom",
    }
    missing = [name for name, pat in signals.items()
               if not re.search(pat, css_all)]
    anchor_ok = standalone_bar_anchor_present(css_all)
    old_shell = standalone_shell_present(css_all)
    vendored_root = ctx.vendored_root
    nav_dir = find_component(vendored_root, "nav")
    vendored_nav = nav_dir is not None and (nav_dir / "nav-tabs.css").exists()
    provenance = "vendored" if vendored_nav else "hand-carried"
    # nav-nesting: nav.tabs must be a <body> sibling of main.app, never a
    # descendant (_vendored/nav/README.md) — a structural
    # violation the CSS signals above can't see, so it FAILs on its own
    # regardless of everything else passing.
    if nav_nested_in_app(ctx.index_files):
        return [_result("nav-contract", "FAIL",
                         "nav-nesting: nested-inside-app — <nav class=\"tabs\"> must be a "
                         "direct <body> sibling of <main class=\"app\">, never nested "
                         "inside it (_vendored/nav/README.md; app-launcher#369)")]
    if old_shell:
        return [_result("nav-contract", "WARN",
                         "superseded standalone shell: a fixed-inset .app scroller under "
                         "(display-mode: standalone) — the nav contract keeps the window as "
                         "the scroller and anchors the bar from the top with 100lvh; "
                         "re-vendor _vendored/nav/ and drop the shell")]
    if not missing and anchor_ok:
        return [_result("nav-contract", "PASS",
                         f"nav-nesting: sibling (PASS); nav contract signals + standalone "
                         f"100lvh bar anchor all present ({provenance})")]
    if not anchor_ok:
        missing.append("standalone 100lvh bar anchor (.tabs, bottom: auto)")
    if len(missing) < len(signals) + 1:
        return [_result("nav-contract", "WARN", "nav contract partially present — missing: " + ", ".join(missing))]
    return [_result("nav-contract", "FAIL", "no nav-contract signals — adopt the vendored nav from project-scaffolding")]


def _check_status_bar_style(ctx: _ContractsCtx) -> List[dict]:
    # 11. page head — the vendored nav's top glass is written for the
    #     `black-translucent` status-bar style (design.md nav contract). Any
    #     other value leaves the glass without the viewport it was built for.
    index_files = ctx.index_files
    if not index_files:
        return [_result("status-bar-style", "NA", "no index.html found")]
    default: List[str] = []
    other: List[str] = []
    for p in index_files:
        style = status_bar_style(strip_comments(read_text(p), "html"))
        if style == "black-translucent":
            continue
        (default if style == "default" else other).append(rel(ctx.root, p))
    if default:
        return [_result("status-bar-style", "WARN",
                         "apple-mobile-web-app-status-bar-style is default — the vendored "
                         "nav's top glass is written for \"black-translucent\" "
                         "(design.md nav contract): " + ", ".join(default))]
    if other:
        return [_result("status-bar-style", "WARN",
                         "apple-mobile-web-app-status-bar-style is missing or not "
                         "\"black-translucent\" (design.md nav contract): " + ", ".join(other))]
    return [_result("status-bar-style", "PASS",
                     f"status-bar style \"black-translucent\" on {len(index_files)} index.html")]


def _check_viewport_lock(ctx: _ContractsCtx) -> List[dict]:
    # 10. viewport zoom lock — installable PWAs pin the scale (design.md Layout):
    #     user-scalable=no + maximum-scale=1, plus the `viewport-fit=auto` the
    #     vendored nav's standalone head ships (`cover` makes the viewport run
    #     under the status bar, which the nav's top glass is not written for).
    index_files = ctx.index_files
    if not index_files:
        return [_result("viewport-lock", "NA", "no index.html found")]
    broken: List[str] = []
    wrong_fit: List[str] = []
    for p in index_files:
        text = strip_comments(read_text(p), "html")
        m = re.search(r"<meta[^>]+name=[\"']viewport[\"'][^>]*>", text, re.I)
        tag = m.group(0) if m else ""
        if not m or "user-scalable=no" not in tag or "maximum-scale=1" not in tag:
            broken.append(rel(ctx.root, p))
        elif "viewport-fit=auto" not in tag:
            wrong_fit.append(rel(ctx.root, p))
    if broken:
        return [_result("viewport-lock", "FAIL",
                         "viewport meta lacks the zoom lock (user-scalable=no + "
                         "maximum-scale=1 — design.md Layout, fleet-config#296): "
                         + ", ".join(broken))]
    if wrong_fit:
        return [_result("viewport-lock", "WARN",
                         "zoom lock present but viewport-fit=auto missing — the vendored "
                         "nav ships auto, and cover is the old value (design.md nav "
                         "contract): " + ", ".join(wrong_fit))]
    return [_result("viewport-lock", "PASS",
                     f"zoom lock (user-scalable=no, maximum-scale=1, viewport-fit=auto) on {len(index_files)} index.html")]


_NAV_TABS_RE = re.compile(r"<nav\b[^>]*\bclass=[\"'][^\"']*\btabs\b[^>]*>(.*?)</nav>", re.S | re.I)
_NAV_TAB_RE = re.compile(r"<(button|a)\b([^>]*)>(.*?)</\1>", re.S | re.I)
_DATA_TAB_RE = re.compile(r"\bdata-tab=[\"']([^\"']*)", re.I)


def _check_nav_tabs(ctx: _ContractsCtx) -> List[dict]:
    # The primary nav holds at most `nav-bar.maxTabs` tabs, each with a text
    # label, and Settings is never one of them.
    limit_m = re.fullmatch(r"\d+", ctx.spec_light.get("components.nav-bar.maxTabs", ""))
    navs = [(rel(ctx.root, p), m.group(1)) for p in ctx.index_files
            for m in _NAV_TABS_RE.finditer(strip_comments(read_text(p), "html"))]
    if not navs or not limit_m:
        return [_result("nav-tabs", "NA", "no <nav class=\"tabs\"> in index.html, or the spec sets no maxTabs")]
    limit, problems = int(limit_m.group(0)), []
    for where, inner in navs:
        tabs = _NAV_TAB_RE.findall(inner)
        if len(tabs) > limit:
            problems.append(f"{where} has {len(tabs)} tabs, the ceiling is {limit}")
        for _tag, attrs, body in tabs:
            label = " ".join(re.sub(r"<[^>]+>", " ", body).split())
            key = _DATA_TAB_RE.search(attrs)
            name = key.group(1) if key else label
            if not label:
                problems.append(f"{where} tab {name or '?'} has no text label")
            if "settings" in (label.lower(), name.lower()):
                problems.append(f"{where} makes Settings a tab")
    if problems:
        return [_result("nav-tabs", "FAIL", "primary nav breaks the tab contract (design.md Navigation): "
                         + "; ".join(problems))]
    return [_result("nav-tabs", "PASS", f"at most {limit} labelled tabs, none of them Settings")]


_FADE_OFF_RE = re.compile(r"(?:content|display)\s*:\s*none\s*;?")


def _check_nav_fades(ctx: _ContractsCtx) -> List[dict]:
    # `body::before` and `body::after` are the vendored nav's scroll-edge fades. A rule
    # that only switches one off (a full-screen sheet over the bar) draws nothing.
    css, sites = ctx.css_own, []
    if not css.strip():
        return [_result("nav-fades", "NA", "no CSS found")]
    for m in _BLOCK_RE.finditer(css):
        if in_vendored(ctx, css, m.start(2)) or _FADE_OFF_RE.fullmatch(m.group(2).strip()):
            continue
        if any(re.search(r"(?:^|\s)body(?:[.\[][^\s>+~]*)?::?(?:before|after)$", sel.strip())
               for sel in _split_top_level_commas(selector_group(m.group(1)))):
            sites.append(_loc_at(css, m.start(2)))
    if sites:
        return [_result("nav-fades", "WARN", f"{len(sites)} app rule(s) style body::before or body::after, the "
                         "vendored nav's scroll-edge fades (design.md Navigation): " + "; ".join(sites[:6]))]
    return [_result("nav-fades", "PASS", "the app leaves body::before and body::after to the vendored nav")]
