"""Unit tests for the accent-stripe and padded-counter contracts.

Run: `.venv/Scripts/python.exe tests/unit/design_lint/test_design_lint_tells.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

from _suite import _h, check  # noqa: E402

# isort: split
from design_lint_support import run_contracts  # noqa: E402


def status(rule: str, css: str = "a { top: 0; }", want: str = "", **kw) -> None:
    """Assert one row's status, naming the case by its CSS or markup."""
    row = run_contracts(css, **kw)[rule]
    check(row["status"] == want, f"{rule}: {want} for {kw.get('markup') or kw.get('js') or css!r} -> {row}")


def card(body: str, want: str, root: str = "") -> None:
    status("accent-stripe", f"{root} .card {{ border-radius: var(--radius); {body} }}", want)


# accent-stripe: one wide coloured side on a rounded rule, however the colour is named
for body in ("border-left: 3px solid var(--accent);",
             "border-right: 2px solid var(--danger);",
             "border-inline-start: 4px solid var(--tile-purple);",
             "border-inline-end: thick solid #0969da;",
             "border-top: 3px solid orange;",
             "border-left: 0.25rem solid var(--attention-text);",
             "border: 1px solid var(--line); border-left: 3px solid var(--accent);",
             "border: 1px solid var(--accent); border-left-width: 4px;",
             "border: 2px solid var(--line); border-top-color: var(--success);",
             "border-left: solid var(--accent);",
             "border-left: 3px solid color-mix(in srgb, var(--accent) 40%, transparent);",
             "box-shadow: inset 3px 0 0 var(--accent);",
             "box-shadow: var(--shadow), inset 0 2px var(--danger);"):
    card(body, "WARN")
card("border-left: 3px solid var(--stripe);", "WARN", ":root { --stripe: var(--brand); --brand: var(--accent); }")
card("border-left: var(--bar);", "WARN", ":root { --bar: 3px solid var(--accent); }")
card("border-left: 3px solid var(--tone);", "WARN", ".a { --tone: var(--line); } .b { --tone: var(--danger); }")

for body in ("border-left: 3px solid var(--line);",
             "border-left: 3px solid var(--muted);",
             "border-left: 3px solid #d1d9e0;",
             "border-left: 1px solid var(--accent);",
             "border-bottom: 3px solid var(--accent);",
             "border: 2px solid var(--accent);",
             "border-left: 3px solid var(--accent); border-right: 3px solid var(--accent);",
             "border-left: 3px solid transparent;",
             "border-left: 3px solid var(--accent); border-left: none;",
             "box-shadow: inset 0 0 0 2px var(--accent);",
             "box-shadow: inset 3px 0 6px var(--accent);",
             "box-shadow: 3px 0 0 var(--accent);",
             "box-shadow: inset 0 -2px 0 var(--accent);",
             "/* accent-stripe-exempt: the diff gutter */ border-left: 3px solid var(--success);"):
    card(body, "PASS")
# no radius here, and a circle is a spinner
status("accent-stripe", ".a { border-left: 3px solid var(--accent); }", "PASS")
status("accent-stripe", ".a { border-radius: 0; border-left: 3px solid var(--accent); }", "PASS")
status("accent-stripe", ".a { border-radius: 50%; border: 2px solid var(--line); border-top-color: var(--accent); }", "PASS")
status("accent-stripe", ".a { border-radius: 8px; } .a { border-left: 3px solid var(--accent); }", "PASS")
card("/* accent-stripe-exempt: */ border-left: 3px solid var(--accent);", "WARN")

# padded-counter: the CSS counter style, and a text that is only 01-09
for css in ("li::before { content: counter(step, decimal-leading-zero); }",
            "ol { list-style-type: decimal-leading-zero; }"):
    status("padded-counter", css, "WARN")
for markup in ("<h2>01</h2>", '<span class="step-no"> 03 </span>', "<h2><span>01</span> Setup</h2>"):
    status("padded-counter", markup=markup, want="WARN")
for js in ('el.innerHTML = `<div class="num ${tone}">02</div>`;', "badge.textContent = '01';"):
    status("padded-counter", js=js, want="WARN")

status("padded-counter", "li::before { content: counter(line); } .a { content: '09'; }", "PASS")
for markup in ("<span>09:05</span>", "<time>05</time>", "<span>2026-01-05</span>", "<p>01 May</p>",
               "<select><option>05</option></select>", "<span>09</span>:<span>05</span>", "<code>01</code>",
               "<span>10</span>", '<svg><text x="1">04</text></svg>', "<!-- <h2>01</h2> -->",
               "<!-- padded-counter-exempt: a jersey number -->\n<span>07</span>"):
    status("padded-counter", markup=markup, want="PASS")
status("padded-counter", js="const hh = String(h).padStart(2, '0'); // <b>01</b>\n", want="PASS")

_h.report_and_exit("test_design_lint_tells")
