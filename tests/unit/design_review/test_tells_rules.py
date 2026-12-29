"""COMP-19 to COMP-23 and TYPE-08: competing filled buttons, a chip on most rows, an eyebrow, and the loading, error and
empty states in words.

The pure half: `evaluate` over hand-built readings, and the state walk's own judgement of what a tab showed. Each rule
fails on its defect, passes on the fixed form and reports what it could not confirm as `unmeasured`. The browser half is
`tests/e2e/design_review_browser/tells_rules.py`.

Run: `<root>/.venv/Scripts/python.exe tests/unit/design_review/test_tells_rules.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

from typing import Optional

from _suite import _h, check  # noqa: E402
from design_review import evaluate as ev
from design_review import measure
from design_review.tells import state_walk
from design_review_support import MISSING, rubric, src_specs
from design_review_support import doc as _doc

NEW = ("TYPE-08", "COMP-19", "COMP-20", "COMP-21", "COMP-22", "COMP-23")
_rules = {r.id: r for r in rubric.rules if r.id in NEW}
check(set(_rules) == set(NEW) and all(r.severity == "P3" and r.owner == "app" for r in _rules.values()),
      f"every new rule starts at the lowest severity -- {sorted(_rules)}")
check("tells" in measure.SECTIONS and "section('tells'" in measure._MEASURE_JS, "the measurement script has a tells section")


def verdict(rule_id: str, *patches: Optional[dict]) -> dict:
    """`rule_id` over the compliant screens, each one's metrics updated by its patch; a None value drops the key."""
    d = _doc("compliant")
    d["screens"] = d["screens"][:max(len(patches), 1)]
    for s, patch in zip(d["screens"], patches):
        for k, v in (patch or {}).items():
            if v is None:
                s["metrics"].pop(k, None)
            else:
                s["metrics"][k] = v
    return next((r for r in ev.evaluate(d, rubric, src_specs)["rules"] if r["id"] == rule_id), MISSING)


def tells(**over: object) -> dict:
    return {"tells": {"views": [{"view": "page", "filled": 1, "unread": 0, "items": []}], "chip_lists": [], "chip_list_count": 0,
                      "heading_labels": [], "heading_label_count": 0, **over}}


for _id in ("COMP-19", "COMP-20", "TYPE-08"):
    check(verdict(_id, {"tells": None})["status"] == "unmeasured", f"{_id}: a run from before the reading existed is unmeasured")
    check("boom" in verdict(_id, {"tells": {"error": "boom"}})["reason"], f"{_id}: a section that threw is unmeasured with its error")


# ---- COMP-19
def view(name: str, filled: int, unread: int = 0) -> dict:
    return {"view": name, "filled": filled, "unread": unread, "items": [{"sel": "button.solid", "label": "Save"}] * filled}


two = verdict("COMP-19", tells(views=[view("page", 3)]))
check(two["status"] == "fail" and two["measured"]["desktop-light-home"] == 2.0, f"COMP-19: three filled buttons are two too many -- {two['measured']}")
check(verdict("COMP-19", tells(views=[view("page", 1), view("div#sheet", 1)]))["status"] == "pass",
      "COMP-19: a dialog's primary over a page with its own primary is not two")
check(verdict("COMP-19", tells(views=[view("page", 1, unread=1)]))["status"] == "unmeasured", "COMP-19: a button whose paint cannot be read may compete, so it is not confirmed")
check(verdict("COMP-19", tells(views=[view("page", 0, unread=1)]))["status"] == "pass", "COMP-19: one unreadable button alone competes with nothing")
check(verdict("COMP-19", tells(views=[view("page", 2, unread=1)]))["status"] == "fail", "COMP-19: two filled buttons are a fact whatever the third is")


# ---- COMP-20
def rows(n: int, chipped: int, busy: bool = False) -> dict:
    return tells(chip_lists=[{"sel": "ul.rows", "rows": n, "chipped": chipped, "busy": busy, "sample": "Done"}], chip_list_count=1)


for n, chipped, want in ((4, 3, "fail"), (4, 2, "pass"), (3, 3, "pass"), (10, 6, "fail"), (10, 5, "pass")):
    check(verdict("COMP-20", rows(n, chipped))["status"] == want, f"COMP-20: {chipped} of {n} rows with a chip is a {want}")
check("no list of 4 rows" in verdict("COMP-20", rows(3, 3))["reason"], "COMP-20: a list under four rows is not judged")
check(verdict("COMP-20", rows(6, 6, busy=True))["status"] == "unmeasured", "COMP-20: the rows of a list still loading are not confirmed")
_cut = rows(6, 1)
_cut["tells"]["chip_list_count"] = 200
check(verdict("COMP-20", _cut)["status"] == "unmeasured", "COMP-20: lists past the reading's cap are not confirmed")


# ---- TYPE-08
def label(via: tuple = (), color: Optional[str] = "#59636e") -> dict:
    return tells(heading_labels=[{"sel": "p.kicker", "text": "This week", "heading": "Plans", "px": 12, "heading_px": 20, "via": list(via), "color": color}], heading_label_count=1)


check(verdict("TYPE-08", label())["status"] == "pass", "TYPE-08: a plain muted label above a heading passes")
for via in ("caps", "tracking"):
    check(verdict("TYPE-08", label((via,)))["status"] == "fail", f"TYPE-08: a label with {via} fails")
