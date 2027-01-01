"""Browser leg, part: stretched graphics, split panes, dialog commits and destructive controls, and label casing."""
import json
import subprocess

from _suite import REPO, STATE, _walk_failure, _walk_run, check, interp, scaffold
from design_review import evaluate as ev
from design_review_support import FIX, rubric
from design_review_support import doc as _doc
from design_review_support import specs as _specs

# stretched graphic: a chart SVG with preserveAspectRatio="none" is not an icon; a real off-step icon still is (#1211)
sg_dir = STATE / "fixture-stretched-graphic"
proc_sg = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "stretched_graphic.html").as_uri(),
     "--out", str(sg_dir), "--devices", "desktop", "--scaffold", str(scaffold),
     "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
sgs = json.loads((sg_dir / "screens.json").read_text(encoding="utf-8")) if proc_sg.returncode == 0 else []
_sg_icons = ((sgs[0].get("metrics") or {}).get("icons") or {}) if sgs else {}
check(_sg_icons.get("boxes") == {"22x22": 1, "20x20": 1},
      f"COMP-02: the two stretched 162x64 chart SVGs are not icons; the 22px and 20px icons still are (#1211) -- {_sg_icons} ({proc_sg.stderr[-300:]})")

# pane_split: two tall regions side by side inside one pane count; a lone column and a row of short cards do not (#1361)
ps_dir = STATE / "fixture-pane-split"
proc_ps = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "pane_split.html").as_uri(),
     "--out", str(ps_dir), "--devices", "desktop", "--scaffold", str(scaffold),
     "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
pss = {s["id"]: s for s in json.loads((ps_dir / "screens.json").read_text(encoding="utf-8"))} if proc_ps.returncode == 0 else {}
_ps = {k: ((pss.get(f"desktop-light-{k}") or {}).get("metrics") or {}).get("layout", {}).get("pane_split") for k in ("split", "column", "cards")}
check(_ps == {"split": True, "column": False, "cards": False},
      f"LAYOUT-06: pane_split is true for a month + day pane inside one pane, false for a lone column and for a row of short cards (#1361) "
      f"-- {_ps} ({proc_ps.stderr[-300:]})")

# COMP-08: a destructive control in a dialog or menu is unfilled and not the largest labelled control there (#1364)
do_dir = STATE / "fixture-destructive-overlay"
proc_do = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "destructive_overlay.html").as_uri(),
     "--out", str(do_dir), "--devices", "desktop", "--scaffold", str(scaffold),
     "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
dos = {s["id"]: s for s in json.loads((do_dir / "screens.json").read_text(encoding="utf-8"))} if proc_do.returncode == 0 else {}

def _overlay(view: str) -> dict:
    return ((dos.get(f"desktop-light-{view}") or {}).get("metrics") or {}).get("overlay") or {}

_do_bad = {v: (_overlay(v).get("destructive_bad_count"), [d.get("why") for d in _overlay(v).get("destructive_bad", [])])
           for v in ("menu", "menubad", "dialog-okdialog", "dialog-filldialog", "dialog-tintdialog", "dialog-bigdialog", "dialog-confirmdialog",
                     "dialog-resetdialog", "dialog-historydialog", "dialog-toggledialog")}
check(_do_bad == {"menu": (0, []), "menubad": (1, ["filled"]), "dialog-okdialog": (0, []),
                  "dialog-filldialog": (1, ["filled"]), "dialog-tintdialog": (1, ["filled"]), "dialog-bigdialog": (1, ["largest"]),
                  "dialog-confirmdialog": (1, ["filled"]), "dialog-resetdialog": (0, []), "dialog-historydialog": (1, ["filled"]),
                  "dialog-toggledialog": (1, ["filled"])},
      f"COMP-08: a filled Delete (solid or tinted) or one larger than Redo fails; an unfilled last menu Delete and an outlined one "
      f"as wide as Copy pass, and the tinted Delete of a confirm dialog that holds only Cancel beside it fails like any other (#1403); "
      f"a filled, oversized Clear search / Clear filters only resets a view and passes, a filled Clear history still fails (#2098) -- {_do_bad} ({proc_do.stderr[-300:]})")
