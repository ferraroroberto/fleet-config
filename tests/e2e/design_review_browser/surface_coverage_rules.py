"""Browser leg, part: the Settings gear step, overlay coverage, the fold and surface ids."""
import json
import subprocess

from _suite import REPO, STATE, check, interp, scaffold
from design_review import evaluate as ev
from design_review import plan
from design_review_support import FIX, rubric
from design_review_support import specs as _specs


# settings gear: the walk opens the header gear on every app, with no extra_steps, and measures the Settings pane (#1217)
def _gear_walk(variant: str, review: dict) -> tuple:
    out = STATE / f"fixture-gear-{variant or 'default'}"
    rv = STATE / f"gear-review-{variant or 'default'}.json"
    rv.write_text(json.dumps(review), encoding="utf-8")
    pr = subprocess.run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"),
         "--url", (FIX / "settings_gear.html").as_uri() + (f"?{variant}" if variant else ""),
         "--out", str(out), "--devices", "desktop", "--scaffold", str(scaffold),
         "--review", str(rv), "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    scr = json.loads((out / "screens.json").read_text(encoding="utf-8")) if pr.returncode == 0 else []
    res = ev.evaluate({"screens": scr, "target": "gear-fixture", "wide_views": []}, rubric, _specs("compliant"))
    return {s["id"]: s for s in scr}, next(r for r in res["rules"] if r["id"] == "A11Y-02"), pr.stderr[-300:]

g_ok, g_ok_a11y, g_err = _gear_walk("", {})
g_set = g_ok.get("desktop-light-gear-settings", {})
check(g_set.get("status") == "ok" and g_set.get("kind") == "step"
      and (g_set.get("metrics") or {}).get("a11y", {}).get("text_size_control") is True,
      f"a default walk (no extra_steps) clicks the header gear and measures the Settings pane it opens (#1217) -- {g_set.get('status')} {g_set.get('reason')} {g_err}")
check(g_ok_a11y["status"] == "pass", f"A11Y-02 passes on a fixture whose text-size control sits behind the gear (#1217) -- {g_ok_a11y['status']}: {g_ok_a11y['reason']}")
g_no, g_no_a11y, _ = _gear_walk("nocontrol", {})
check(g_no.get("desktop-light-gear-settings", {}).get("status") == "ok" and g_no_a11y["status"] == "fail",
      f"A11Y-02 fails when the Settings pane the gear opens holds no text-size control, even though the boot stamp is present (#1217) -- {g_no_a11y['status']}: {g_no_a11y['reason']}")
g_zone, g_zone_a11y, _ = _gear_walk("zone", {"no_go": [".danger-zone"]})
g_zs = g_zone.get("desktop-light-gear-settings", {})
check(g_zs.get("status") == "error" and g_zs.get("reason") == "NO_GO" and not g_zs.get("metrics") and g_zone_a11y["status"] == "unmeasured",
      f"a gear inside a declared no_go selector is never clicked; A11Y-02 is unmeasured, never a pass (#1217) -- {g_zs.get('status')} {g_zs.get('reason')} {g_zone_a11y['status']}")
g_none, g_none_a11y, _ = _gear_walk("nogear", {})
g_ns = g_none.get("desktop-light-gear-settings", {})
check(g_ns.get("status") == "absent" and g_ns.get("reason") == "SETTINGS_GEAR_ABSENT" and g_none_a11y["status"] == "unmeasured"
      and "no Settings gear" in g_none_a11y["reason"],
      f"an app with no header gear reports SETTINGS_GEAR_ABSENT as its own state and A11Y-02 unmeasured (#1217) -- {g_ns.get('status')} {g_ns.get('reason')} {g_none_a11y['reason']}")

# overlay coverage: a surface present in the DOM that no walked screen opened is listed, never graded (#1353)
def _overlay_walk(variant: str, review: dict) -> tuple:
    out = STATE / f"fixture-overlay-{variant or 'default'}-{len(review)}"
    rv = STATE / f"overlay-review-{variant or 'default'}-{len(review)}.json"
    rv.write_text(json.dumps(review), encoding="utf-8")
    pr = subprocess.run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"),
         "--url", (FIX / "overlay_coverage.html").as_uri() + (f"?{variant}" if variant else ""),
         "--out", str(out), "--devices", "desktop", "--scaffold", str(scaffold),
         "--review", str(rv), "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    scr = json.loads((out / "screens.json").read_text(encoding="utf-8")) if pr.returncode == 0 else []
    return scr, ev.evaluate({"screens": scr, "target": "overlay-fixture", "wide_views": []}, rubric, _specs("compliant")), pr.stderr[-300:]

