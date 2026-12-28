"""Unit tests for design_review's surface-map walk: the `walk` reader, what each entry resolves to, and how the report
lists an entry that opened, failed, was not attempted or is declared not walkable (fleet-config#2765).

The browser half is `tests/design_review_browser/surface_map_walk.py`.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/design_review/test_surface_walk.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import sys

from _suite import _h, check
from design_review import capture, plan, surface_ids, surface_walk
from design_review_support import FIX

ENTRIES = surface_ids.parse_map((FIX / "surface_map.yaml").read_text(encoding="utf-8"))
WALKS = {e["id"]: e.get("walk") for e in ENTRIES}
check(WALKS["home.inner"] == {"from": "home.sheet", "trigger": ["#deeper"]} and WALKS["home.recent"] == {"trigger": ["#fold > summary"]}
      and WALKS["home.orphan"] == {"trigger": ["#gone", "#never"]},
      f"a quoted selector keeps its ` #id`, a comment after it goes, and a list keeps its order -- {WALKS}")
check(surface_walk.parse_walk(["      trigger:", "        - '#a [x=\"1\"]'", '        - "#b \\"c\\""'])
      == {"trigger": ['#a [x="1"]', '#b "c"']}
      and surface_walk.parse_walk(["      none: >-", "        needs: a second", "        person"]) == {"none": "needs: a second person"},
      "block lists, escaped quotes and a folded reason read as YAML does")
check(surface_walk.parse_states("STATES=signed-out, update-pending,Bad Name,\n") == ["signed-out", "update-pending"],
      "a launcher's STATES line gives its valid state names")

BOTH = ["phone", "desktop"]
found = surface_walk.resolve(ENTRIES, [], BOTH)
opening = {e["id"]: e for e in found["open"]}
check(opening["home.inner"]["clicks"] == [".more", "#deeper"] and found["open"][0]["clicks"] == [],
      f"a nested entry clicks through its parent, and shallower ones come first -- {found['open']}")
check(opening["home.side"]["bands"] == ["desktop"] and opening["home.sheet"]["bands"] == BOTH and "home.swipe" not in opening,
      "a window-size state is the desktop leg's alone, anything else tries both, a `none` entry is never planned")
check(found["blocked"] == {"home.ran": {"reason": "STATE_NOT_HELD", "detail": "job-asks-first"}},
      f"a state the instance does not hold blocks the entry -- {found['blocked']}")
check("home.ran" in {e["id"] for e in surface_walk.resolve(ENTRIES, ["job-asks-first"], BOTH)["open"]}, "a held state opens it")
check(surface_walk.resolve(ENTRIES, [], ["phone"])["blocked"]["home.side"]["reason"] == "NO_DEVICE",
      "an entry whose device this run does not have says so")
LOOP = [{"id": "a", "rootless": False, "walk": {"from": "b", "trigger": ["#a"]}}, {"id": "b", "rootless": False, "walk": {"from": "a"}},
        {"id": "c", "rootless": False, "walk": {"from": "zz", "trigger": ["#c"]}}]
check({b["reason"] for b in surface_walk.resolve(LOOP, [], BOTH)["blocked"].values()} == {"BAD_WALK"},
      "a `from` that loops or names no entry is a fault, never an endless walk")
check(plan.map_legs(["desktop", "android", "iphone"]) == {"desktop": "desktop", "phone": "android"}, "one device per band: the first asked for")


def screen(ids: list, kind: str = "step", **extra: object) -> dict:
    return {"id": "s", "status": "ok", "kind": kind, "metrics": {"coverage": {"surface_ids": ids, "open_roots": []}}, **extra}


def report(screens: list, results: dict | None = None, **extra: object) -> dict:
    return surface_ids.report({"screens": screens, "surface_map": {"file": "m.yaml", "entries": ENTRIES, "error": None},
                               **({"map_walk": {"results": results, "error": None}} if results is not None else {}), **extra})


FAILED = {"home.orphan": {"status": "failed", "reason": "TRIGGER_NOT_FOUND", "detail": "#gone"},
          "home.ran": {"status": "blocked", "reason": "STATE_NOT_HELD", "detail": "job-asks-first"}}
SHELL = [screen(["home.tab"]), screen(["home.orphan"], kind="dialog")]
rep = report(SHELL, FAILED, e2e={})
check([f["id"] for f in rep["failed"]] == ["home.orphan"] and "home.orphan" not in rep["never_walked"],
      "a dialog the walk forced open does not hide that its declared trigger failed")
check(rep["why_not"] == {"home.ran": "STATE_NOT_HELD: job-asks-first"} and "home.sheet" in rep["never_walked"],
      f"a blocked entry carries its state; one never attempted is listed bare -- {rep['why_not']}")
check(not {"home.swipe"} & ({f["id"] for f in rep["failed"]} | set(rep["never_walked"]))
      and rep["not_walkable"][0]["reason"] == "a swipe draws nothing of its own"
      and report([screen(["home.swipe", "home.tab"])])["walked"] == 1, "a `none` entry is neither a fault nor counted as walked")
codes = {s["id"]: s["detail"] for s in surface_ids.summaries(rep)}
check("home.orphan (TRIGGER_NOT_FOUND)" in codes["SURF-03"] and "SURF-02" in codes, f"both findings are filed, with ids -- {codes}")
check("SURF-02" not in {s["id"] for s in surface_ids.summaries(report(SHELL, FAILED))},
      "without the e2e captures an unopened entry is listed, never filed: a test may set its state up")
captured = report([*SHELL, screen([], source="e2e", surface="home.orphan")], FAILED, e2e={})
check(captured["failed"] == [], "an entry the app's own suite opened is not a fault")
LINES = ["- [ ] **SURF-02** x", "- [ ] **SURF-03** x"]
ALL = [screen([e["id"] for e in ENTRIES])]
check(surface_ids.carry_statuses(LINES, report(ALL, {}, e2e={})) == {"SURF-02": "pass", "SURF-03": "pass"}
      and surface_ids.carry_statuses(LINES, report(ALL)) == {"SURF-02": "pass", "SURF-03": "unmeasured"},
      "a run with no map walk never clears an earlier failed-to-open finding")

# A map walk that dies keeps the entries it finished; the rest read as not attempted.
run = capture.run_dir_for("map-walk-partial")
target = plan.Target("t", None, "http://127.0.0.1:9")


def _dying_walk(*_a: object, **_k: object) -> dict:
    (run / "map").mkdir()
    (run / "map" / "home.sheet.json").write_text(
        '{"id": "home.sheet", "result": {"status": "opened", "reason": null, "detail": null}, "screens": []}', encoding="utf-8")
    return {"returncode": None, "timed_out": True, "stderr_tail": ""}


real, capture.spawn_walk = capture.spawn_walk, _dying_walk
try:
    partial = {"screens": [screen(["home.tab"])], "interpreter": sys.executable,
               "surface_map": {"file": "m.yaml", "entries": ENTRIES, "error": None}}
    partial["map_walk"] = capture.walk_surface_map(partial, target, run, ["iphone", "desktop"], {}, "", [])
finally:
    capture.spawn_walk = real
out = surface_ids.report(partial)
check(partial["map_walk"]["error"] == "ran out of time" and "home.sheet" not in out["never_walked"] and "home.inner" in out["never_walked"]
      and out["failed"] == [] and any("did not finish" in i for i in surface_ids.report_items(out)),
      f"a map walk killed at its timeout is said to be unfinished, and nothing it never reached is a fault -- {partial['map_walk']}")

_h.report_and_exit("test_surface_walk")
