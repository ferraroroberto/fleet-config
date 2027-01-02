"""LAYOUT-12, -13 and -14 through the real walk: each defect in the fixture pages fails, every fixed form beside it passes,
and the walk's reading scores through `evaluate`.

The pure-logic half is `tests/unit/design_review/test_spacing_rules.py`.
"""
import json
import subprocess

from _suite import REPO, STATE, check, interp, scaffold
from design_review import evaluate as ev
from design_review_support import FIX, rubric
from design_review_support import specs as _specs

_out = STATE / "fixture-spacing"
_proc = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "spacing.html").as_uri(),
     "--out", str(_out), "--devices", "iphone", "--scaffold", str(scaffold), "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
_screens = json.loads((_out / "screens.json").read_text(encoding="utf-8")) if _proc.returncode == 0 else []
_home = next((s for s in _screens if s.get("device") == "iphone" and s.get("theme") == "light"), None)
_sp = ((_home or {}).get("metrics") or {}).get("spacing") or {}

check(bool(_sp) and "error" not in _sp, f"the spacing section is read on the phone leg ({_proc.stderr[-300:]}) -- {_sp}")
_by_kind = {i["kind"]: i for i in _sp.get("stack_gap_bad", [])}
check(set(_by_kind) == {"touching", "wide"} and _by_kind["touching"]["gap_px"] == 0 and _by_kind["touching"]["after"].startswith("p")
      and _by_kind["wide"]["gap_px"] == 28 and _by_kind["wide"]["sel"].startswith("button"),
      f"LAYOUT-12: a text line touching the card under it (0px) and a card 28px above the next button are the two, nothing else "
      f"-- even gaps, a padded line or divider row against a box, a gap filled by text, beside an empty box or before a heading or collapsed section, a button pinned by margin-top: auto, a card against a card and a list's touching rows pass -- {_by_kind}")
check(_sp.get("stack_gap_bad_count") == 2 and _sp.get("stack_scan_truncated") is False and _sp.get("stack_pairs_read", 0) >= 6,
      f"LAYOUT-12: the scan covered the page and counted two -- {_sp.get('stack_gap_bad_count')} {_sp.get('stack_pairs_read')}")

_kv = _sp.get("kv_wide", [])
check(len(_kv) == 1 and _kv[0]["sel"].startswith("dl#kv-wide") and _kv[0]["min_gap_px"] >= 50 and _kv[0]["rows"] == 3,
      f"LAYOUT-13: the 140px key column fails, naming the list and the distance from the longest key -- {_kv}")
check(_sp.get("kv_lists_read") == 4 and _sp.get("kv_wide_count") == 1 and _sp.get("kv_unread_lists") == 0 and _sp.get("kv_scan_truncated") is False,
      f"LAYOUT-13: the tight key column, the right-aligned and one-width flush value columns are read and pass (four lists, one fails; a timeline is no list) -- {_sp}")

_verdicts = {r["id"]: r for r in ev.evaluate({"screens": _screens, "wide_views": []}, rubric, _specs("compliant"))["rules"]} if _screens else {}
check(_verdicts.get("LAYOUT-12", {}).get("status") == "fail" and _verdicts.get("LAYOUT-13", {}).get("status") == "fail",
      f"LAYOUT-12 and LAYOUT-13 both fail on the fixture through evaluate -- {[(k, v.get('status'), v.get('reason')) for k, v in _verdicts.items() if k in ('LAYOUT-12', 'LAYOUT-13')]}")

# ---- LAYOUT-14, on its own page: side by side and stacked 8px apart fail, 12px and the joined groups pass.
_gap_out = STATE / "fixture-control-gap"
_gap_proc = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "control_gap.html").as_uri(),
     "--out", str(_gap_out), "--devices", "iphone", "--scaffold", str(scaffold), "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
_gap_screens = json.loads((_gap_out / "screens.json").read_text(encoding="utf-8")) if _gap_proc.returncode == 0 else []
_gap = next((((s.get("metrics") or {}).get("spacing") or {}) for s in _gap_screens if s.get("device") == "iphone" and s.get("theme") == "light"), {})
_tight = sorted((i["sel"], i["next"], i["gap_px"]) for i in _gap.get("tight_controls", []))
check(_tight == [("button#first", "button#second", 8), ("button#save", "button#share", 8)] and _gap.get("tight_controls_count") == 2
      and _gap.get("control_scan_truncated") is False,
      f"LAYOUT-14: only the two 8px pairs fail ({_gap_proc.stderr[-300:]}) -- {_gap}")
_gap_rules = ev.evaluate({"screens": _gap_screens, "wide_views": []}, rubric, _specs("compliant"))["rules"] if _gap_screens else []
check(any(r["id"] == "LAYOUT-14" and r["status"] == "fail" for r in _gap_rules), "LAYOUT-14 fails on the fixture through evaluate")