_drawer_step = {"extra_steps": [{"tab": "home", "id": "task-drawer", "click": "#openDrawer"}]}
ov_scr, ov_res, ov_err = _overlay_walk("", _drawer_step)
ov_cov = ov_res.get("overlay_coverage") or {}
check(ov_cov.get("not_walked") == ["aside#itemSheet"] and ov_cov.get("not_walked_count") == 1 and ov_cov.get("present") == 3,
      f"of a declared drawer, an auto-walked dialog[id] and an undeclared sheet, only the sheet is not walked (#1353) -- "
      f"{ov_cov} {ov_err}")
_no_cov = [{**s, "metrics": {k: v for k, v in (s.get("metrics") or {}).items() if k != "coverage"} if s.get("metrics") else s.get("metrics")}
           for s in ov_scr]
_no_cov_res = ev.evaluate({"screens": _no_cov, "target": "overlay-fixture", "wide_views": []}, rubric, _specs("compliant"))
check(bool(ov_scr) and [(r["id"], r["status"]) for r in _no_cov_res["rules"]] == [(r["id"], r["status"]) for r in ov_res["rules"]]
      and _no_cov_res["overall"] == ov_res["overall"] and (_no_cov_res.get("overlay_coverage") or {}).get("status") == "unknown",
      f"the same walk scores the same grade with and without the surface listing (#1353) -- {ov_res['overall']} vs {_no_cov_res['overall']}")
_, ov_bare, _ = _overlay_walk("", {})
check((ov_bare.get("overlay_coverage") or {}).get("not_walked") == ["aside#itemSheet", "aside#taskDrawer"],
      f"with no extra_steps entry the drawer is not walked either: the walk opens nothing it was not told to (#1353) -- {ov_bare.get('overlay_coverage')}")
_, ov_more, _ = _overlay_walk("more", _drawer_step)
check((ov_more.get("overlay_coverage") or {}).get("not_walked") == ["aside#itemSheet", "dialog.item-editor", "div#tipPop"],
      f"an id-less <dialog> and a [popover] nothing opens are listed too (#1353) -- {ov_more.get('overlay_coverage')}")

# fold: a popup over a chip far below the fold is covered there too; the walk puts the scroll back (#1155)
fold_dir = STATE / "fixture-fold"
proc_fo = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "fold.html").as_uri(),
     "--out", str(fold_dir), "--devices", "desktop,iphone", "--scaffold", str(scaffold),
     "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
fos = {s["id"]: s for s in json.loads((fold_dir / "screens.json").read_text(encoding="utf-8")) if s["view"] != plan.SETTINGS_GEAR_VIEW} if proc_fo.returncode == 0 else {}
check(len(fos) == 4, f"the fold fixture walks desktop + iphone x 2 themes ({proc_fo.stderr[-300:]})")
for _dev in ("desktop", "iphone"):
    _m = fos.get(f"{_dev}-light-root", {}).get("metrics") or {}
    _t = _m.get("targets", {})
    check(_t.get("covered") == [{"a": "button.opt", "b": "a.chip"}],
          f"TOUCH-02 {_dev}: a popup option over a chip below the fold is covered, decided in view (#1155) -- {_t.get('covered')}")
    check(_t.get("overlaps") == [{"a": "button.hit-target", "b": "button.hit-target"}],
          f"TOUCH-02 {_dev}: touching flow controls below the fold still overlap (#1155) -- {_t.get('overlaps')}")
    check(_m.get("nav", {}).get("pane_header_visible") is True,
          f"TOUCH-02 {_dev}: the scroll that brought the pair into view is put back before the next section (#1155)")

# surface ids: an open overlay root that carries no `data-surface` is listed, one that does is not (#2101)
_, ids_none, _ = _overlay_walk("", _drawer_step)
_, ids_drawer, _ = _overlay_walk("ids", _drawer_step)
_, ids_all, _ = _overlay_walk("allids", _drawer_step)
_roots = lambda res: sorted(r["root"] for r in (res.get("surface_ids") or {}).get("no_id") or [])  # noqa: E731
check(_roots(ids_none) == ["aside#taskDrawer", "dialog#confirmDialog"],
      f"a walk lists each open overlay root with no data-surface (#2101) -- {ids_none.get('surface_ids')}")
check(_roots(ids_drawer) == ["dialog#confirmDialog"],
      f"a root that carries a data-surface id is not listed (#2101) -- {ids_drawer.get('surface_ids')}")
check(ids_all["surface_ids"]["status"] == "measured" and _roots(ids_all) == [],
      f"every open root carrying an id reports an empty list, not an unknown one (#2101) -- {ids_all.get('surface_ids')}")
