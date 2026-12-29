"""Every rule of design.md and design.dark.md says who holds it: a design_lint check, or a reviewer.

Run: `.venv/Scripts/python.exe tests/unit/design_lint/test_design_lint_spec_rules.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io

from _suite import REPO, _h, check  # noqa: E402

# isort: split
import design_lint as dl  # noqa: E402
from design_lint.filing import REPORT_ONLY  # noqa: E402
from design_lint_support import run_contracts  # noqa: E402

SPECS = {name: (REPO / name).read_text(encoding="utf-8") for name in ("design.md", "design.dark.md")}
# What a gate can hold: the rows it counts, plus the `vendored` lens.
ENFORCED = {*run_contracts("a { top: 0; }"), "vendored"} - REPORT_ONLY
TESTED = "\n".join(p.read_text(encoding="utf-8") for p in sorted((REPO / "tests" / "unit" / "design_lint").glob("test_*.py"))
                   if p.name != "test_design_lint_spec_rules.py")


def problems(text: str) -> list[str]:
    """What stops a spec text from telling a reader who holds each rule."""
    out = []
    for rule in dl.spec_rules(text):
        if rule.kind == "untagged":
            out.append(f"line {rule.line}: no tag: {rule.text[-80:]}")
        for check_id in rule.checks:
            if check_id not in ENFORCED:
                out.append(f"line {rule.line}: no such check: {check_id}")
            elif f'"{check_id}"' not in TESTED:
                out.append(f"line {rule.line}: check without a test: {check_id}")
    return out


for name, text in SPECS.items():
    found = problems(text)
    check(not found, f"{name}: every rule is tagged with a tested check or `review`: {found[:10]}")
    check(len(dl.spec_rules(text)) > 50, f"{name}: the reader finds the rules")

# The guard itself fails on what it exists to catch, in the body and in the token block.
LIGHT = SPECS["design.md"]
for broken, why in (
    (LIGHT + "\n- **Do** a new thing.\n", "no tag"),
    (LIGHT + "\n- **Do** a new thing. `[review]` And a second one.\n", "no tag"),
    (LIGHT + "\n- **Do** a new thing. `[lint: no-such-check]`\n", "no such check"),
    (LIGHT + "\n- **Do** a new thing. `[lint: spec-contrast]`\n", "no such check"),
    (LIGHT.replace("\ncomponents:\n", "\ncomponents:\n  new-part: { height: 1px }\n", 1), "no tag"),
):
    found = problems(broken)
    check(len(found) == 1 and why in found[0], f"a rule with '{why}' is reported: {found}")

SAMPLE = """---
name: x
rows:   # [lint: row-height-scale]
components:
  card: { a: 1px }   # [review]
---
## Overview
Prose.
## Buttons
- Fill it from a token. `[lint: button-tiers]` Keep the label
  short. `[review]`
- Not tagged yet.
"""
kinds = [(r.section, r.kind, r.text) for r in dl.spec_rules(SAMPLE)]
check(kinds[2:] == [("Buttons", "lint", "- Fill it from a token."), ("Buttons", "review", "Keep the label short."),
                    ("Buttons", "untagged", "- Not tagged yet.")], f"a tag covers the text back to the previous one: {kinds}")
listed = dl.review_checklist(SAMPLE)
check("Keep the label short." in listed and "Not tagged yet." in listed and "card: { a: 1px }" in listed,
      "the checklist holds the review rules and any untagged one")
check("from a token" not in listed and "rows:" not in listed, "a lint rule is not in the checklist")
check(dl.review_checklist(SAMPLE, ["LABEL"]).count("- L") == 1, "--match keeps the rules that name the term")


def checklist(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = dl.main(["checklist", *argv])
    return code, out.getvalue()


code, text = checklist("--spec", str(REPO / "design.md"), "--spec-dark", str(REPO / "design.dark.md"))
check(code == 0 and "# design.md" in text and "# design.dark.md" in text, "checklist prints both theme files")
code, text = checklist("--surface", "web-page", "--spec", str(REPO / "design.web.md"))
check(code == 3 and "read the whole file" in text, "an untagged spec is refused, never an empty checklist")

_h.report_and_exit("test_design_lint_spec_rules")
