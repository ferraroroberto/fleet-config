"""Unit tests for design_lint's `color-role` contract: words and their grounds against the spec's role table.

Run: `.venv/Scripts/python.exe tests/unit/design_lint/test_color_role.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

from _suite import REPO, _h, check  # noqa: E402

# isort: split
from design_lint.opt_in import STATUS, mark_opt_in  # noqa: E402
from design_lint.spec import parse_spec  # noqa: E402
from design_lint_support import run_contracts  # noqa: E402

SPEC, DARK = (parse_spec((REPO / name).read_text(encoding="utf-8")) for name in ("design.md", "design.dark.md"))


def row(css: str, **kw) -> dict:
    return run_contracts(css, spec_light=SPEC, spec_dark=DARK, **kw)["color-role"]


def fails(what: str, css: str, **kw) -> None:
    """Assert the row warns, and that it names `what`."""
    got = row(css, **kw)
    check(got["status"] == "WARN" and what in got["detail"], f"color-role: WARN '{what}' for {css!r} -> {got}")


def passes(css: str, **kw) -> None:
    got = row(css, **kw)
    check(got["status"] == "PASS", f"color-role: PASS for {css!r} -> {got}")


def both(what: str, css: str, role: str) -> None:
    """`css` uses `var(--probe)`: it fails when `--probe` is `role` in the light values, and in the dark ones only."""
    fails(what, f":root {{ --probe: var(--{role}); }} {css}")
    fails(what, f':root {{ --probe: var(--fg); }} :root[data-theme="dark"] {{ --probe: var(--{role}); }} {css}')


# ---- each case of the scope fails, in light and in dark values
for surface in ("line", "line-muted", "accent-border-soft", "card", "bg", "card-off", "neutral-soft", "tile-blue"):
    both("on words", ".a { color: var(--probe); }", surface)
both("as the ground of words", ".a { background: var(--probe); color: var(--card); }", "ink")
both("as the ground of words", ".a { background-color: var(--probe); color: inherit; }", "muted")
for status in ("success", "danger", "attention"):
    both(f"take `{status}-text`", ".a { color: var(--probe); }", status)
for ground in ("neutral-soft", "line", "state-pressed"):
    fails(f"`fg-muted` on `var(--{ground})`", f".a {{ color: var(--muted); background: var(--{ground}); }}")
fails("(dark)", ":root { --input-bg: var(--card-off); } :root[data-theme=\"dark\"] { --input-bg: var(--line-muted); }"
      " .a { color: var(--muted); background: var(--input-bg); }")
fails("as the ground of words", ".a { color: var(--card); background: 0 0 / 8px url(x.png) var(--ink) !important; }")
fails("on words", ":root { --chip-ink: var(--divider, var(--line)); --hair: var(--chip-ink); } .a { color: var(--hair); }")
fails("s.css:1", ".a { -webkit-text-fill-color: var(--line); }")
fails("marker without a reason", ".a { color: var(--line); } /* color-role-exempt: */")

# ---- every pair the table allows passes, words on `color` and a graphic on an icon
for key, names in SPEC.items():
    if not (key.startswith("color-roles.") and key.endswith(".roles")):
        continue
    stem = key[:-len("roles")]
    words_ok = "text" in SPEC[stem + "may"]
    for fg in filter(None, names.split(",")):
        for bg in filter(None, SPEC[stem + "on"].split(",")):
            ground = (f"color-mix(in srgb, var(--{bg[:-5]}) 16%, transparent)" if bg.endswith("-tint")
                      else f"var(--{bg})")
            selector = ".a" if words_ok else ".a-icon"
            passes(f"{selector} {{ color: var(--{fg}); background: {ground}; }}")

# ---- what is not words, or not a use of the role
passes(".dot { background: var(--muted); } .bar { background: var(--accent); } .track { background: var(--line); }")
passes(".a { border: 2px solid var(--card); outline-color: var(--line); } .grid { stroke: var(--line); }")
passes(".status-dot { color: var(--success); } .x svg { color: var(--line); } .b::before { mask: url(a.svg); color: var(--danger); }")
passes(".fav { color: var(--tile-yellow); }", markup='<button class="icon-button fav">x</button>')
passes(".run .run-ok { color: var(--success); }", js="el.className = 'run-icon run-' + outcome;")
passes(".a { color: color-mix(in srgb, var(--danger) 70%, var(--ink)); } .b { color: currentColor; }")
passes(".a:disabled { color: var(--muted); background: var(--neutral-soft); }")
passes(".a { color: var(--line); } /* color-role-exempt: a drawn rule made of dashes */")
fails("`fg-muted` on", ".a:not(:disabled) { color: var(--muted); background: var(--neutral-soft); }")

# ---- opt-in: a repo that has not switched it on reads OPT-IN
marked = mark_opt_in([row(".a { color: var(--line); }")])[0]
check(marked["status"] == STATUS and marked["raised_status"] == "WARN", f"color-role reports OPT-IN until switched on -> {marked}")
_h.report_and_exit("test_color_role")
