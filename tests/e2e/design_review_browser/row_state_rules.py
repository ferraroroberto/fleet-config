"""Browser leg, part: a row hovered and opened in every list (COMP-24, COMP-25), on a page with one list per case.

A synthetic run opens the rows, a live one only hovers them. The pure half is `tests/unit/design_review/test_row_states.py`.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor

from _suite import REPO, STATE, _walk_run, check, interp, scaffold
from design_review import evaluate as ev
from design_review_support import FIX, rubric, src_specs

_root = STATE / "rows-app"
_root.mkdir(parents=True, exist_ok=True)
shutil.copy(FIX / "tells" / "rows.html", _root / "rows.html")
shutil.copy(FIX / "synthetic_launcher.py", _root / "synthetic_launcher.py")
(_root / ".fleet.toml").write_text('[design.review]\nno_go = ["#guard"]\n[design.review.synthetic]\ncommand = ["synthetic_launcher.py", "--page=rows.html"]\n', encoding="utf-8")


def _measure(name: str, *extra: str) -> list:
    run = STATE / name
    proc = _walk_run([sys.executable, str(REPO / "skills" / "_lib" / "design_review"), "measure", str(_root), "--devices", "desktop",
                      "--python", str(interp), "--scaffold", str(scaffold), "--run-dir", str(run), *extra],
                     capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, env={**os.environ, "CLAUDE_HOOKS_STATE_DIR": str(STATE)})
    screens = json.loads((run / "metrics.json").read_text(encoding="utf-8"))["screens"] if proc.returncode == 0 else []
    check(len([s for s in screens if s.get("kind") == "tab"]) == 6, f"{name}: three tabs walked in two themes -- {[s.get('id') for s in screens]} {proc.stderr[-300:]}")
    return screens


def _states(screens: list, view: str, theme: str) -> dict:
    rows = next((s["metrics"]["rows"] for s in screens if s.get("view") == view and s.get("theme") == theme and s.get("kind") == "tab"), {})
    return {l["sel"].split("#")[-1].split(".")[0]: (l["hover"]["state"], l["open"]["state"]) for l in rows.get("lists") or []} or rows


def _verdict(screens: list, view: str) -> dict:
    kept = [s for s in screens if s.get("view") == view]
    return {r["id"]: r for r in ev.evaluate({"screens": kept, "wide_views": []}, rubric, src_specs)["rules"]}


_page = STATE / "rows-live-page"
_page.mkdir(parents=True, exist_ok=True)
shutil.copy(FIX / "tells" / "rows.html", _page / "rows.html")
with ThreadPoolExecutor(max_workers=2) as _pool:
    _runs = [_pool.submit(_measure, "rows-synthetic", "--synthetic"), _pool.submit(_measure, "rows-live", "--url", (_page / "rows.html").as_uri())]
    _syn, _live = (r.result() for r in _runs)
for theme in ("light", "dark"):
    check(_states(_syn, "good", theme) == {"whole": ("filled", "tinted"), "redrawn": ("filled", "tinted"), "leaves": ("filled", "na"), "covers": ("filled", "na"), "folds": ("filled", "na")},
          f"{theme}: whole-row grey hover and the accent tint pass, a list that redraws included, and a list of facts is not read -- {_states(_syn, 'good', theme)}")
    check(_states(_syn, "bad", theme) == {"no-hover": ("none", "tinted"), "part-hover": ("partial", "tinted"), "blue-hover": ("tinted", "tinted"),
                                          "grey-open": ("filled", "grey"), "plain-open": ("filled", "unmarked")},
          f"{theme}: each way to fail is told apart -- {_states(_syn, 'bad', theme)}")
    check(_states(_syn, "guarded", theme) == {"guard": ("filled", "unread")}, f"{theme}: a no_go row is hovered and never clicked -- {_states(_syn, 'guarded', theme)}")

_want = {"good": ("pass", "pass"), "bad": ("fail", "fail"), "guarded": ("pass", "unmeasured")}
for view, want in _want.items():
    _v = _verdict(_syn, view)
    check((_v["COMP-24"]["status"], _v["COMP-25"]["status"]) == want, f"{view}: {want} -- {_v['COMP-24']['reason']} / {_v['COMP-25']['reason']}")

check(_states(_live, "good", "light").get("whole") == ("filled", "unread"), f"a live run hovers and opens nothing -- {_states(_live, 'good', 'light')}")
_v = _verdict(_live, "good")
check(_v["COMP-24"]["status"] == "pass" and _v["COMP-25"]["status"] == "unmeasured", f"a live run confirms the hover only -- {_v['COMP-25']['reason']}")
