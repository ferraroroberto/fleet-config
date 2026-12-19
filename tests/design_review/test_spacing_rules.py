"""LAYOUT-12 and LAYOUT-13 (fleet-config#2576): uneven gaps between stacked siblings, and a wide key/value column.

The pure half: the rules' shape and `evaluate` over hand-built `metrics.spacing` readings, so each defect fails, its
fixed form passes and every geometry the walk could not read is `unmeasured`, never a pass. The browser half (real
fixture pages through the walk) is `tests/design_review_browser/spacing_rules.py`.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/design_review/test_spacing_rules.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

from _suite import _h, check  # noqa: E402
from design_review import evaluate as ev
from design_review import measure
from design_review_support import MISSING, rubric
from design_review_support import doc as _doc
from design_review_support import specs as _specs

r12 = next((r for r in rubric.rules if r.id == "LAYOUT-12"), None)
r13 = next((r for r in rubric.rules if r.id == "LAYOUT-13"), None)
check(r12 is not None and r12.metric == "spacing.stack_gap_violations" and r12.fail_when == "gt" and r12.threshold == 0
      and r12.devices == ["iphone", "android"] and r12.owner == "app" and r12.severity == "P3",
      f"LAYOUT-12: fails over zero on phone legs, at the lowest severity until the fleet run is reviewed -- {r12}")
check(r13 is not None and r13.metric == "spacing.kv_wide_violations" and r13.fail_when == "gt" and r13.threshold == 0
      and r13.devices == ["iphone", "android"] and r13.owner == "app" and r13.severity == "P3",
      f"LAYOUT-13: fails over zero on phone legs, at the lowest severity until the fleet run is reviewed -- {r13}")
check(rubric.params["stack_gap_max"]["token"] == "spacing.lg" and rubric.params["kv_gap_max"]["token"] == "spacing.md",
      "the two gap limits come from the spec's spacing.lg and spacing.md tokens")
check(measure.default_params(stack_gap_max=32, kv_gap_max=12)["stackGapMax"] == 32.0
      and measure.default_params()["kvGapMax"] == 16.0, "the page script receives both limits")
check("spacing" in measure.SECTIONS and "section('spacing'" in measure._MEASURE_JS, "the measurement script has a spacing section")


def spacing(**over: object) -> dict:
    base = {"stack_pairs_read": 4, "stack_gap_bad": [], "stack_gap_bad_count": 0, "stack_scan_truncated": False,
            "kv_lists_read": 1, "kv_wide": [], "kv_wide_count": 0, "kv_unread_lists": 0, "kv_scan_truncated": False}
    base.update(over)
    return base


def verdict(rule_id: str, sp: object, device: str = "iphone", drop: bool = False) -> dict:
    d = _doc("compliant")
    screen = next(s for s in d["screens"] if s["device"] == "iphone")
    screen["device"] = device
    if drop:
        screen["metrics"].pop("spacing", None)
    else:
        screen["metrics"]["spacing"] = sp
    d["screens"] = [screen]
    return next((r for r in ev.evaluate(d, rubric, _specs("compliant"))["rules"] if r["id"] == rule_id), MISSING)


touching = {"sel": "div.card", "after": "p.lead", "gap_px": 0, "kind": "touching", "why": "0px between p.lead and div.card: a text line against a card"}
wide = {"sel": "button.save", "after": "div.card", "gap_px": 28, "kind": "wide", "why": "28px between div.card and button.save with no heading between them (over 24px)"}

# ---- LAYOUT-12
ok = verdict("LAYOUT-12", spacing())
check(ok["status"] == "pass" and not ok["evidence"], f"LAYOUT-12: even gaps pass -- {ok['reason']}")
t = verdict("LAYOUT-12", spacing(stack_gap_bad=[touching], stack_gap_bad_count=1))
check(t["status"] == "fail" and any("0px between p.lead and div.card" in i["why"] for e in t["evidence"] for i in e["items"]),
      f"LAYOUT-12: a text line touching a card fails, naming the pair and the measured gap -- {t['evidence']}")
w = verdict("LAYOUT-12", spacing(stack_gap_bad=[wide], stack_gap_bad_count=1))
check(w["status"] == "fail" and any("28px between div.card and button.save" in i["why"] for e in w["evidence"] for i in e["items"]),
      "LAYOUT-12: a card sitting 28px above the next button fails")
check(verdict("LAYOUT-12", spacing(stack_gap_bad=[wide], stack_gap_bad_count=1, stack_scan_truncated=True))["status"] == "fail",
      "LAYOUT-12: a finding in a truncated scan is still a fact")
none = verdict("LAYOUT-12", spacing(stack_pairs_read=0))
check(none["status"] == "pass" and "no stacked siblings" in none["reason"], f"LAYOUT-12: a screen with no stacked pair is n/a -- {none['reason']}")
cut = verdict("LAYOUT-12", spacing(stack_scan_truncated=True))
check(cut["status"] == "unmeasured" and "container bound" in cut["reason"], f"LAYOUT-12: a scan that stopped at its bound is not confirmed -- {cut['reason']}")
unrec = verdict("LAYOUT-12", {k: v for k, v in spacing().items() if k != "stack_scan_truncated"})
check(unrec["status"] == "unmeasured", "LAYOUT-12: a run that did not record the scan's coverage is not confirmed, never a pass")
check(verdict("LAYOUT-12", None, drop=True)["status"] == "unmeasured", "LAYOUT-12: a screen with no spacing reading is unmeasured")
errored = verdict("LAYOUT-12", {"error": "boom"})
check(errored["status"] == "unmeasured" and "boom" in errored["reason"], f"LAYOUT-12: a spacing section that threw is unmeasured -- {errored['reason']}")
missing_count = verdict("LAYOUT-12", {"stack_pairs_read": 3})
check(missing_count["status"] == "unmeasured", "LAYOUT-12: a reading without its count is unmeasured")
check(verdict("LAYOUT-12", spacing(stack_gap_bad=[wide], stack_gap_bad_count=1), device="desktop")["status"] == "unmeasured",
      "LAYOUT-12: a desktop screen is not read (phone legs only), so it leaves no verdict of its own")

# ---- LAYOUT-13
okk = verdict("LAYOUT-13", spacing())
check(okk["status"] == "pass" and not okk["evidence"], f"LAYOUT-13: a value that starts within the spacing step of its key passes -- {okk['reason']}")
kv = {"sel": "dl.facts", "rows": 3, "min_gap_px": 52, "key": "Last backup", "value": "Today"}
bad = verdict("LAYOUT-13", spacing(kv_wide=[kv], kv_wide_count=1))
check(bad["status"] == "fail" and any("dl.facts" == i["sel"] and i["min_gap_px"] == 52 for e in bad["evidence"] for i in e["items"]),
      f"LAYOUT-13: a value 52px after the longest key fails, naming the list and the distance -- {bad['evidence']}")
no_list = verdict("LAYOUT-13", spacing(kv_lists_read=0))
check(no_list["status"] == "pass" and "no key/value list" in no_list["reason"], f"LAYOUT-13: a screen with no key/value list is n/a -- {no_list['reason']}")
unread = verdict("LAYOUT-13", spacing(kv_unread_lists=1))
check(unread["status"] == "unmeasured" and "could not be measured" in unread["reason"],
      f"LAYOUT-13: a list whose cells' text could not be read is not confirmed, never a pass -- {unread['reason']}")
check(verdict("LAYOUT-13", spacing(kv_wide=[kv], kv_wide_count=1, kv_unread_lists=2))["status"] == "fail",
      "LAYOUT-13: a finding beside an unreadable list is still a fact")
check(verdict("LAYOUT-13", spacing(kv_scan_truncated=True))["status"] == "unmeasured", "LAYOUT-13: a scan that stopped at its bound is not confirmed")
check(verdict("LAYOUT-13", None, drop=True)["status"] == "unmeasured", "LAYOUT-13: a screen with no spacing reading is unmeasured")

_h.report_and_exit("test_spacing_rules")
