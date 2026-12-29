import json
import os
import shutil
import subprocess
import sys

from _suite import REPO, STATE, _walk_run, check, interp, scaffold
from design_review import surface_ids
from design_review_support import FIX

# The map walk: every surface-map entry is opened by its own `walk` on the synthetic instance, or says why not.
map_root = STATE / "surface-map-app"
(map_root / "docs").mkdir(parents=True, exist_ok=True)
shutil.copy(FIX / "synthetic_launcher.py", map_root / "synthetic_launcher.py")
shutil.copy(FIX / "surface_map.html", map_root / "surface_map.html")
shutil.copy(FIX / "surface_map.yaml", map_root / "docs" / "ux-surfaces.yaml")
(map_root / ".fleet.toml").write_text(
    '[design.review.synthetic]\ncommand = ["synthetic_launcher.py", "--page=surface_map.html"]\nno_go = [".danger-zone"]\n', encoding="utf-8")
map_run = STATE / "surface-map-run"
proc = _walk_run(
    [sys.executable, str(REPO / "skills" / "_lib" / "design_review"), "measure", str(map_root), "--synthetic",
     "--devices", "iphone,desktop", "--python", str(interp), "--scaffold", str(scaffold), "--run-dir", str(map_run)],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    env={**os.environ, "CLAUDE_HOOKS_STATE_DIR": str(STATE)})
doc = json.loads((map_run / "metrics.json").read_text(encoding="utf-8")) if proc.returncode == 0 else {"screens": []}
results = (doc.get("map_walk") or {}).get("results") or {}
got = {i: (r["status"], r["reason"]) for i, r in results.items()}
rep = surface_ids.report(doc)
shots = {(s["surface"], s["device"], s["theme"]) for s in doc["screens"] if s.get("source") == "map"}

check({(i, "iphone", t) for i in ("home.sheet", "home.inner", "home.popover") for t in ("light", "dark")} <= shots,
      f"a trigger and a surface behind it open and are measured in both themes, past a hidden twin of the trigger, and a popover that closes on a resize is measured too -- {got} {proc.stderr[-300:]}")
check(rep["never_walked"] == ["home.ran"], f"a folded section, one already open and a window-size state all open -- {rep['never_walked']} {got}")
check(not any("home.ran" in ((s.get("metrics") or {}).get("coverage") or {}).get("surface_ids", []) for s in doc["screens"])
      and got.get("home.ran") == ("blocked", "STATE_NOT_HELD"),
      f"an entry whose state the instance does not hold is never clicked -- {got.get('home.ran')}")
check({f["id"]: f["reason"] for f in rep["failed"]}
      == {"home.erase": "NO_GO", "home.liar": "SURFACE_NOT_SHOWN", "home.orphan": "TRIGGER_NOT_FOUND"},
      f"an entry that does not open is a fault with its id and reason, a dialog only forced open included -- {rep['failed']}")
check(rep["unmeasured"] == ["home.toast"], f"a surface that closes by itself opened, and is said to be unmeasured -- {got.get('home.toast')}")
check([e["id"] for e in rep["not_walkable"]] == ["home.swipe"] and "home.swipe" not in results,
      f"an entry declared `none` is not walkable with its reason, and is not tried -- {rep['not_walkable']}")

bare = subprocess.run([str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", "http://127.0.0.1:9", "--out",
                       str(STATE / "map-live"), "--map-walk", "x.json"], capture_output=True, text=True, timeout=60)
check(bare.returncode == 2 and "needs --synthetic" in bare.stderr, "the map walk refuses to run against anything but a synthetic instance")
