"""Browser leg, part: the rendered tells (COMP-19 to COMP-23, TYPE-08) on real pages, one that fails each, one that passes
and one where it cannot be confirmed. The pure half is `tests/unit/design_review/test_tells_rules.py`.
"""
from __future__ import annotations

import json
import os
import shutil
import sys

from _suite import REPO, STATE, _walk_failure, _walk_run, check, interp, scaffold
from design_review import evaluate as ev
from design_review_support import FIX, rubric, src_specs

PAGE_RULES = ("COMP-19", "COMP-20", "TYPE-08")
STATE_RULES = ("COMP-21", "COMP-22", "COMP-23")


def _verdicts(screens: list) -> dict:
    return {r["id"]: r for r in ev.evaluate({"screens": screens, "wide_views": []}, rubric, src_specs)["rules"]}


def _page(name: str) -> list:
    out = STATE / f"tells-{name}"
    proc = _walk_run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "tells" / f"{name}.html").as_uri(),
         "--out", str(out), "--devices", "desktop", "--scaffold", str(scaffold), "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    screens = json.loads((out / "screens.json").read_text(encoding="utf-8")) if proc.returncode == 0 else []
    kept = [s for s in screens if s.get("theme") == "light" and s.get("status") == "ok"]
    why = _walk_failure(kept[0] if kept else None)
    check(why is None, f"tells {name}: the page is walked -- {why} {proc.stderr[-300:]}")
    return kept


_bad = _page("fails")
_v = _verdicts(_bad)
check(all(_v[i]["status"] == "fail" for i in PAGE_RULES), f"the failing page fails all three -- {[(i, _v[i]['status'], _v[i]['reason']) for i in PAGE_RULES]}")
_items = {i: [x for e in _v[i]["evidence"] for x in e["items"]] for i in PAGE_RULES}
check([x["text"] for x in _items["COMP-19"]] == ["Approve", "Allow"], f"COMP-19 names both filled buttons -- {_items['COMP-19']}")
check([(x["sel"], x["why"]) for x in _items["COMP-20"]] == [("ul#busy-list", "3 of 4 rows carry a chip")], f"COMP-20 names the list and the count -- {_items['COMP-20']}")
_eyes = {x["sel"].split(".")[0]: x["why"].split(" at ")[0] for x in _items["TYPE-08"]}
check(_eyes == {"p#eb-caps": "caps", "p#eb-tracking": "tracking", "p#eb-accent": "accent colour"}, f"TYPE-08 names each eyebrow and what makes it one -- {_eyes}")

_ok = _page("passes")
_v = _verdicts(_ok)
check(all(_v[i]["status"] == "pass" for i in PAGE_RULES), f"the clean page passes all three -- {[(i, _v[i]['status'], _v[i]['reason'], _v[i]['evidence']) for i in PAGE_RULES]}")
_views = {s["kind"]: s["metrics"]["tells"]["views"] for s in _ok}
check([v["filled"] for v in _views.get("tab", [])] == [1] and max(v["filled"] for v in _views.get("dialog", [{"filled": 0}])) == 1,
      f"COMP-19: the page keeps one, its dialog has its own one, and they are never two -- {_views}")

_v = _verdicts(_page("unmeasured"))
check(all(_v[i]["status"] == "unmeasured" for i in PAGE_RULES), f"what cannot be read is not confirmed -- {[(i, _v[i]['status'], _v[i]['reason']) for i in PAGE_RULES]}")

# The states, driven on a synthetic instance.
_root = STATE / "tells-app"
_root.mkdir(parents=True, exist_ok=True)
for _f in ("states.html", "states-data.json"):
    shutil.copy(FIX / "tells" / _f, _root / _f)
shutil.copy(FIX / "synthetic_launcher.py", _root / "synthetic_launcher.py")
(_root / ".fleet.toml").write_text('[design.review.synthetic]\ncommand = ["synthetic_launcher.py", "--page=states.html"]\n', encoding="utf-8")
_run = STATE / "tells-states"
_proc = _walk_run(
    [sys.executable, str(REPO / "skills" / "_lib" / "design_review"), "measure", str(_root), "--synthetic", "--devices", "desktop",
     "--python", str(interp), "--scaffold", str(scaffold), "--run-dir", str(_run)],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, env={**os.environ, "CLAUDE_HOOKS_STATE_DIR": str(STATE)})
_screens = json.loads((_run / "metrics.json").read_text(encoding="utf-8"))["screens"] if _proc.returncode == 0 else []
_tabs = {s["view"]: s for s in _screens if s.get("kind") == "tab"}
check(set(_tabs) == {"good", "silent", "about", "boot"}, f"the states app is walked -- {sorted(_tabs)} {_proc.stderr[-300:]}")


def _view(view: str) -> dict:
    return _verdicts([s for s in _screens if s.get("view") == view])


if len(_tabs) == 4:
    _good, _silent, _about, _boot = (_view(v) for v in ("good", "silent", "about", "boot"))
    check([_good[i]["status"] for i in STATE_RULES] == ["pass"] * 3, f"a view that says what it reads, why it failed and what is empty passes -- {[(i, _good[i]['reason']) for i in STATE_RULES]}")
    check([_silent[i]["status"] for i in STATE_RULES] == ["fail"] * 3, f"a view with no loading line, no failure line and an icon for an empty state fails -- {[(i, _silent[i]['status'], _silent[i]['reason']) for i in STATE_RULES]}")
    check([_about[i]["status"] for i in STATE_RULES[:2]] == ["pass"] * 2 and "no data of its own" in _about["COMP-21"]["reason"],
          f"a view that reads no data is not applicable -- {_about['COMP-21']['reason']}")
    check([_boot[i]["status"] for i in STATE_RULES] == ["unmeasured"] * 3 and "not reached" in _boot["COMP-21"]["reason"],
          f"a tab the app does not show without its reads is not confirmed, never passed -- {[(i, _boot[i]['status'], _boot[i]['reason']) for i in STATE_RULES]}")
