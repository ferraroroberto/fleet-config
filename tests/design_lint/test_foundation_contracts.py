"""Unit tests for design_lint's foundation contracts: token values, hardcoded colours, fonts, tile fills, touch panning, browser dialogs, nav tabs and nav fades.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/design_lint/test_foundation_contracts.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

from _suite import _h, check  # noqa: E402

# isort: split
from design_lint_support import run_contracts  # noqa: E402

LIGHT = {"colors.danger": "#cf222e", "typography.body.fontSize": "1rem", "typography.label.fontSize": "0.875rem",
         "components.code-listing.fontSize": "13px", "components.nav-bar.maxTabs": "2"}
RED = {"colors.danger": "#cf222e"}
DARK = {"colors.danger": "#f85149"}
THEMES = ':root {{ --danger: {light}; }}\n:root[data-theme="dark"] {{ --danger: {dark}; }}\n'


def status(check_id: str, css: str = "a { top: 0; }", want: str = "", **kw) -> None:
    """Assert one row's status, naming the case by its CSS or markup."""
    kw.setdefault("spec_light", LIGHT)
    row = run_contracts(css, spec_dark=DARK, **kw)[check_id]
    check(row["status"] == want, f"{check_id}: {want} for {kw.get('markup') or kw.get('js') or css!r} -> {row}")


# token-values: the spec value in both themes, through an alias, whichever of the role's names holds it
status("token-values", THEMES.format(light="#CF222E", dark="#f85149"), "PASS", spec_light=RED)
status("token-values", THEMES.format(light="#ff0000", dark="#f85149"), "WARN", spec_light=RED)
status("token-values", ":root { --danger: #cf222e; }", "WARN", spec_light=RED)  # the dark theme inherits the light red
status("token-values", ":root { --other: 1px; }", "WARN", spec_light=RED)  # no property for a required role
status("token-values", THEMES.format(light="#cf222e", dark="#f85149") + ":root { --deficit: var(--danger); }", "PASS", spec_light=RED)

# hardcoded-color: a literal is a finding, a token definition, a derived value or a shadow is not
status("hardcoded-color", ".a { color: #fff; }", "WARN")
status("hardcoded-color", ".a { background: rgba(0, 0, 0, 0.5) }", "WARN")
status("hardcoded-color", ":root { --x: #fff; }", "PASS")
status("hardcoded-color", ".a { background: rgb(from var(--x) r g b / 0.2); box-shadow: 0 1px 2px rgba(0,0,0,.2); }", "PASS")

# font-scale: 13px is the mono listing's size only
status("font-scale", ".a { font-size: 11px; }", "WARN")
status("font-scale", ".a { font-size: 0.78rem; }", "WARN")
status("font-scale", ".a { font-size: 13px; }", "WARN")
status("font-scale", ".a { font-size: 13px; font-family: var(--mono); }", "PASS")
status("font-scale", ".a { font-size: 14px; } .b { font-size: 0.875em; } .c { font-size: var(--font-body); }", "PASS")

# font-stack
status("font-stack", '@font-face { font-family: "Patrick Hand"; src: url(x.woff2); }', "WARN")
status("font-stack", ".a { font-family: Roboto, sans-serif; }", "WARN")
status("font-stack", markup='<link href="https://fonts.googleapis.com/css2?family=Inter">', want="WARN")
status("font-stack", ".a { font-family: system-ui, sans-serif; } pre { font-family: ui-monospace, monospace; }", "PASS")

# tile-fill-scope
status("tile-fill-scope", ".icon-tile.green { background: var(--tile-green); }", "PASS")
status("tile-fill-scope", ".badge { background: var(--tile-green); }", "WARN")
status("tile-fill-scope", ".badge { background: var(--tile-bg); }", "NA")  # an app's own token of a like name

# touch-action
status("touch-action", "body { touch-action: manipulation; }", "PASS", markup="<body></body>", html_name="index.html")
status("touch-action", markup="<body></body>", html_name="index.html", want="WARN")

# browser-dialog: the page's own function of that name and a library's code are not browser dialogs
status("browser-dialog", js="if (confirm('Delete?')) go();", want="WARN")
status("browser-dialog", js="const a = window.prompt('Name');", want="WARN")
status("browser-dialog", js="import { confirm } from './dialog.js';\nconfirm('Delete?');", want="PASS")
status("browser-dialog", js="async function confirm(t) {}\nsheet.alert('x');", want="PASS")

TAB = '<button class="tab" data-tab="{0}"><svg></svg><span>{1}</span></button>'


def nav(*tabs: tuple[str, str]) -> str:
    return '<nav class="tabs">' + "".join(TAB.format(*t) for t in tabs) + "</nav>"


# nav-tabs: the spec's ceiling, a text label on each, never Settings
for tabs, want in (((("home", "Home"), ("jobs", "Jobs")), "PASS"),
                   ((("a", "A"), ("b", "B"), ("c", "C")), "FAIL"),
                   ((("home", "Home"), ("settings", "More")), "FAIL"),
                   ((("home", ""),), "FAIL")):
    status("nav-tabs", markup=nav(*tabs), html_name="index.html", want=want)
status("nav-tabs", markup="<!-- " + nav(("settings", "Settings")) + " -->", html_name="index.html", want="NA")

# nav-fades: drawing on the vendored layer is a finding, switching it off is not
status("nav-fades", "body::before { background: red; }", "WARN")
status("nav-fades", 'body[data-x="1"]::after { height: 3px; }', "WARN")
status("nav-fades", 'body[data-x="1"]::before { content: none; }', "PASS")
status("nav-fades", "body .card::before { height: 3px; }", "PASS")

_h.report_and_exit("test_foundation_contracts")