check(all(_overlay(v).get("destructive") for v in ("menu", "dialog-okdialog")) and _overlay("menu").get("surfaces", 0) >= 1,
      f"COMP-08: the passing menu and dialog still report the destructive control they measured -- {_overlay('menu')}")
_toggle = [d.get("label") for d in _overlay("dialog-toggledialog").get("destructive", [])]
check(_toggle == ["Delete"],
      f"COMP-08: an on switch, checkbox, radio or tab labelled delete is a state, not a destructive control; the Delete beside it is (#2844) -- {_toggle}")

# COMP-16: a dialog's commit (its submit or primary button) is not quieter than another control on its row or below (#1339)
qc_dir = STATE / "fixture-quiet-commit"
proc_qc = subprocess.run(
    [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "quiet_commit.html").as_uri(),
     "--out", str(qc_dir), "--devices", "desktop", "--scaffold", str(scaffold),
     "--params", str(STATE / "steps-params.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
)
qcs = {s["id"]: s for s in json.loads((qc_dir / "screens.json").read_text(encoding="utf-8"))} if proc_qc.returncode == 0 else {}

def _dialogs(view: str) -> dict:
    return ((qcs.get(f"desktop-light-{view}") or {}).get("metrics") or {}).get("dialogs") or {}

_qc_views = ("okdialog", "ghostdialog", "filledpair", "equaldialog", "smalldialog", "bodydialog", "nocommitdialog")
_qc = {v: (_dialogs(f"dialog-{v}").get("quiet_commit_count"), [q.get("why") for q in _dialogs(f"dialog-{v}").get("quiet_commit", [])])
       for v in _qc_views}
check(_qc == {"okdialog": (0, []), "ghostdialog": (1, ["filled"]), "filledpair": (0, []), "equaldialog": (0, []),
              "smalldialog": (1, ["larger"]), "bodydialog": (0, []), "nocommitdialog": (0, [])},
      f"COMP-16: a ghost Save beside a filled Delete, and a narrow ghost Save beside a wider Cancel, fail; a filled full-width Save alone, "
      f"a filled Save beside an outlined Delete, equal ghosts, a Delete in the body above Save and a dialog with no commit pass -- {_qc} ({proc_qc.stderr[-300:]})")
check(_dialogs("dialog-okdialog").get("with_commit") == 1 and _dialogs("dialog-nocommitdialog").get("with_commit") == 0
      and _dialogs("dialog-ghostdialog").get("count") == 1,
      f"COMP-16: a dialog with a commit is counted as measured, one without is not -- {_dialogs('dialog-okdialog')} {_dialogs('dialog-nocommitdialog')}")

# TYPE-05 / TYPE-06: capitals typed in the markup, and one class of label cased two ways across the tabs (#1365)
def _walk_casing(case: str) -> list:
    out_dir = STATE / f"fixture-casing-{case}"
    proc = _walk_run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"), "--url", (FIX / "casing.html").as_uri() + f"?case={case}",
         "--out", str(out_dir), "--devices", "desktop", "--scaffold", str(scaffold), "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    if proc.returncode != 0:
        return [{"error": proc.stderr[-300:]}]
    walked = json.loads((out_dir / "screens.json").read_text(encoding="utf-8"))
    return [s for s in walked if s["id"].startswith("desktop-light-") and s.get("status") == "ok"] or [{"error": f"no screen walked ok -- {[(s.get('id'), s.get('status'), s.get('error')) for s in walked]}"}]

def _casing_rules(screens: list) -> dict:
    d = _doc("compliant")
    d["screens"] = [dict(base, id=s["id"], view=s.get("view"), metrics=s["metrics"]) for base, s in zip(d["screens"], screens)]
    return {r["id"]: r for r in ev.evaluate(d, rubric, _specs("compliant"))["rules"] if r["id"] in ("TYPE-05", "TYPE-06")}

cs_ok, cs_caps, cs_mixed = _walk_casing("ok"), _walk_casing("caps"), _walk_casing("mixed")
_cs_all = cs_ok + cs_caps + cs_mixed
_cs_good = all(_walk_failure(s) is None for s in _cs_all) and len(cs_ok) == len(cs_caps) == len(cs_mixed) == 2
check(_cs_good, f"casing: each case walks its tabs with metrics -- {[_walk_failure(s) or s['id'] for s in _cs_all]}")
if _cs_good:
    _lit = [lab["text"] for s in cs_caps for lab in s["metrics"]["casing"]["labels"] if lab["literal"]]
    check(_lit == ["RECORD", "PDF", "ES", "EXPORT PDF", "SETTINGS"],
          f"casing: every label typed in capitals is recorded as literal, the identifier-shaped ACER-PC1 heading is not -- {_lit}")
    _r_caps, _r_ok, _r_mixed = _casing_rules(cs_caps), _casing_rules(cs_ok), _casing_rules(cs_mixed)
    _ok_texts = {lab["text"] for s in cs_ok for lab in s["metrics"]["casing"]["labels"]}
    check("Translate to English" in _ok_texts and not _ok_texts & {"Instructions View", "(no transcript) 0 words"},
          f"casing: a proper noun is recorded, a name-and-action row and a reading with a digit are not -- {sorted(_ok_texts)}")
    check(_r_caps["TYPE-05"]["status"] == "fail"
          and [i["text"] for e in _r_caps["TYPE-05"]["evidence"] for i in e["items"]] == ["RECORD", "EXPORT PDF", "SETTINGS"]
          and _r_caps["TYPE-06"]["status"] == "pass",
          f"TYPE-05: RECORD, a SETTINGS heading and EXPORT PDF fail; PDF and the ES chip pass -- {_r_caps['TYPE-05']['evidence']}")
    check(_r_ok["TYPE-05"]["status"] == "pass" and _r_ok["TYPE-06"]["status"] == "pass",
          f"TYPE-05 / TYPE-06: sentence case, an acronym button, an ES chip and list-row data cased either way pass -- "
          f"{ [(r['id'], r['status'], r['measured']) for r in _r_ok.values()] }")
    _clash = sorted(i["text"] for e in _r_mixed["TYPE-06"]["evidence"] for i in e["items"])
    check(_r_mixed["TYPE-06"]["status"] == "fail" and _clash == ["Open Settings", "Running"] and _r_mixed["TYPE-05"]["status"] == "pass",
          f"TYPE-06: the capitalised stat label and the Title Case button are the minority of their classes across the two tabs -- {_clash}")

# data-user-content: a row button holding the user's own words is no casing choice of the app (marked on a span inside or
# on the button itself), while the same lowercase text unmarked still is one
cs_user = _walk_casing("user")
if all(_walk_failure(s) is None for s in cs_user) and len(cs_user) == 2:
    _user_texts = {lab["text"] for s in cs_user for lab in s["metrics"]["casing"]["labels"]}
    check(_user_texts == {"Recordings", "Options", "Recent takes", "Start recording", "Text size", "Copy text", "call anna"},
          f"casing: buttons inside data-user-content record no label, the unmarked lowercase button does -- {sorted(_user_texts)}")
    _r_user = _casing_rules(cs_user)
    _user_clash = sorted(i["text"] for e in _r_user["TYPE-06"]["evidence"] for i in e["items"])
    check(_r_user["TYPE-06"]["status"] == "fail" and _user_clash == ["call anna"],
          f"TYPE-06: only the unmarked lowercase button clashes with its class -- {_user_clash}")
else:
    check(False, f"casing: the user case walks its tabs with metrics -- {[_walk_failure(s) or s['id'] for s in cs_user]}")
