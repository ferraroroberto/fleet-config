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
from design_review.rubric import load_specs
from design_review_support import FIX, rubric
from design_review_support import doc as _doc
from design_review_support import specs as _specs


# TYPE-07: a heading rendered smaller than the body text under it (#1341)
def _walk_heading_body(case: str) -> list:
    out_dir = STATE / f"fixture-heading-body-{case}"
    proc = _walk_run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "heading_body.html").as_uri() + f"?case={case}",
         "--out", str(out_dir), "--devices", "desktop", "--scaffold", str(scaffold), "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    if proc.returncode != 0:
        return [{"error": proc.stderr[-300:]}]
    walked = json.loads((out_dir / "screens.json").read_text(encoding="utf-8"))
    return [s for s in walked if s["id"].startswith("desktop-light-") and s.get("status") == "ok"] or [{"error": f"no screen walked ok -- {[(s.get('id'), s.get('status'), s.get('error')) for s in walked]}"}]

def _t07_hits(screens: list) -> list:
    return [(h.get("text"), h.get("px"), h.get("body_px")) for s in screens for h in (s["metrics"]["text"].get("heading_smaller_than_body") or [])]

def _t07_status(screens: list) -> str:
    d = _doc("compliant")
    d["screens"] = [dict(base, id=s["id"], view=s.get("view"), metrics=s["metrics"]) for base, s in zip(d["screens"], screens)]
    return next(r for r in ev.evaluate(d, rubric, _specs("compliant"))["rules"] if r["id"] == "TYPE-07")["status"]

hb_fail = _walk_heading_body("fail")
_hb_fail_good = all(_walk_failure(s) is None for s in hb_fail) and len(hb_fail) == 2
check(_hb_fail_good, f"heading-body: the failing case walks its tabs with metrics -- {[_walk_failure(s) or s['id'] for s in hb_fail]}")
if _hb_fail_good:
    check(_t07_hits(hb_fail) == [("Recent takes", 14, 16), ("Text size", 14, 16)] and _t07_status(hb_fail) == "fail",
          f"TYPE-07: a 14px h2 and a 14px role=heading above 16px paragraphs fail -- {_t07_hits(hb_fail)}")

smoke_cut()

hb_pass, hb_edge = _walk_heading_body("pass"), _walk_heading_body("edge")
_hb_good = all(_walk_failure(s) is None for s in hb_pass + hb_edge) and len(hb_pass) == len(hb_edge) == 2
check(_hb_good, f"heading-body: the passing cases walk their tabs with metrics -- {[_walk_failure(s) or s['id'] for s in hb_pass + hb_edge]}")
if _hb_good:
    check(_t07_hits(hb_pass) == [] and _t07_status(hb_pass) == "pass",
          f"TYPE-07: a 20px h2 above 16px body, a 14px h3 above equal 14px body and a 14px h2 above a 12px caption pass -- {_t07_hits(hb_pass)}")
    check(_t07_hits(hb_edge) == [] and _t07_status(hb_edge) == "pass",
          f"TYPE-07: a stat value, a header row, a heading before a heading, a hidden paragraph, a paragraph four siblings away and a short badge are not body text -- {_t07_hits(hb_edge)}")

# COMP-17: code at its size, off the dark hole (#1342)
def _walk_code(case: str) -> list:
    out_dir = STATE / f"fixture-code-{case}"
    proc = _walk_run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "code_spec.html").as_uri() + f"?case={case}",
         "--out", str(out_dir), "--devices", "desktop", "--scaffold", str(scaffold), "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    if proc.returncode != 0:
        return [{"error": proc.stderr[-300:]}]
    walked = json.loads((out_dir / "screens.json").read_text(encoding="utf-8"))
    return [s for s in walked if s.get("status") == "ok"] or [{"error": f"no screen walked ok -- {[(s.get('id'), s.get('status'), s.get('error')) for s in walked]}"}]

def _c17_hits(screens: list, theme: str) -> list:
    return [(h.get("text"), h.get("px"), h.get("why")) for s in screens if s["id"].startswith(f"desktop-{theme}-")
            for h in (s["metrics"]["text"].get("code_off_spec") or [])]

def _c17_status(screens: list, theme: str) -> str:
    d = _doc("compliant")
    sc = [s for s in screens if s["id"].startswith(f"desktop-{theme}-")]
    d["screens"] = [dict(base, id=s["id"], view=s.get("view"), metrics=s["metrics"]) for base, s in zip(d["screens"], sc)]
    return next(r for r in ev.evaluate(d, rubric, _specs("compliant"))["rules"] if r["id"] == "COMP-17")["status"]

