"""TYPE-09 and TYPE-10: the pure half, over hand-built `metrics.text` readings. The browser half
(a real page through the walk) is in `tests/e2e/design_review_browser/type_and_overlay_rules.py`.

Run: `<root>/.venv/Scripts/python.exe tests/unit/design_review/test_type_rules.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

from _suite import REPO, _h, check  # noqa: E402
from design_review import evaluate as ev
from design_review.rubric import load_specs
from design_review_support import MISSING, rubric
from design_review_support import doc as _doc

SPECS = load_specs(REPO / "design.md", REPO / "design.dark.md")


def run(px: float, line: object, weight: int, tab: bool = False, control: bool = False) -> dict:
    return {"px": px, "line_px": line, "weight": weight, "tab": tab, "control": control, "count": 1, "sel": "p", "text": "x"}


def verdict(rule_id: str, **text: object) -> dict:
    d = _doc("compliant")
    screen = next(s for s in d["screens"] if s["device"] == "iphone")
    screen["metrics"]["text"] = {k: v for k, v in {**screen["metrics"]["text"], **text}.items() if v is not None}
    d["screens"] = [screen]
    return next((r for r in ev.evaluate(d, rubric, SPECS)["rules"] if r["id"] == rule_id), MISSING)


def status(*runs: dict) -> str:
    return verdict("TYPE-10", ui_styles=list(runs))["status"]


check(verdict("TYPE-09", ui_sizes={"12": 1, "15": 1, "17": 1, "22": 1})["status"] == "pass", "TYPE-09: four sizes pass")
check(verdict("TYPE-09", ui_sizes={"12": 1, "14": 1, "15": 1, "17": 1, "22": 1})["status"] == "fail", "TYPE-09: five sizes fail")
check(verdict("TYPE-09", ui_sizes=None)["status"] == "unmeasured" and verdict("TYPE-10", ui_styles=None)["status"] == "unmeasured",
      "a run from before the readings is unmeasured, never a pass")
check(status(run(22, 28, 700), run(20, 25, 600), run(17, 22, 400), run(17, 22, 600), run(15, 20, 400), run(12, 16, 600)) == "pass",
      "TYPE-10: each style of the spec passes")
check(status(run(16, 20.71, 400), run(14, 18.67, 600)) == "pass", "TYPE-10: an outgoing size keeps its role's line height")
check(status(run(17, 22, 500)) == "pass", "TYPE-10: a row menu item is body at weight 500")
check(status(run(11, 14.67, 600, tab=True)) == "pass" and status(run(11, 14.67, 600)) == "fail",
      "TYPE-10: the tab label's outgoing size counts on a tab only")
check(status(run(15, None, 600, control=True)) == "pass" and status(run(15, None, 600)) == "fail",
      "TYPE-10: `normal` line height passes on a form control only")
check(status(run(13, 18, 400)) == "fail", "TYPE-10: Footnote is code, which is not read, so 13px text matches nothing")
check(status(run(17, 25.5, 400)) == "fail" and status(run(17, 22, 700)) == "fail", "TYPE-10: a wrong line height or weight fails")

_h.report_and_exit("test_type_rules")
