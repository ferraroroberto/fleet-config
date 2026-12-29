"""chief_ops drain's pure decisions: the auto_drain switch, the ask-when-a-lane-is-free gate and every intake exclusion.

No launcher, no `gh`, no state file. Dispatch and `slots-idle` are in test_drain.py.

Run: `.venv/Scripts/python.exe tests/unit/chief_ops/drain/test_drain_intake.py`  (also invoked by tests/run_acceptance.py)
"""
# test-value-exempt: checks moved out of test_drain.py unchanged, to keep that file clear of the size band
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _suite import _h, _issue, _red, check  # noqa: E402

# isort: split
import chief_plan  # noqa: E402
from chief import switches  # noqa: E402
from chief.drain import drain  # noqa: E402

# The standing perf-review ledger with no work: tables, no checkbox.
_PERF_CLEAN = ("## Phone-load budgets\n\n| Check | Budget | Measured | |\n|---|---|---|---|\n"
               "| Cold launch: ready (ms) | 3000 | 1212 | ✅ |\n\n## Fixes\n\n_Nothing over budget._\n\n"
               "## Run log\n- 2026-10-31 build `3cbaa9c`: 11 pass, 0 over budget")


# ---- the switch ----------------------------------------------------------------

def _switch(reply):
    return switches.settings_switch(reply, drain.SWITCH_KEY, "DRAIN")


check(_switch({"settings": {"auto_drain": True}}) is None, "auto_drain true is on")
check(_switch({"settings": {"auto_drain": False}}) == "DRAIN=off reason=switch-off",
      "auto_drain false is off")
check(_switch({"settings": {"worker_cap": 3}}) == "DRAIN=off reason=setting-missing",
      "a missing auto_drain key reads as off with its own reason")
check((_switch({"settings": {"auto_drain": "yes"}}) or "").startswith(
      "DRAIN=off reason=setting-not-boolean"), "a non-boolean auto_drain is never on")
check(_switch(["not", "a", "dict"]) == "DRAIN=off reason=settings-unreadable",
      "an unreadable settings reply is off")


# ---- ask when a lane is free ---------------------------------------------------------

_ON, _OFF, _MISSING = ({"settings": {"chief_ask_when_lane_free": True}}, {"settings": {"chief_ask_when_lane_free": False}},
                       {"settings": {"worker_cap": 3}})
check([switches.ask_when_lane_free(r) for r in (_ON, _OFF, _MISSING, {"settings": {"chief_ask_when_lane_free": "true"}})]
      == [True, False, False, False], "only a literal true asks; off, missing and a non-boolean do not")
check(switches.ask_when_lane_free(None) is None and switches.ask_when_lane_free({"error": "x"}) is None,
      "a reply with no settings object cannot say, which is not off")
_IDLE = "SLOTS_IDLE=2 reason=no-eligible-rows"
_ASK_OFF = "SLOTS_IDLE=off reason=ask-off"
for line, reply, want in (
    (_IDLE, _OFF, _ASK_OFF), (_IDLE, _MISSING, _ASK_OFF), (_IDLE, _ON, _IDLE), (_IDLE, None, _IDLE),
    ("SLOTS_IDLE=3 reason=all-after-unmet no_lane_blocked=a,b", _OFF, _ASK_OFF),
    ("SLOTS_IDLE=1 reason=dispatchable-rows", _OFF, "SLOTS_IDLE=1 reason=dispatchable-rows"),
    ("SLOTS_IDLE=3 reason=dispatch-stopped", _OFF, "SLOTS_IDLE=3 reason=dispatch-stopped"),
    ("SLOTS_IDLE=unknown reason=cap-unreadable", _OFF, "SLOTS_IDLE=unknown reason=cap-unreadable"),
    ("SLOTS_IDLE=0", _OFF, "SLOTS_IDLE=0"), ("SLOTS_IDLE=0 reason=admission-wait held=2", _OFF, "SLOTS_IDLE=0 reason=admission-wait held=2"),
    ("SLOTS_IDLE=off reason=switch-off", _OFF, "SLOTS_IDLE=off reason=switch-off"), (None, _OFF, None),
):
    check(drain.ask_gate(line, reply) == want, f"ask gate: {line!r} with {reply} reads {want!r} (got {drain.ask_gate(line, reply)!r})")


# ---- intake: each exclusion ------------------------------------------------------

_plan = chief_plan.empty_plan()
chief_plan.add_item(_plan, "app-a#5", "hand-queued", status="merged")
chief_plan.set_lane(_plan, "app-a", "building", item="#6")
_issues = [
    _issue("app-a", 1, title="eligible\nsecond line"),
    _issue("app-a", 2, kind=None),
    _issue("app-a", 3, kind="cleanup-deferred"),
    _issue("app-a", 4, labels=("needs-owner",)),
    _issue("app-a", 5),
    _issue("app-a", 6),
    _issue("app-a", 7),
    _issue("site", 8),
    _issue("app-a", 9, labels=("needs-validation",)),
    _issue("app-a", 10, labels=("audit-meta",)),
    _issue("app-a", 11, kind="perf-review"),
    _issue("app-a", 12, kind="some-new-kind"),
    _issue("app-a", 13, kind="perf-review", findings=_PERF_CLEAN),
    _issue("app-a", 14, findings="## Findings\n\n- [x] fixed\n- [X] also fixed"),
    _issue("app-a", 15, kind="perf-review",
           findings=_PERF_CLEAN.replace("_Nothing over budget._", "- [ ] cold launch over budget")),
]
adds, skips = drain.select_intake(_issues, _plan, {"app-a#7"}, {"site"})
skip_reasons = dict(skips)
check(skip_reasons.get("app-a#13") == "no-open-findings",
      "a perf-review ledger whose Fixes reads 'Nothing over budget' is excluded")