cd_fail, cd_pass, cd_edge = _walk_code("fail"), _walk_code("pass"), _walk_code("edge")
_cd_all = cd_fail + cd_pass + cd_edge
_cd_good = all(_walk_failure(s) is None for s in _cd_all) and len(cd_fail) == len(cd_pass) == len(cd_edge) == 6
check(_cd_good, f"code: each case walks its tabs with metrics -- {[_walk_failure(s) or s['id'] for s in _cd_all]}")
if _cd_good:
    _c17_light = [("git status", 12, "inline at caption size"), ("git diff", 10.5, "inline under 0.875em"), ("$ git log --oneline", 12, "listing under 13px")]
    check(_c17_hits(cd_fail, "light") == _c17_light and _c17_status(cd_fail, "light") == "fail",
          f"COMP-17: a 12px code in 16px text, a 10.5px code in 14px text and a 12px pre fail in light; the inset-filled code does not -- {_c17_hits(cd_fail, 'light')}")
    check(_c17_hits(cd_fail, "dark") == _c17_light + [("server.py", 14, "darker than its card")] and _c17_status(cd_fail, "dark") == "fail",
          f"COMP-17: in dark the same three fail and a code filled true black on a dark card fails too -- {_c17_hits(cd_fail, 'dark')}")
    check(all(_c17_hits(cd_pass, t) == [] and _c17_status(cd_pass, t) == "pass" for t in ("light", "dark")),
          f"COMP-17: 14px code in 16px text, 12.25px in 14px, a 14px kbd, a 13px pre, the neutral-soft chip and a lighter fill pass in both themes -- "
          f"{_c17_hits(cd_pass, 'light')} {_c17_hits(cd_pass, 'dark')}")
    check(all(_c17_hits(cd_edge, t) == [] and _c17_status(cd_edge, t) == "pass" for t in ("light", "dark")),
          f"COMP-17: hidden code, a terminal, a pre filled with its card's own colour and a code inside a 13px pre are not off-spec -- "
          f"{_c17_hits(cd_edge, 'light')} {_c17_hits(cd_edge, 'dark')}")

# UA-font nav tab: voice-transcriber's <button class="tab"> tabs had no `font: inherit` and read Arial under a system-ui body;
# TYPE-02 reads them (a tab is a <button>), an inheriting button beside them is not reported (#1211)
uf_dir = STATE / "fixture-ua-font-tab"
proc_uf = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "ua_font_tab.html").as_uri(),
     "--out", str(uf_dir), "--devices", "desktop", "--scaffold", str(scaffold),
     "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
ufs = json.loads((uf_dir / "screens.json").read_text(encoding="utf-8")) if proc_uf.returncode == 0 else []
_uf_ctl = ((ufs[0].get("metrics") or {}).get("controls") or {}) if ufs else {}
check(_uf_ctl.get("font_family_mismatch_count") == 2
      and [m["sel"] for m in _uf_ctl.get("font_family_mismatch", [])] == ["button#tabRecord.tab", "button#tabHistory.tab"],
      f"TYPE-02: the two UA-font nav tabs are reported, the inheriting button is not (#1211) -- {_uf_ctl} ({proc_uf.stderr[-300:]})")

# mono code field: a text-entry control in the spec's mono stack is a code field, not a missed `font: inherit`;
# a UA-font button, a mono button, a mono select and a non-mono textarea still count (#1462)
mf_dir = STATE / "fixture-mono-code-field"
proc_mf = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "mono_code_field.html").as_uri(),
     "--out", str(mf_dir), "--devices", "desktop", "--scaffold", str(scaffold),
     "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
mfs = json.loads((mf_dir / "screens.json").read_text(encoding="utf-8")) if proc_mf.returncode == 0 else []
_mf_ctl = ((mfs[0].get("metrics") or {}).get("controls") or {}) if mfs else {}
_mf_sels = [m["sel"] for m in _mf_ctl.get("font_family_mismatch", [])]
check(bool(mfs) and not any(x in _mf_sels for x in ("textarea#jsonEditor.mono", "input#codeInput.mono")),
      f"TYPE-02: a mono textarea and a mono text input are code fields and not reported (#1462) -- {_mf_ctl} ({proc_mf.stderr[-300:]})")
check(bool(mfs) and _mf_sels == ["textarea#proseSerif.serif", "button#uaButton.btn-ua", "button#monoButton.btn-mono", "select#monoSelect.mono"],
      f"TYPE-02: a non-mono textarea, a UA-font button, a mono button and a mono select still count (#1462) -- {_mf_ctl}")
