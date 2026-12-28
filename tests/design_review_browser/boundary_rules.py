"""Browser leg, part: what COLOR-03, COMP-05 and COMP-14 leave out, and what they still fail (fleet-config#2758)."""
from __future__ import annotations

import json

from _suite import REPO, STATE, _walk_failure, _walk_run, check, interp, scaffold
from design_review_support import FIX

import measure

_params = measure.default_params()
_params["componentOwnedControls"] = ".settings-group"
(STATE / "boundary-params.json").write_text(json.dumps(_params), encoding="utf-8")
_out = STATE / "fixture-boundary"
_proc = _walk_run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "boundary.html").as_uri(),
     "--out", str(_out), "--devices", "desktop", "--scaffold", str(scaffold), "--params", str(STATE / "boundary-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
_screens = json.loads((_out / "screens.json").read_text(encoding="utf-8")) if _proc.returncode == 0 else []
_screen = next((s for s in _screens if s.get("theme") == "light"), None)
_why = _walk_failure(_screen)
if _why:
    check(False, f"boundary fixture walk: {_why} ({_proc.stderr[-300:]})")
else:
    _ct, _ly = _screen["metrics"]["controls"], _screen["metrics"]["layout"]
    _low = sorted(b["sel"].split(".")[0] for b in _ct["boundary_low"])
    check(not [s for s in _low if "#in-group" in s],
          f"COLOR-03: a borderless select, input and switch inside the settings-group component are not measured -- {_low}")
    check("input#bare-outside" in _low, f"COLOR-03: a bare field outside the component still fails -- {_low}")
    check("input#under-ok" not in _low and "input#under-wrapped" not in _low,
          f"COLOR-03: a 3:1 bottom border is a drawn edge, on the field or its hugging wrapper -- {_low}")
    check(any(b["sel"].startswith("input#under-faint") and b["via"] == "border" and b["ratio"] < 3 for b in _ct["boundary_low"]),
          f"COLOR-03: a faint bottom hairline is read at its colour and still fails -- {_ct['boundary_low']}")
    check("button#kebab-switch" not in _low, f"COLOR-03: an icon-button trigger is not a field -- {_low}")
    _painted = sorted(p["sel"].split(".")[0] for p in _ct["icon_buttons_painted"])
    check(_painted == ["button#enabled-painted"],
          f"COMP-05: a disabled icon button keeps the disabled recipe's paint; the enabled one in it fails -- {_painted}")
    _verbs = sorted((v["row"].split(".")[0], v["label"]) for v in _ly["painted_row_verbs"])
    check(_verbs == [("li#f-plain", "Run")],
          f"COMP-14: a data-row-action=decision verb keeps its labelled button; an undeclared one fails -- {_verbs}")
