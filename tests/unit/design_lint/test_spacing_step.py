"""Unit tests for design_lint's `spacing-step` contract: typed padding, margin and gap against the spec's steps.

Run: `.venv/Scripts/python.exe tests/unit/design_lint/test_spacing_step.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

from _suite import REPO, _h, check  # noqa: E402

# isort: split
from design_lint.opt_in import STATUS, mark_opt_in  # noqa: E402
from design_lint.spec import parse_spec  # noqa: E402
from design_lint_support import run_contracts  # noqa: E402

SPEC = parse_spec((REPO / "design.md").read_text(encoding="utf-8"))


def row(css: str) -> dict:
    return run_contracts(css, spec_light=SPEC)["spacing-step"]


def fails(css: str, what: str) -> None:
    got = row(css)
    check(got["status"] == "WARN" and what in got["detail"], f"spacing-step: WARN '{what}' for {css!r} -> {got}")


def passes(css: str) -> None:
    got = row(css)
    check(got["status"] == "PASS", f"spacing-step: PASS for {css!r} -> {got}")


# ---- each defect fails, by size
fails(".a { padding: 10px; }", "10pxx1")
fails(".a { gap: 6px; }", "6pxx1")
fails(".a { margin: -10px; }", "10pxx1")
fails(".a { width: 1px; margin-left: calc(100% - 10px); }", "10pxx1")
fails(".a { padding-inline-start: 0.625rem; row-gap: 14px; }", "10pxx1, 14pxx1")
fails(".a { padding: var(--x, 10px) 8px; }", "10pxx1")

# ---- one row per file, each value with its count
got = row(".a { padding: 10px 6px; } .b { gap: 10px; }")
check("6pxx1, 10pxx2" in got["detail"] and got["evidence"] == "s.css:1", f"one row names each value and its count -> {got}")

# ---- the steps, zero, a hairline and the spec's component values pass
passes(".a { padding: 4px 8px 12px 16px; margin: 24px 32px; gap: 0; } .b { margin: 0 -1px 0px 1px; }")
passes(".a { margin-top: 0.75rem; gap: var(--space-sm); padding: env(safe-area-inset-top, 0px) auto 5% 2em; }")
passes(".a { width: 10px; --gap: 10px; border: 2px solid red; padding: 8px; }")
passes(".chip { padding: 2px 8px; } .day-row-chip, .chip:hover { padding: 2px 8px; }")
passes(".code-inline { padding: 1px 6px; } .file-chip { padding: 0 5px; } .home-head { padding: 0 14px; }")
passes("details > summary { padding: 0 14px; } .collapse-body { padding: 12px 14px 14px; }")
passes(".toast { padding: 12px 18px; } .segmented { padding: 3px; } .settings-group { margin: 0 20px; }")
passes(".row-menu-item { gap: 10px; margin-bottom: 2px; } .tabs { margin: 21px; }")
passes(".app { padding-bottom: calc(115px + env(safe-area-inset-bottom, 0px)); }")

# ---- a component value off its component fails
fails(".a { padding: 2px 8px; }", "2pxx1")
fails(".chip, .a { padding: 2px; }", "2pxx1")
fails("div:not(.chip) { padding: 2px; }", "2pxx1")
fails(".chipset { padding: 2px; }", "2pxx1")
fails(".file-chip { padding: 2px; }", "2pxx1")

# ---- the exemption covers one line and needs a reason
passes(".a { padding: 10px; /* spacing-step-exempt: the pane is a fixed width */ }")
fails(".a { padding: 10px; /* spacing-step-exempt: */ }", "marker without a reason")
fails(".a {\n  /* spacing-step-exempt: fixed pane */\n  padding: 10px;\n  gap: 6px;\n}", "6pxx1")

# ---- opt-in: a repo that has not switched it on reads OPT-IN
marked = mark_opt_in([row(".a { padding: 10px; }")])[0]
check(marked["status"] == STATUS and marked["raised_status"] == "WARN", f"spacing-step reports OPT-IN -> {marked}")

_h.report_and_exit("test_spacing_step")