check(_mf_ctl.get("mono_code_field_count") == 2,
      f"TYPE-02: the two exempted code fields are recorded under their own key (#1462) -- {_mf_ctl}")

# switch on-state: the track colour of each switch that is on is read, an off switch is counted only (#1200)
sw_dir = STATE / "fixture-switch"
proc_sw = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "switch.html").as_uri(),
     "--out", str(sw_dir), "--devices", "desktop", "--scaffold", str(scaffold),
     "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
sws = json.loads((sw_dir / "screens.json").read_text(encoding="utf-8")) if proc_sw.returncode == 0 else []
_sw_ct = ((sws[0].get("metrics") or {}).get("controls") or {}) if sws else {}
check(_sw_ct.get("switch_count") == 3 and _sw_ct.get("switch_on_count") == 2
      and [t["track"] for t in _sw_ct.get("switches_on", [])] == ["#1a7f37", "#0969da"],
      f"COLOR-04: the track colour of each on switch is read, the off one is only counted (#1200) -- {_sw_ct.get('switches_on')} ({proc_sw.stderr[-300:]})")

# toast tint: a visible fixed toast with a green border counts, the neutral and the red error do not (#1200)
ts_dir = STATE / "fixture-toast"
proc_ts = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "toast.html").as_uri(),
     "--out", str(ts_dir), "--devices", "desktop", "--scaffold", str(scaffold),
     "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
tss = json.loads((ts_dir / "screens.json").read_text(encoding="utf-8")) if proc_ts.returncode == 0 else []
_ts_fb = ((tss[0].get("metrics") or {}).get("feedback") or {}) if tss else {}
check(_ts_fb.get("toast_count") == 3 and _ts_fb.get("toasts_tinted_count") == 1
      and _ts_fb["toasts_tinted"][0]["sel"].startswith("div.toast.saved") and _ts_fb["toasts_tinted"][0]["via"] == "border",
      f"COLOR-05: of three visible toasts only the green-bordered one is tinted; the hidden one is not counted (#1200) -- {_ts_fb} ({proc_ts.stderr[-300:]})")

# TYPE-09 / TYPE-10: four text sizes on a phone screen, each run in a style of the spec
def _walk_sizes(case: str) -> list:
    out_dir = STATE / f"fixture-type-sizes-{case}"
    proc = _walk_run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "type_sizes.html").as_uri() + f"?case={case}",
         "--out", str(out_dir), "--devices", "iphone", "--scaffold", str(scaffold), "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    if proc.returncode != 0:
        return [{"error": proc.stderr[-300:]}]
    walked = json.loads((out_dir / "screens.json").read_text(encoding="utf-8"))
    return [s for s in walked if s.get("status") == "ok"] or [{"error": f"no screen walked ok -- {walked}"}]


def _size_rules(screens: list) -> dict:
    d = _doc("compliant")
    d["screens"] = [dict(d["screens"][0], id=s["id"], device="iphone", metrics=s["metrics"]) for s in screens]
    real = load_specs(REPO / "design.md", REPO / "design.dark.md")
    return {r["id"]: r for r in ev.evaluate(d, rubric, real)["rules"] if r["id"] in ("TYPE-09", "TYPE-10")}


ts_four, ts_five = _walk_sizes("four"), _walk_sizes("five")
_ts_good = all(_walk_failure(s) is None for s in ts_four + ts_five)
check(_ts_good, f"type-sizes: both cases walk with metrics -- {[_walk_failure(s) or s['id'] for s in ts_four + ts_five]}")
if _ts_good:
    four, five = _size_rules(ts_four), _size_rules(ts_five)
    sizes = sorted(float(px) for px in ts_four[0]["metrics"]["text"]["ui_sizes"])
    check(sizes == [12, 15, 17, 22] and four["TYPE-09"]["status"] == "pass" and four["TYPE-10"]["status"] == "pass",
          f"TYPE-09/10: four spec styles pass; 13px code, an icon character and hidden text are not counted -- {sizes} "
          f"{four['TYPE-09']['status']} {four['TYPE-10']['status']} {four['TYPE-10']['evidence']}")
    check(five["TYPE-09"]["status"] == "fail" and five["TYPE-10"]["status"] == "fail"
          and any(i["why"] == "14px / 20px / 400" for e in five["TYPE-10"]["evidence"] for i in e["items"]),
          f"TYPE-09/10: a fifth size, no style of the spec, fails both -- {five['TYPE-09']['status']} {five['TYPE-10']['evidence']}")
