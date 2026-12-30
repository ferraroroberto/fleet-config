import json
import subprocess

from _suite import (
    REPO,
    STATE,
    _walk_failure,
    _walk_run,
    check,
    interp,
    scaffold,
    smoke_cut,
)
from design_review import evaluate as ev
from design_review_support import FIX, rubric
from design_review_support import c18_of as _c18_of
from design_review_support import doc as _doc
from design_review_support import specs as _specs

# label fit and container overflow at the 390px phone leg: the camera dialog that scored clean while broken (#1325)
lf = {}
for _kind in ("broken", "fixed"):
    lf_dir = STATE / f"fixture-label-fit-{_kind}"
    proc_lf = subprocess.run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / f"label_fit_{_kind}.html").as_uri(),
         "--out", str(lf_dir), "--devices", "iphone", "--scaffold", str(scaffold),
         "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    lf_screens = json.loads((lf_dir / "screens.json").read_text(encoding="utf-8")) if proc_lf.returncode == 0 else []
    lf[_kind] = next((s for s in lf_screens if s["id"] == "iphone-light-root"), {})
    lf[_kind + "_err"] = proc_lf.stderr[-300:]
_lf_b, _lf_f = (lf[k].get("metrics") or {} for k in ("broken", "fixed"))
check(_lf_b.get("layout", {}).get("inner_w") == 390 and _lf_f.get("layout", {}).get("inner_w") == 390,
      f"the iphone leg is 390px wide (#1325) -- {_lf_b.get('layout', {}).get('inner_w')} ({lf['broken_err']})")
_lf_bad = _lf_b.get("controls", {}).get("label_fit_bad", [])
check([(b["label"], b["lines"] > 1, b["spill_px"] > 1.5) for b in _lf_bad] == [("Zoom in", True, False), ("Screenshot", False, True)],
      f"COMP-07 before: the wrapped Zoom in and the overrun Screenshot are found -- {_lf_bad}")
_lf_over = _lf_b.get("layout", {}).get("control_overflow", [])
check([(o["label"], o["container"], o["side"]) for o in _lf_over] == [("Record clip", "div.card", "right")]
      and _lf_b["layout"]["overflow_x"] is False,
      f"LAYOUT-08 before: Record clip leaves the card on the right while the page does not scroll sideways (LAYOUT-01 green) -- {_lf_over}")
check(_lf_f.get("controls", {}).get("label_fit_bad_count") == 0 and _lf_f.get("layout", {}).get("control_overflow_count") == 0,
      f"COMP-07 + LAYOUT-08 after: the fixed dialog passes, and a prose button, an ellipsis label and a self-scrolling chip strip are not findings "
      f"-- {_lf_f.get('controls', {}).get('label_fit_bad')} {_lf_f.get('layout', {}).get('control_overflow')}")

smoke_cut()

# LAYOUT-09: a step line's ellipsis must not cut its counts at the 390px leg (#1343)
def _walk_clipped(case: str) -> dict:
    out_dir = STATE / f"fixture-clipped-trailing-{case}"
    proc = _walk_run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "clipped_trailing.html").as_uri() + f"?case={case}",
         "--out", str(out_dir), "--devices", "iphone", "--scaffold", str(scaffold), "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    if proc.returncode != 0:
        return {"error": proc.stderr[-300:]}
    return next((s for s in json.loads((out_dir / "screens.json").read_text(encoding="utf-8")) if s["id"] == "iphone-light-root"), {})

def _l09_status(screen: dict) -> str:
    d = _doc("compliant")
    d["screens"] = [dict(d["screens"][1], id=screen["id"], view=screen.get("view"), metrics=screen["metrics"])]
    return next(r for r in ev.evaluate(d, rubric, _specs("compliant"))["rules"] if r["id"] == "LAYOUT-09")["status"]

