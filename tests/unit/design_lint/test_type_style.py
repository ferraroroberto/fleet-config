"""Unit tests for design_lint's `type-style` contract: sizes, line heights and weights against the spec's text styles.

Run: `.venv/Scripts/python.exe tests/unit/design_lint/test_type_style.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

from _suite import REPO, _h, check  # noqa: E402

# isort: split
from design_lint.opt_in import STATUS, mark_opt_in  # noqa: E402
from design_lint.spec import parse_spec  # noqa: E402
from design_lint_support import run_contracts  # noqa: E402

SPEC = parse_spec((REPO / "design.md").read_text(encoding="utf-8"))
# One token per role, as an app carries them.
TOKENS = (":root { --lh-body: 1.2941; --lh-sm: 1.3333; --lh-foot: 1.3846; --lh-title3: 1.25; --lh-title2: 1.2727;"
          " --tab: 11px; --tab-size: var(--tab); }\n")


def row(css: str = "a { top: 0; }", **kw) -> dict:
    return run_contracts(css, spec_light=SPEC, **kw)["type-style"]


def fails(what: str, css: str = "a { top: 0; }", **kw) -> None:
    """Assert the row warns, and that it names `what`."""
    got = row(css, **kw)
    check(got["status"] == "WARN" and what in got["detail"], f"type-style: WARN '{what}' for {kw or css!r} -> {got}")


def passes(css: str = "a { top: 0; }", **kw) -> None:
    got = row(css, **kw)
    check(got["status"] == "PASS", f"type-style: PASS for {kw or css!r} -> {got}")


# ---- each defect fails
fails("= 11px is not a size", TOKENS + ".meta { font-size: var(--tab-size); line-height: var(--lh-sm); }")
fails("`0.875em` is not a size", ".meta { font-size: 0.875em; }")
fails("`87.5%` is not a size", ".meta { font-size: 87.5%; }")
fails("i.html:1 font size `11px`", markup='<p style="font-size: 11px">Last run</p>')
fails("s.js:1 font size `11px`", js="el.style.fontSize = '11px';")
fails("s.js:1 font size `11px`", js="el.style.setProperty('font-size', '11px');")
fails("s.js:1 font size `11px`", js="const opts = { fontSize: '11px' };")
fails("s.js:1 font size `11px`", js="const html = `<span style=\"font-size: 11px\">x</span>`;")
fails("cannot be read", js="el.style.fontSize = size + 'px';")
fails("cannot be read", ".a { font-size: var(--nowhere); }")
fails("`1.2941` is typed by hand", ".a { font-size: 1.0625rem; line-height: 1.2941; }")
fails("is typed by hand", ".a { font: 0.9375rem/1.4 system-ui; }")
fails("no line height", ".a { font-size: 1.0625rem; }")
fails("not that of the size's style", TOKENS + ".a { font-size: 1.25rem; line-height: var(--lh-body); }")
fails("weight 700", TOKENS + ".a { font-size: 1.0625rem; line-height: var(--lh-body); font-weight: 700; }")
fails("weight 700", ".a { font-weight: bold; }")
fails("`13px` is not a size", TOKENS + ".a { font-size: 13px; line-height: var(--lh-foot); }")  # Footnote is mono only
fails("`11px` is not a size", ".a { font: 600 11px system-ui; }")
fails("`93.75%` is not a size", ".card { font-size: 93.75%; }")  # a root step on a root selector only

# ---- each style of the spec, the root text steps and the named exceptions pass
passes(TOKENS + "".join(
    f".{name} {{ font-size: {size}; line-height: var(--{lh}); font-weight: {weight}; }}\n" for name, size, lh, weight in (
        ("title2", "1.375rem", "lh-title2", 700), ("title3", "1.25rem", "lh-title3", 600),
        ("headline", "1.0625rem", "lh-body", 600), ("body", "1.0625rem", "lh-body", 400),
        ("sub", "0.9375rem", "lh-sm", 400), ("caption", "0.75rem", "lh-sm", 600), ("code", "0.8125rem", "lh-foot", 400))))
passes('html { font-size: 100%; } html[data-textsize="small"] { font-size: 93.75%; }'
       ' :root[data-textsize="large"] { font-size: 112.5%; }')
passes("code { font-size: 0.875em; } .icon { font-size: 1.25rem; line-height: 1; } input { font: inherit; }"
       " select { font-size: 1.0625rem; line-height: normal; } .a { font-size: inherit; }")
passes(TOKENS + ".a { font: 600 0.9375rem/var(--lh-sm) system-ui; }")

# ---- left out only where declared
SLIDES = {".fleet.toml": '[design]\nslide_styles = ["s.css"]\n'}
passes(".slide h1 { font-size: 64px; }", files=SLIDES)
fails("is not a size", ".slide h1 { font-size: 64px; }")
fails("slide_styles must be a list", ".a { color: red; }", files={".fleet.toml": '[design]\nslide_styles = "s.css"\n'})
passes(".a { font-size: 64px; } /* type-style-exempt: the projected clock */")
fails("marker without a reason", ".a { font-size: 64px; } /* type-style-exempt: */")

# ---- opt-in: a repo that has not switched it on reads OPT-IN
marked = mark_opt_in([row(".a { font-size: 11px; }")])[0]
check(marked["status"] == STATUS and marked["raised_status"] == "WARN", f"type-style reports OPT-IN until switched on -> {marked}")

_h.report_and_exit("test_type_style")