check(skip_reasons.get("app-a#14") == "no-open-findings", "an issue whose findings are all checked is excluded")
check([a["ref"] for a in adds] == ["app-a#1", "app-a#11", "app-a#12", "app-a#15"],
      f"intake adds only the eligible audit issues, in order (got {[a['ref'] for a in adds]})")
check("app-a#2" not in skip_reasons, "an issue with no audit marker is ignored, not reported")
check(skip_reasons.get("app-a#3") == "kind-cleanup-deferred", "cleanup-deferred is excluded")
check(skip_reasons.get("app-a#4") == "label-needs-owner", "needs-owner is excluded")
check(skip_reasons.get("app-a#9") == "label-needs-validation", "needs-validation is excluded")
check(skip_reasons.get("app-a#10") == "label-audit-meta", "the audit-meta ledger is excluded")
check(skip_reasons.get("app-a#5") == "in-plan", "a row already in the plan (any status) is excluded")
check(skip_reasons.get("app-a#6") == "in-plan", "a lane's current item is excluded")
check(skip_reasons.get("app-a#7") == "removed-from-plan", "a ref drain queued before and the chief removed is excluded")
check(skip_reasons.get("site#8") == "auto-ship-off", "an auto_ship = false repo is excluded")
models = {a["ref"]: a["model"] for a in adds}
check(models == {"app-a#1": "sonnet", "app-a#11": "opus", "app-a#12": "sonnet", "app-a#15": "opus"},
      f"model comes from the kind table, defaulting to sonnet (got {models})")
check(adds[0]["title"] == "eligible second line", "a multi-line title is flattened for the plan")
check(drain.no_ship_repos({"site": {"auto_ship": False}, "x": {"auto_ship": True}, "y": {}}) == {"site"},
      "only an explicit auto_ship = false opts a repo out")
check(drain.marker_kind("  \n<!-- audit-managed: kind=stale -->\nbody") == "stale"
      and drain.marker_kind("see <!-- audit-managed: kind=stale -->") is None,
      "the marker counts only on the body's first line")


# ---- intake: a repo's red-main issue (ci-red-main label, no audit marker) ----------------

_red_plan = chief_plan.empty_plan()
chief_plan.add_item(_red_plan, "app-a#35", "already queued")
chief_plan.set_lane(_red_plan, "app-a", "building", item="#36")
_red_issues = [
    _issue("app-a", 30),                                         # an audit row first in fetch order
    _red("app-a", 31),
    _red("app-a", 32, labels=("needs-owner",)),
    _red("app-a", 33, labels=("needs-validation",)),
    _red("app-a", 34, labels=("audit-meta",)),
    _red("app-a", 35),
    _red("app-a", 36),
    _red("app-a", 37),
    _red("site", 38),
    _red("app-a", 39, body="<!-- audit-managed: kind=stale -->\n\n- [ ] a finding"),
]
red_adds, red_skips = drain.select_intake(_red_issues, _red_plan, {"app-a#37"}, {"site"})
red_reasons = dict(red_skips)
check([a["ref"] for a in red_adds] == ["app-a#31", "app-a#39", "app-a#30"],
      f"a ci-red-main issue is queued with no findings list, red-main ahead of audit (got {[a['ref'] for a in red_adds]})")
check({a["ref"]: a["kind"] for a in red_adds}["app-a#39"] == "ci-red",
      "the ci-red-main label decides the kind even over an audit marker")
check(red_adds[0]["model"] == "sonnet", "a ci-red row runs on sonnet")
check(red_reasons.get("app-a#32") == "label-needs-owner", "a ci-red-main issue with needs-owner is excluded")
check(red_reasons.get("app-a#33") == "label-needs-validation", "a ci-red-main issue with needs-validation is excluded")
check(red_reasons.get("app-a#34") == "label-audit-meta", "a ci-red-main issue with the audit-meta label is excluded")
check(red_reasons.get("app-a#35") == "in-plan", "a ci-red-main issue already in the plan is excluded")
check(red_reasons.get("app-a#36") == "in-plan", "a ci-red-main issue a lane holds is excluded")
check(red_reasons.get("app-a#37") == "removed-from-plan", "a ci-red-main issue the chief removed is excluded")
check(red_reasons.get("site#38") == "auto-ship-off", "a ci-red-main issue in an auto_ship = false repo is excluded")

# A red-main row lands ahead of the audit rows drain queued earlier, behind a red-main row already there.
_order = chief_plan.empty_plan()
chief_plan.add_item(_order, "app-a#1", "hand row")
chief_plan.add_item(_order, "app-a#2", "audit row")
chief_plan.add_item(_order, "app-a#3", "audit row")
_ledger_rows = {"app-a#2": {"kind": "stale"}, "app-a#3": {"kind": "stale"}}
drain.apply_adds(_order, [{"ref": "app-b#4", "kind": "ci-red", "model": "sonnet", "title": "red"},
                          {"ref": "app-c#5", "kind": "ci-red", "model": "sonnet", "title": "red"},
                          {"ref": "app-d#6", "kind": "stale", "model": "sonnet", "title": "audit"}], _ledger_rows)
_queue = [f"{r['repo']}{r['ref']}" for r in _order["queue"]]
check(_queue == ["app-a#1", "app-b#4", "app-c#5", "app-a#2", "app-a#3", "app-d#6"],
      f"red-main rows go ahead of queued audit rows, in order; audit adds go last (got {_queue})")

_h.report_and_exit("test_drain_intake")