_acc = verdict("TYPE-08", label(color=src_specs["light"]["colors.accent"]))
check(_acc["status"] == "fail" and "accent colour" in _acc["evidence"][0]["items"][0]["why"], f"TYPE-08: a label in the spec's accent fails -- {_acc['evidence']}")
check(verdict("TYPE-08", label(color=None))["status"] == "unmeasured", "TYPE-08: ink that cannot be read may be the accent, so it is not confirmed")
check(verdict("TYPE-08", label(("caps",), color=None))["status"] == "fail", "TYPE-08: capitals are a fact whatever the ink is")

# ---- COMP-21 / COMP-22
_shown, _blank = {"reached": True, "shown": True, "text": "Reading runs"}, {"reached": True, "shown": False, "why": "3 line(s) are gone"}
_lost = {"reached": False, "reason": "the app did not open this tab"}
for rid, key, other in (("COMP-21", "loading", "error"), ("COMP-22", "error", "loading")):
    check(verdict(rid, {"states": {key: _shown, other: _blank}})["status"] == "pass", f"{rid}: words in the {key} state pass, whatever the {other} state did")
    bad = verdict(rid, {"states": {key: _blank, other: _shown}})
    check(bad["status"] == "fail" and "3 line(s) are gone" in bad["evidence"][0]["items"][0]["why"], f"{rid}: a view that says nothing fails -- {bad['evidence']}")
    un = verdict(rid, {"states": {key: _lost, other: _shown}})
    check(un["status"] == "unmeasured" and "did not open this tab" in un["reason"], f"{rid}: a state not reached is unmeasured with the reason -- {un['reason']}")
    check(verdict(rid, {"states": None}, {"states": None})["status"] == "unmeasured", f"{rid}: a live run drives no state, so it is unmeasured")
    one = verdict(rid, {"states": {key: _shown, other: _shown}}, {"states": None})
    check(one["status"] == "pass" and "driven on" in one["reason"], f"{rid}: the other legs defer to the one that drove the tab -- {one['reason']}")
    check(verdict(rid, {"states": {key: {"reached": True, "static": True}, other: _shown}})["status"] == "pass", f"{rid}: a view with no data of its own is n/a")


# ---- COMP-23
def empty(total: Optional[int], bare: Optional[list]) -> dict:
    fb = dict(_doc("compliant")["screens"][0]["metrics"]["feedback"], empty_state_count=total)
    fb.pop("empty_states_wordless", None)
    return {"feedback": fb if bare is None else {**fb, "empty_states_wordless": bare}}


check(verdict("COMP-23", empty(1, []))["status"] == "pass", "COMP-23: an empty block in words passes")
check(verdict("COMP-23", empty(1, [{"sel": "div.empty-state", "text": ""}]))["status"] == "fail", "COMP-23: an empty block that is only an icon fails")
check(verdict("COMP-23", empty(0, []), empty(0, []))["status"] == "unmeasured", "COMP-23: a tab that held data everywhere is unmeasured")
check(verdict("COMP-23", empty(0, []), empty(1, []))["status"] == "pass", "COMP-23: the same tab empty on another screen settles it")
check(verdict("COMP-23", empty(1, None))["status"] == "unmeasured", "COMP-23: a run from before the reading existed is unmeasured")

# ---- what the state walk makes of a tab
_ready = {"words": ["Runs", "Backup finished", "# failed"], "said": {"loading": [], "error": ["# failed"]}, "blank": {"loading": None, "error": None}}


def seen(words: list, said: tuple = (), blank: Optional[str] = None) -> dict:
    return {"words": words, "said": {"loading": list(said), "error": list(said)}, "blank": {"loading": blank, "error": blank}}


for state in state_walk.STATES:
    check(state_walk.judge(state, _ready, seen(["Runs", "Reading runs"], ("Reading runs",)), 2, None)["shown"] is True, f"{state}: a line about the state is words")
    check(state_walk.judge(state, _ready, seen(["Runs"]), 2, None)["shown"] is False, f"{state}: rows gone and nothing said is a blank")
    check(state_walk.judge(state, _ready, seen(["Runs", "# failed"], ("# failed",)), 2, None)["shown"] is False, f"{state}: a line the ready view shows too says nothing about the state")
    check(state_walk.judge(state, _ready, seen(_ready["words"]), 2, None) == {"reached": True, "static": True}, f"{state}: nothing lost is a view with no data of its own")
    check(state_walk.judge(state, _ready, seen(["Runs", "Reading"], ("Reading",), "div#hosts"), 2, None)["shown"] is False, f"{state}: a region that declares the state with no word fails beside one that speaks")
    check(state_walk.judge(state, _ready, seen(["Runs"]), 0, None)["reached"] is False, f"{state}: no data read means the state was not reached")
    check(state_walk.judge(state, _ready, None, 2, "tab hidden") == {"reached": False, "reason": "tab hidden"}, f"{state}: a tab that did not open is not reached")
    check(state_walk.judge(state, None, seen(["Runs"]), 2, None)["reached"] is False, f"{state}: with no ready view to compare, nothing is concluded")

_base = "http://127.0.0.1:9/app"
for method, kind, url, want in (("GET", "fetch", "/api/runs?x=1", True), ("GET", "eventsource", "/api/stream", True), ("POST", "fetch", "/api/runs", False),
                                ("GET", "script", "/main.js", False), ("GET", "fetch", "/views/runs.html?v=2", False), ("GET", "document", "/app", False)):
    check(state_walk.is_data_read(method, kind, "http://127.0.0.1:9" + url, _base) is want, f"data read: {method} {kind} {url} is {want}")
check(state_walk.is_data_read("GET", "fetch", "http://127.0.0.1:10/api/runs", _base) is False, "data read: another origin is left alone")

_h.report_and_exit("test_tells_rules")
