"""Unit tests for design_lint's foundation contracts: token values, hardcoded colours, fonts, tile fills, touch panning, browser dialogs, nav tabs and nav fades.

Run: `.venv/Scripts/python.exe tests/unit/design_lint/test_design_lint_foundations.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

from _suite import REPO, _h, check  # noqa: E402

# isort: split
from design_lint.spec import parse_spec  # noqa: E402
from design_lint_support import run_contracts  # noqa: E402

LIGHT = {"colors.danger": "#cf222e", "typography.body.fontSize": "1rem", "typography.label.fontSize": "0.875rem",
         "typography.footnote.fontSize": "0.8125rem", "components.nav-bar.maxTabs": "2"}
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

# font-scale: 13px (Footnote) is a mono size only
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

# shadow-layer: a shadow is a shadow token on a floating layer; a zero-blur line is a border; none is pure black
TOKENS = ":root { --shadow: 0 8px 24px rgba(31,35,40,0.12); --segment-shadow: 0 1px 3px rgba(31,35,40,0.18); }\n"
for css in (".card { box-shadow: 0 2px 8px rgba(31,35,40,0.2); }",
            TOKENS + ".card { box-shadow: var(--shadow); }",
            TOKENS + ".row-menu, .card { box-shadow: var(--shadow); }",
            TOKENS + "body:has(.menu) .card { box-shadow: var(--shadow); }",
            ":root { --shadow: 0 8px 24px rgba(0,0,0,0.4); }",
            ":root { --tabbar-shadow: 0 8px 24px #000; }",
            ".row-menu { box-shadow: var(--shadow, 0 4px 8px rgb(0 0 0 / 30%)); }",
            ".title { text-shadow: 0 1px 2px var(--line); }",
            ".icon { filter: drop-shadow(0 0 3px var(--bg)); }",
            ":root { --lift: 0 2px 6px var(--line); } .menu { box-shadow: var(--lift); }",
            ".menu { box-shadow: var(--from-nowhere); }",
            ".card { box-shadow: 0 0 0 1px var(--line), 0 2px 6px var(--line); }"):
    status("shadow-layer", css, "WARN")
for css in (TOKENS + ".row-menu { box-shadow: var(--shadow); }",
            TOKENS + ".folder-pop, .pg-tip { box-shadow: var(--shadow); }",
            TOKENS + ".segmented { button[aria-pressed=true] { box-shadow: var(--segment-shadow); } }",
            TOKENS + ".switch .slider::before { box-shadow: var(--segment-shadow); }",
            ".card { box-shadow: 0 0 0 2px var(--accent); }",
            ".field { box-shadow: inset 0 0 0 1px var(--control-border); }",
            ":root { --ring: 0 0 0 2px var(--accent); } .x { box-shadow: var(--ring); }",
            TOKENS + ".menu { box-shadow: 0 0 0 1px var(--card), var(--shadow); }",
            ":root { --shadow: 0 1px 3px color-mix(in srgb, black 40%, var(--fg)); }",
            "/* shadow-layer-exempt: the lightbox glyph floats on any photo */\n"
            ".icon { filter: drop-shadow(0 0 3px var(--bg)); }"):
    status("shadow-layer", css, "PASS")
status("shadow-layer", ".card { box-shadow: none; }", "PASS")
# one row per file, naming every stray and a marker with no reason
detail = run_contracts("/* shadow-layer-exempt: */\n.a { box-shadow: 0 1px 2px red; }\n.b { box-shadow: 0 1px 2px red; }",
                       spec_light=LIGHT, spec_dark=DARK)["shadow-layer"]["detail"]
check(all(part in detail for part in (".a {", ".b {", "without a reason")), f"shadow-layer names every stray: {detail}")

# decorative-gradient: two visible colours blending is a finding; a mask, a one-colour fade or a hard-stop pattern is not
for css in (".card { background: linear-gradient(135deg, var(--accent), var(--success)); }",
            ".card { background: linear-gradient(to bottom, var(--card), transparent), var(--bg); "
            "background-image: radial-gradient(circle at top, #d97757, var(--card)); }",
            ":root { --glow: conic-gradient(from 90deg, var(--accent), var(--danger), var(--accent)); }",
            ".card { background: linear-gradient(var(--card), color-mix(in srgb, var(--accent) 16%, var(--card))); }",
            ".card { background: linear-gradient(90deg, var(--accent) 0%, var(--success) 50%, var(--success) 100%); }"):
    status("decorative-gradient", css, "WARN")
for css in (".list { mask-image: linear-gradient(to bottom, #000 80%, transparent); }",
            ".list { -webkit-mask: linear-gradient(to right, var(--ink), var(--accent)); }",
            ".fade { background: linear-gradient(to bottom, transparent, var(--card)); }",
            ".fade { background: linear-gradient(to bottom, var(--bg), var(--accent) 100%); }",
            ".fade { background: linear-gradient(to bottom, transparent 0%, "
            "color-mix(in srgb, var(--bg) 8%, transparent) 25%, var(--bg) 100%); }",
            ".g { background: linear-gradient(var(--tabbar-bg), var(--tabbar-bg)), var(--bg); }",
            ".g { background: linear-gradient(to right, rgb(from var(--accent) r g b / 0.4), var(--accent)); }",
            ".hatch { background: repeating-linear-gradient(45deg, var(--card) 0 4px, var(--danger) 4px 8px); }",
            ".bar { background: linear-gradient(90deg, var(--accent) 50%, var(--success) 50%); }",
            ".mark { background: linear-gradient(90deg, currentColor 50%, transparent 50%); }",
            "/* decorative-gradient-exempt: the sky behind the weather icon carries the hour */\n"
            ".sky { background: linear-gradient(var(--accent), var(--attention)); }"):
    status("decorative-gradient", css, "PASS")
status("decorative-gradient", ".card { background: var(--card); }", "NA")

# tint-mix: a fill is at the spec's tint strength, a hairline may take the accent borders'
SPEC = {**LIGHT, "colors.accent-soft": "color-mix(in srgb, var(--accent) 16%, transparent)",
        "colors.accent-border-soft": "color-mix(in srgb, var(--accent) 24%, transparent)",
        "colors.accent-border-strong": "color-mix(in srgb, var(--accent) 28%, transparent)",
        "mixes.hover-wash": "color-mix(in srgb, var(--fg-muted) 10%, var(--card))"}


def tint(css: str, expected: str, spec: dict = SPEC) -> None:
    got = run_contracts(css, spec_light=spec, spec_dark=DARK)["tint-mix"]
    check(got["status"] == expected, f"tint-mix {expected} for {css!r}: {got}")


for css in (".a { background: color-mix(in srgb, var(--accent) 12%, transparent); }",
            ".a { background: rgb(from var(--accent) r g b / 0.12); }",
            ".a { background-color: rgb(from var(--danger) r g b / 12%); }",
            ".a { background: color-mix(in srgb, var(--card) 88%, var(--accent)); }",
            ".a { background: color-mix(in srgb, var(--success), transparent); }",
            ".a { fill: color-mix(in oklab, currentColor 6%, var(--bg)); }",
            ":root { --success-soft: color-mix(in srgb, var(--success) 20%, transparent); }",
            ".a { background: color-mix(in srgb, var(--accent) var(--heat), transparent); }",
            ".a { background: color-mix(in srgb, var(--accent) 24%, transparent); }",
            ".a { border-color: color-mix(in srgb, var(--accent) 40%, transparent); }",
            ":root { --panel: var(--card); } .a { background: color-mix(in srgb, var(--fg) 5%, var(--panel)); }"):
    tint(css, "WARN")
for css in (".a { background: color-mix(in srgb, var(--accent) 16%, transparent); }",
            ".a { background: rgb(from var(--accent) r g b / 0.16); }",
            ".a { border: 1px solid color-mix(in srgb, var(--accent) 24%, transparent); }",
            ":root { --accent-border-strong: color-mix(in srgb, var(--accent) 28%, transparent); }",
            ".a { background: color-mix(in srgb, var(--muted) 10%, var(--card)); }",
            ".a { background: color-mix(in srgb, var(--card) 80%, transparent); }",
            ".a { background: color-mix(in srgb, var(--accent) 70%, black); }",
            ".a { color: color-mix(in srgb, var(--accent) 60%, transparent); }",
            ".a { background: linear-gradient(color-mix(in srgb, var(--accent) 8%, transparent), transparent); }",
            "/* tint-mix-exempt: the strength is the heat value */\n"
            ".a { background: color-mix(in srgb, var(--accent) 60%, transparent); }"):
    tint(css, "PASS")

# the strength is the spec's: changing it changes what passes
MOVED = {**SPEC, "colors.accent-soft": "color-mix(in srgb, var(--accent) 12%, transparent)"}
tint(".a { background: color-mix(in srgb, var(--accent) 12%, transparent); }", "PASS", MOVED)
tint(".a { background: color-mix(in srgb, var(--accent) 16%, transparent); }", "WARN", MOVED)
tint(".a { background: color-mix(in srgb, var(--accent) 16%, transparent); }", "WARN", LIGHT)

# radius-role: every corner is a token, and the role's own one where the element names it
ROUND = {**SPEC, "rounded.sm": "8px", "rounded.md": "12px", "rounded.lg": "16px", "rounded.pill": "9999px",
         "rounded.group": "20px", "rounded.code": "6px",
         "components.chat-turn.promptRounded": "16px 16px 4px 16px"}


def radius(css: str, expected: str) -> None:
    got = run_contracts(css, spec_light=ROUND, spec_dark=DARK)["radius-role"]
    check(got["status"] == expected, f"radius-role {expected} for {css!r}: {got}")


for css in (".a { border-radius: 10px; }",
            ".a { border-top-left-radius: 6px; }",
            ".a { border-radius: var(--radius-md) 4px; }",
            ".a { border-radius: var(--mine, 10px); }",
            ":root { --mine: 10px; } .a { border-radius: var(--mine); }",
            ".a { border-radius: calc(10px + 2px); }",
            ".a { border-radius: var(--radius) var(--radius) 3px var(--radius); }",
            ".a { border-radius: 16px 16px 4px 16px; }",
            ".chip { border-radius: var(--radius); }",
            "button.chip:hover { border-radius: var(--radius-md); }",
            ".list .card { border-radius: var(--radius-md); }",
            ".card.settings-group { border-radius: var(--radius); }",
            "button, input { border-radius: var(--radius-pill); }",
            "textarea:focus-visible { border-bottom-right-radius: var(--radius-sm); }",
            "/* radius-role-exempt: */\n.a { border-radius: 2px; }"):
    radius(css, "WARN")
for css in (".card { border-radius: var(--radius); } .card { border-radius: var(--radius-lg); }",
            "button, input, select, textarea { border-radius: var(--radius-md); }",
            ".chip { border-radius: var(--radius-pill); }",
            ".card.settings-group { border-radius: var(--radius-group, 20px); }",
            ".code-inline { border-radius: var(--radius-code); }",
            ".a { border-radius: 0; } .b { border-radius: 50%; } .c { border-top-left-radius: inherit; }",
            ".a { border-radius: calc(var(--radius-md) - 3px); }",
            ".a { border-radius: var(--radius-md) / calc(var(--radius-md) + var(--inset)); }",
            ".card { border-radius: 0 0 var(--radius) var(--radius); }",
            ":root { --bubble: var(--radius); } .a { border-radius: var(--bubble) var(--bubble) 4px var(--bubble); }",
            ".menu button { border-radius: var(--radius-sm, 8px); }",
            "input[type=\"checkbox\"] { border-radius: var(--radius-sm); }",
            "button.icon-only { border-radius: var(--radius-sm); }",
            "input::-webkit-slider-thumb { border-radius: var(--radius-pill); }",
            ".card-header { border-radius: var(--radius-md); }",
            "/* radius-role-exempt: a 2px mark inside a 10px slot */\n.a { border-radius: 2px; }"):
    radius(css, "PASS")

# The spec itself, mid-rollout: each changed size passes on the new value and the outgoing one,
# and a third value is reported, by both checks.
SPEC, SPEC_DARK = (parse_spec((REPO / name).read_text(encoding="utf-8")) for name in ("design.md", "design.dark.md"))
for role, new, outgoing, third in (("body", "1.0625rem", "1rem", "1.125rem"), ("body-sm", "0.9375rem", "0.875rem", "0.8rem"),
                                   ("label", "0.9375rem", "0.875rem", "0.8rem"), ("heading-lg", "1.375rem", "1.5rem", "1.75rem"),
                                   ("heading-xl", "2rem", "2rem", "3rem")):
    for value, want in ((new, False), (outgoing, False), (third, True)):
        rows = run_contracts(f':root {{ --font-{role}: {value}; }} .a {{ font-size: {value}; }}',
                             spec_light=SPEC, spec_dark=SPEC_DARK)
        flagged = f"--font-{role} " in rows["token-values"]["detail"]
        check(flagged == want, f"token-values on --font-{role}: {value} -> {rows['token-values']['detail'][:160]}")
        check((rows["font-scale"]["status"] == "WARN") == want, f"font-scale on {role} {value} -> {rows['font-scale']}")
status("font-scale", ".nav-tab span { font-size: 11px; }", "PASS", spec_light=SPEC)  # the tab label's outgoing size
status("font-scale", ".meta { font-size: 11px; }", "WARN", spec_light=SPEC)          # and nowhere else

# the color role table: every pair it allows is measured, and one under its floor is reported
rows = run_contracts("a { top: 0; }", spec_light=SPEC, spec_dark=SPEC_DARK)
check(rows["spec-contrast"]["status"] == "PASS", f"every allowed pair clears its floor -> {rows['spec-contrast']}")
faint = {**SPEC, "colors.fg-muted": "#b0b4ba"}
row = run_contracts("a { top: 0; }", spec_light=faint, spec_dark={})["spec-contrast"]
check(row["status"] == "WARN" and "fg-muted on canvas" in row["detail"], f"a faint role is reported -> {row}")

_h.report_and_exit("test_design_lint_foundations")