ct = {case: _walk_clipped(case) for case in ("fail", "pass", "edge", "prose", "status")}
_ct_bad = {case: _walk_failure(s) for case, s in ct.items() if _walk_failure(s)}
check(not _ct_bad, f"clipped_trailing.html: every case walks the 390px leg with metrics -- {_ct_bad}")
if not _ct_bad:
    _ct_hits = lambda s: [(h["text"][:12], h["why"]) for h in (s["metrics"]["layout"].get("clipped_trailing") or [])]
    check(_ct_hits(ct["fail"]) == [("Ran 2 comman", "cuts failed 1m30s"), ("Ran 2 comman", "cuts 1m30s")] and _l09_status(ct["fail"]) == "fail",
          f"LAYOUT-09: 'Ran 2 commands, read 3 files +128 -46 2 failed 1m30s' in one ellipsis element, and a label ending in a duration, fail -- {_ct_hits(ct['fail'])}")
    check(_ct_hits(ct["pass"]) == [] and _l09_status(ct["pass"]) == "pass",
          f"LAYOUT-09: the same counts as non-shrinking trailing items pass, a label clipped on words only passes, a fitting label passes -- {_ct_hits(ct['pass'])}")
    check(_ct_hits(ct["edge"]) == [] and _l09_status(ct["edge"]) == "pass",
          f"LAYOUT-09: a cut file name and date, a cut 'failed' with no number before it, a cut tail of words, a wrapping line, a line clamp and a hidden row are not cut figures -- {_ct_hits(ct['edge'])}")
    # narrowed to status and meta text (#1438): a figure inside a run of words a person typed is not a finding, and what is let
    # pass is kept as a capped sample so the exclusion can be reviewed
    _ct_lay = lambda s: (s.get("metrics") or {}).get("layout") or {}
    _ct_excl = lambda s: _ct_lay(s).get("clipped_trailing_excluded") or []
    check(_ct_hits(ct["prose"]) == [] and _l09_status(ct["prose"]) == "pass",
          f"LAYOUT-09: a house number cut from an address line, a version string and a clock time cut from a free-text title pass -- {_ct_hits(ct['prose'])}")
    check(_ct_lay(ct["prose"]).get("clipped_trailing_excluded_count") == 3 and len(_ct_excl(ct["prose"])) == 3
          and [fig in e["why"] for fig, e in zip(("14", "1.38.0", "14:30"), _ct_excl(ct["prose"]))] == [True] * 3
          and all(e["why"].endswith("in prose") and e["sel"] and e["text"] for e in _ct_excl(ct["prose"])),
          f"LAYOUT-09: the three prose rows are kept in the excluded sample with the figure each cut -- {_ct_excl(ct['prose'])}")
    check(len(_ct_hits(ct["status"])) == 3 and _l09_status(ct["status"]) == "fail"
          and "16:00" in _ct_hits(ct["status"])[0][1] and all("2m10s" in h[1] for h in _ct_hits(ct["status"])[1:]),
          f"LAYOUT-09: a .meta slot, a status-row dd and an unmarked status line still fail on the figure they cut -- {_ct_hits(ct['status'])}")
    check(all(_ct_excl(ct[c]) == [] and _ct_lay(ct[c]).get("clipped_trailing_excluded_count") == 0 for c in ("fail", "status")),
          "LAYOUT-09: a row that counts is never also listed as excluded")

# COMP-18: a turn is one block under one header (#1344)
def _walk_turn(case: str) -> dict:
    out_dir = STATE / f"fixture-repeated-header-{case}"
    proc = _walk_run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "repeated_header.html").as_uri() + f"?case={case}",
         "--out", str(out_dir), "--devices", "desktop", "--scaffold", str(scaffold), "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    if proc.returncode != 0:
        return {"error": proc.stderr[-300:]}
    return next((s for s in json.loads((out_dir / "screens.json").read_text(encoding="utf-8")) if s["id"].endswith("-light-root")), {})

def _c18_status(screen: dict) -> str:
    d = _doc("compliant")
    d["screens"] = [dict(d["screens"][0], id=screen["id"], view=screen.get("view"), metrics=screen["metrics"])]
    return _c18_of(d)["status"]

tn = {case: _walk_turn(case) for case in ("fail", "pass", "list", "edge", "none")}
_tn_bad = {case: _walk_failure(s) for case, s in tn.items() if _walk_failure(s)}
check(not _tn_bad, f"repeated_header.html: every case walks the desktop leg with metrics -- {_tn_bad}")
if not _tn_bad:
    _tn_runs = lambda s: [(h["who"], h["blocks"], h["text"]) for h in (s["metrics"]["layout"].get("repeated_headers") or [])]
    _tn_whos = lambda s: sorted((h["who"], h["count"]) for h in (s["metrics"]["layout"].get("turn_headers") or []))
    check(_tn_runs(tn["fail"]) == [("Agent", 3, "Agent · <time>"), ("Claude", 2, "Claude · <time>")] and _c18_status(tn["fail"]) == "fail",
          f"COMP-18: three consecutive 'Agent 10:42/10:42/10:43' disclosures and two plain 'Claude 9:05 AM' cards each fail as one run -- {_tn_runs(tn['fail'])}")
    check(_tn_runs(tn["pass"]) == [] and _tn_whos(tn["pass"]) == [("Agent", 1)] and _c18_status(tn["pass"]) == "pass",
          f"COMP-18: one 'Agent 10:42' header over three parts passes and counts as a transcript reached -- {_tn_runs(tn['pass'])} {_tn_whos(tn['pass'])}")
    check(_tn_runs(tn["list"]) == [] and _tn_whos(tn["list"]) == [],
          f"COMP-18: a list of rows that each start 'Today' and event cards that each read 'Standup 09:00' are not turns -- {_tn_runs(tn['list'])} {_tn_whos(tn['list'])}")
    check(_tn_runs(tn["edge"]) == [] and _c18_status(tn["edge"]) == "pass" and ("You", 2) in _tn_whos(tn["edge"]),
          f"COMP-18: alternating speakers, a differing hint, a header with no control, a header-only card, a step line between two cards and a hidden twin are not runs -- {_tn_runs(tn['edge'])} {_tn_whos(tn['edge'])}")
    check(_tn_runs(tn["none"]) == [] and _tn_whos(tn["none"]) == [] and _c18_status(tn["none"]) == "unmeasured",
          f"COMP-18: a page with no transcript is unmeasured, not a pass -- {_tn_whos(tn['none'])}")
