"""Unit tests for skills/_lib/design_review/inventory.py, the cross-app inventory comparator (fleet-config#1500).

Pure-logic, no browser, no `gh`, invented data only. Three invented apps
(`tests/fixtures/design_review/inventory/`) produce exactly the expected
INV-01..INV-04 findings with their counts and scopes. Re-running gives
byte-identical output, whatever the input order. An `unknown` component (no
catalog) is never compared as bespoke. A long whole-row label is never
matched against the action vocabulary. Single-app findings land as app-issue
lines and cross-app ones as fleet-config digest lines, through `filing.py` on
a dry run with a fake filing layer that sends nothing. No filing line carries a
label, a control key or a screenshot path. With no inventory anywhere the
digest, the bodies and the per-app scores are what they were before.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/design_checks/test_design_inventory.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import random
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
sys.path.insert(0, str(REPO / "tests"))

from acceptance.shared import SKIP_EXIT  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

STATE = Path(throwaway_dir("design-inventory-test-state-"))
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(STATE)
WORK = Path(throwaway_dir("design-inventory-test-work-"))

from design_review import capture, filing, fleet  # noqa: E402
from design_review import evaluate as ev
from design_review import inventory as inv
from design_review import rubric as rb

_h = CheckHarness()
check = _h.check

FIX = REPO / "tests" / "fixtures" / "design_review"
INV_FIX = FIX / "inventory"
APPS = ("app-north", "app-south", "app-east")
CATALOG = ["action-row", "button", "icon-button", "range-tab", "row-menu", "segmented", "select-native", "switch"]
rubric = rb.load_rubric(REPO / "design.rubric.toml")
specs = rb.load_specs(FIX / "spec_inventory.md", FIX / "spec_inventory.md")
REF = inv.type_reference(specs["light"])
# Masked labels and control keys the fixtures carry: none may reach a filing line.
CAPTURED = ("Delete", "Save", "Cancel", "Frobnicate", "More actions", "Remove", "Notifications", "Sort by", "Morning backup",
            "Range", "Model", "Alpha", "Golf", "button.", "select.", "div.toggle", ".png")


def _metrics(target: str) -> dict:
    return json.loads((INV_FIX / f"{target}.json").read_text(encoding="utf-8"))


def _apps() -> list:
    return [inv.app_inventory(t, _metrics(t), "20261018T000000Z", f"fixture:{t}") for t in APPS]


# ---- input: measured screens only, design.md's type roles ---------------------------------------

north = inv.app_inventory("app-north", _metrics("app-north"))
check([s["id"] for s in north["screens"]] == ["desktop-light-home", "iphone-dark-home"],
      f"an errored or absent inventory is dropped, an uncatalogued one kept: {[s['id'] for s in north['screens']]}")
check(inv.app_inventory("x", {"screens": [{"id": "a", "metrics": {}}]}) is None, "no measured inventory -> None, never an empty app")
check(REF == {"heading-1": "system-ui 24px/700", "heading-2": "system-ui 24px/700", "heading-3": "system-ui 20px/700",
              "heading-4": "system-ui 16px/400",
              "row-title": "system-ui 16px/600", "secondary": "system-ui 14px/400", "button-label": "system-ui 14px/600",
              "tab-label": "system-ui 12px/600", "menu-item": "system-ui 16px/500",
              "code": "ui-monospace 13px/400 or ui-monospace 14px/400",
              "caption": "system-ui 12px/600", "overline": "system-ui 12px/600", "body": "system-ui 16px/400"},
      f"type roles resolve from design.md tokens (rem at a 16px root; row-title and menu-item take their component's weight): {REF}")
check(inv.type_reference({}) == {}, "no design.md tokens -> no reference, never a guessed one")

# newest_inventory walks back past a run with no inventory to the newest that has one
root = STATE / "design-review" / "app-north"
for stamp, doc in (("20261016T000000Z", _metrics("app-north")), ("20261017T000000Z", {"screens": []}), ("20261015T000000Z", _metrics("app-north"))):
    (root / stamp).mkdir(parents=True)
    (root / stamp / "metrics.json").write_text(json.dumps(doc), encoding="utf-8")
(root / "ledger.json").write_text("{}", encoding="utf-8")
newest = inv.newest_inventory("app-north")
check(newest and newest["run"] == "20261016T000000Z" and newest["source"].endswith("metrics.json"),
      f"the newest run that carries an inventory wins; an unmeasured newer run is skipped: {newest and newest['run']}")
check(inv.newest_inventory("app-nowhere") is None, "a target with no runs has no inventory")

# ---- the comparison: exactly the expected findings ------------------------------------------------

sec = inv.compare(_apps(), REF, CATALOG, None, targets=list(APPS) + ["app-west"])
got = {f["id"]: (f["scope"], f["divergent"]) for f in sec["findings"]}
want = {
    "INV-01-caption": ("app", ["app-east"]),
    "INV-01-heading-4": ("fleet", ["app-north", "app-south"]),
    "INV-01-secondary": ("fleet", ["app-east", "app-south"]),
    "INV-02-commit": ("fleet", ["app-east", "app-south"]),
    "INV-02-destructive": ("app", ["app-east"]),
    "INV-03-button": ("fleet", ["app-east", "app-south"]),
    "INV-03-switch": ("app", ["app-north"]),
    "INV-04-other-6-plus": ("app", ["app-south"]),
    "INV-04-time-range-2-5": ("fleet", ["app-east", "app-south"]),
}
check(got == want, f"the fixtures produce exactly the expected findings, scopes and divergent apps: {got}")
check(sec["counts"] == {"INV-01": 3, "INV-02": 2, "INV-03": 2, "INV-04": 2, "app": 4, "fleet": 5},
      f"counts by class and scope: {sec['counts']}")
by_id = {f["id"]: f for f in sec["findings"]}
check(by_id["INV-01-secondary"]["renderings"] == [
          {"rendering": "system-ui 13px/400", "apps": ["app-east", "app-south"], "count": 2},
          {"rendering": "system-ui 14px/400", "apps": ["app-north"], "count": 1}]
      and by_id["INV-01-secondary"]["reference_source"] == "design.md",
      "INV-01: off design.md's value in two apps, counted per rendering (secondary: 13px in 2 apps, 14px in 1)")
no_h4 = {k: v for k, v in REF.items() if k != "heading-4"}
h4 = {f["id"]: f for f in inv.compare(_apps(), no_h4, CATALOG, None)["findings"]}["INV-01-heading-4"]
check(h4["reference"] is None and h4["scope"] == "fleet",
      "INV-01: a role design.md has no value for, rendered two ways in a tie, has no reference and every app diverges")
TWO = "vendored:button 14px/600 or vendored:icon-button"
check(by_id["INV-02-destructive"]["reference"] == TWO and by_id["INV-02-destructive"]["reference_source"] == "design.md",
      "INV-02: design.md sanctions a labelled vendored control at the label style or the icon-button; the bespoke app diverges alone")
check(len(by_id["INV-02-commit"]["renderings"]) == 3 and by_id["INV-02-commit"]["reference"] == TWO,
      "INV-02: two different bespoke renderings are both off design.md's value")
check(by_id["INV-03-button"]["counts"] == {"app-east": 4, "app-south": 2} and by_id["INV-03-switch"]["counts"] == {"app-north": 1},
      f"INV-03: bespoke controls counted per app, `n` included: {by_id['INV-03-button']['counts']}")
check(by_id["INV-04-time-range-2-5"]["reference"] == "segmented" and by_id["INV-04-other-6-plus"]["reference"] == "select",
      "INV-04: design.md's control per option count (2-5 segmented, 6+ select) is the reference")
check("INV-04-sort-6-plus" not in by_id, "INV-04: a choice already on design.md's control is no finding")
check(by_id["INV-01-caption"]["examples"] == {"app-east": "desktop-dark-home"},
      "one example screen id per divergent app, the first in sorted order")
check(not any(f["id"].startswith("INV-02-destructive") and "app-north" in f["divergent"] for f in sec["findings"]),
      "an uncatalogued screen's `unknown` component is never compared, so it never makes an app diverge")
check([(u["app"], u["reason"], u["n"]) for u in sec["unclassified"]] == [
          ("app-east", inv.R_NO_OPTIONS, 2), ("app-north", inv.R_SHORT_NO_WORD, 1), ("app-south", inv.R_LONG_LABEL, 1)],
      f"what the DOM cannot decide is listed as unclassified, never guessed: {[(u['app'], u['reason']) for u in sec['unclassified']]}")
check(sec["missing"] == ["app-west"] and [a["target"] for a in sec["apps"]] == ["app-east", "app-north", "app-south"]
      and {a["target"]: a["uncatalogued_screens"] for a in sec["apps"]}["app-north"] == 1,
      "the section names the apps compared, the one with no inventory, and the uncatalogued screens")
check(inv.action_of({"label": "Delete old backups from the archive", "component": "bespoke"}) == (None, inv.R_LONG_LABEL),
      "a long whole-row label is never matched, even when it holds an action word")
check(inv.action_of({"label": "x", "component": inv.ROW_COMPONENT})[0] == "row open", "a vendored action-row tap is the row-open action")
check(inv.action_of({"label": "Add section", "component": "bespoke", "opens": True}) == ("open", None),
      "an Add control that opens a dialog or menu is an opener, not a commit")
check(inv.action_of({"label": "Add section", "component": "bespoke"}) == ("commit", None)
      and inv.action_of({"label": "Add section", "component": "bespoke", "opens": False}) == ("commit", None),
      "an Add control that opens nothing stays a commit")
check(inv.action_of({"label": "Save", "component": "bespoke", "opens": True}) == ("commit", None)
      and inv.action_of({"label": "Add and save", "component": "bespoke", "opens": True}) == ("commit", None),
      "only a plain Add is carved out; another commit word keeps the label a commit")
check(inv.action_of({"label": "Add job", "kind": "icon-button", "component": "vendored:icon-button", "opens": True}) == ("open", None),
      "an icon-only Add that opens a dialog is an opener too")
check(inv.action_of({"label": "Send", "kind": "icon-button", "component": "vendored:icon-button"}) == ("send glyph", None)
      and inv.action_of({"label": "Send", "kind": "button", "component": "vendored:button"}) == ("commit", None),
      "a glyph-only Send is its own action; a labelled Send stays a commit")
check(inv.action_of({"label": "Copy reply", "kind": "icon-button", "component": "vendored:icon-button"}) == ("copy glyph", None)
      and inv.action_of({"label": "Copy", "kind": "button", "component": "vendored:button"}) == ("copy", None),
      "a glyph-only Copy is its own action; a labelled Copy stays copy")
check(inv.action_of({"label": "Send and delete", "kind": "icon-button", "component": "bespoke"}) == ("destructive", None),
      "a glyph carve-out never hides a destructive word")
check(inv.action_of({"label": "Context filter", "kind": "button", "component": "bespoke", "navigates": True}) == ("row open", None)
      and inv.action_of({"label": "Context filter", "kind": "button", "component": "bespoke"}) == ("filter", None),
      "a row that navigates is a row open whatever its words say; the same words on a plain button keep their word")
check(all(inv.action_of({"label": label, "kind": "button", "component": "bespoke"}) == ("load more", None)
          for label in ("Load more", "Show more", "Load more results")),
      "a verb before 'more' is pagination, its own action and never an overflow menu")
check(all(inv.action_of({"label": label, "kind": "icon-button", "component": "vendored:icon-button"}) == ("overflow menu", None)
          for label in ("More", "More actions", "Actions", "Menu", "Options")),
      "a bare More, a kebab and the menu/actions/options words stay the overflow menu")

def _one_app(name: str, controls: list, text: list) -> dict:
    return {"target": name, "run": "r", "source": "s",
            "screens": [{"id": "a", "inventory": {"controls": controls, "text": text}}]}


def _button(label: str, component: str, kind: str, px: int, weight: str, key: str = "button#x") -> dict:
    return {"label": label, "component": component, "kind": kind, "family": "system-ui", "px": px, "weight": weight, "key": key}


def _code(*sizes: int) -> list:
    return [{"role": "code", "variants": [{"family": "ui-monospace", "px": px, "weight": "400"} for px in sizes]}]


two = [_one_app("app-north", [_button("Edit", "vendored:icon-button", "icon-button", 12, "400")], _code(13, 14)),
       _one_app("app-south", [_button("Edit", "vendored:button", "button", 14, "600")], _code(14))]
ids = [f["id"] for f in inv.compare(two, REF, CATALOG, None)["findings"]]
check(ids == [], f"a glyph and a labelled action, a listing and inline code are each sanctioned renderings: {ids}")
two.append(_one_app("app-east", [_button("Edit", "vendored:button", "button", 16, "700")], _code(12)))
off = {f["id"]: f["divergent"] for f in inv.compare(two, REF, CATALOG, None)["findings"]}
check(off == {"INV-01-code": ["app-east"], "INV-02-edit": ["app-east"]},
      f"a third size or weight still diverges, and only in the app that draws it: {off}")

# no catalog: INV-03 still uses the vendored components the inventories show, and says the catalog was missing
no_cat = inv.compare(_apps(), REF, None, "no scaffold checkout")
check(no_cat["catalog"] == {"components": [], "error": "no scaffold checkout"} and "INV-03-button" in {f["id"] for f in no_cat["findings"]}
      and "INV-03-switch" not in {f["id"] for f in no_cat["findings"]},
      "without the catalog only kinds seen vendored somewhere count for INV-03 (no switch is vendored in the fixtures)")

# ---- deterministic ---------------------------------------------------------------------------------

again = inv.compare(_apps(), REF, CATALOG, None, targets=list(APPS) + ["app-west"])
check(json.dumps(sec, sort_keys=False) == json.dumps(again, sort_keys=False), "two runs over the same inventories are byte-identical")
shuffled = _apps()
random.Random(7).shuffle(shuffled)
for a in shuffled:
    random.Random(3).shuffle(a["screens"])
    for s in a["screens"]:
        random.Random(5).shuffle(s["inventory"].get("controls") or [])
third = inv.compare(shuffled, REF, list(reversed(CATALOG)), None, targets=["app-west"] + list(reversed(APPS)))
check(json.dumps(sec) == json.dumps(third), "input order (apps, screens, controls, catalog) never changes the output")

# ---- filing lines: text-only, routed by scope -----------------------------------------------------

app_lines = {t: [filing.finding_line(s) for s in inv.summaries(sec, "app", t)] for t in APPS}
fleet_lines = [filing.finding_line(s) for s in inv.summaries(sec, "fleet")]
check([l.split("**")[1] for l in app_lines["app-east"]] == ["INV-01-caption", "INV-02-destructive"]
      and [l.split("**")[1] for l in app_lines["app-north"]] == ["INV-03-switch"]
      and [l.split("**")[1] for l in app_lines["app-south"]] == ["INV-04-other-6-plus"],
      f"each single-app finding goes to its one app: {app_lines}")
check(len(fleet_lines) == 5 and all("(P2, fleet)" in l for l in fleet_lines), "the cross-app findings are the fleet's lines")
all_lines = [l for ls in app_lines.values() for l in ls] + fleet_lines
leaks = [(w, l) for l in all_lines for w in CAPTURED if w in l]
check(not leaks, f"no filing line carries a label, a control key or a screenshot path: {leaks[:2]}")
check(all("/propagate-vendored" in l and " · e.g. " in l for l in all_lines), "every line names the vendored fix path and an example screen")
check("- [ ] **INV-01-secondary** (P2, fleet) — text role `secondary` renders 2 ways — system-ui 13px/400 in 2 apps (app-east, app-south); "
      "system-ui 14px/400 in 1 app (app-north) · reference system-ui 14px/400, from design.md · e.g. app-east: desktop-dark-home, "
      "app-south: desktop-light-home · fix: the role's type token in the vendored base + /propagate-vendored" in fleet_lines,
      "the cross-app type line reads like the issue's example")
check(any("the vendored `select-native`" in l for l in app_lines["app-south"]), "the INV-04 fix names the catalog component, not the bare kind")

# carry_statuses: an INV line no longer current is fixed, carried as filed elsewhere, or carried as unmeasured
old = ("intro\n\n## Findings\n\n- [x] **INV-01-secondary** (P2, app) — old\n- [ ] **INV-02-gone** (P2, app) — old\n"
       "- [ ] **TOUCH-01** (P0, app) — t\n\n## Review run log\n\n- x\n")
check(inv.carry_statuses(old, sec, "app-east") == {"INV-01-secondary": "fail", "INV-02-gone": "pass"},
      "on an app body: still divergent but filed on the digest -> fail (carried); gone -> pass (fixed)")
check(inv.carry_statuses(old, sec, "app-west") == {"INV-01-secondary": "unmeasured", "INV-02-gone": "unmeasured"},
      "an app with no inventory this run carries its lines as unmeasured, never fixed")
check(inv.carry_statuses(old, None, "app-east") == {"INV-01-secondary": "unmeasured", "INV-02-gone": "unmeasured"},
      "no inventory anywhere -> unmeasured, never `not in rubric`")
check(inv.carry_statuses("- [ ] **TOUCH-01** (P0, app) — t", sec, "app-east") == {}, "a body with no INV line adds no status")
merged = filing.merge_body(old, inv.summaries(sec, "app", "app-east"), [], [],
                           {"TOUCH-01": "pass", **inv.carry_statuses(old, sec, "app-east")}, "- log", "intro", "s", "1")
check("- [x] **INV-01-secondary** (P2, app) — old _(carried — not filed here this run)_" in merged
      and "**INV-02-gone** (P2, app) — old _(fixed — passes since s)_" in merged and "**INV-01-caption** (P2, app)" in merged,
      "the merge keeps the tick, tags a moved line carried and a gone one fixed")

# ---- run_fleet: dry run, fake filing layer, bodies beside the digest ----------------------------------

projects = WORK / "projects.toml"
projects.write_text("".join(f'[{t}]\ncwd_prefix = "{(WORK / t).as_posix()}"\nwebapp_port = {i + 1}\nbrowser_scheme = "http"\n'
                            for i, t in enumerate(APPS)), encoding="utf-8")
compliant = ev.evaluate(json.loads((FIX / "metrics_compliant.json").read_text(encoding="utf-8")), rubric,
                        rb.load_specs(FIX / "spec_compliant.md", FIX / "spec_compliant.md"))


def _review(name: str, table: dict) -> dict:
    d = json.loads(json.dumps(compliant))
    d["target"] = name
    return {"row": {"target": name, "root": None, "run_id": "r1", "run_dir": "x", "probe": "listening", "probe_detail": None,
                    "unmeasured": None, "commit": d.get("commit"), "live_build": None, "overall": dict(d["overall"]),
                    "failed": sorted(r["id"] for r in d["rules"] if r["status"] == "fail"), "unmeasured_rules": 0,
                    "diff": {"fixed": 0, "regressed": 0, "new": 0, "unchanged": 0, "unmeasured": 0}, "previous_run": None,
                    "filed": [], "accepted": [], "problems": []}, "doc": d, "root": None}


sent: list = []
fixtures = {a["target"]: a for a in _apps()}
FIXED_NOW = _dt.datetime(2026, 10, 18, 12, 0, 0, tzinfo=_dt.timezone.utc)
_real_now = capture.utc_now
capture.utc_now = lambda: FIXED_NOW  # generated_at is the only clock in the digest


def _sweep(out: Path, loader) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    return fleet.run_fleet(rubric, specs, ["desktop"], projects, file_issues=False, out_dir=out, reviewer=_review,
                           fetch=lambda r, k: (sent.append(("fetch", r)), {"number": None, "body": ""})[1],
                           upsert=lambda *a: (sent.append(("upsert",) + a[:1]), "url")[1], today="2026-10-18",
                           inventory_loader=loader, catalog={"components": {c: {} for c in CATALOG}, "error": None})


out = WORK / "20261018T120000Z"
dig = _sweep(out, fixtures.get)
first_json = (out / fleet.DIGEST_JSON).read_bytes()
check(sent == [], f"a dry run reads and sends nothing to GitHub (no remote, fake legs untouched): {sent}")
check(dig["inventory"]["counts"] == sec["counts"] and json.loads(first_json)["inventory"] == json.loads(json.dumps(sec | {"missing": []})),
      "the digest JSON carries the inventory section")
bodies = {t: (out / f"issue-{t}.md").read_text(encoding="utf-8") for t in APPS + ("fleet-config", "project-scaffolding")}
findings_of = {t: b.split("## Findings")[1].split("\n## ")[0] for t, b in bodies.items()}
check("**INV-01-caption** (P2, app)" in findings_of["app-east"] and "**INV-02-destructive** (P2, app)" in findings_of["app-east"]
      and "**INV-03-switch** (P2, app)" in findings_of["app-north"] and "**INV-04-other-6-plus** (P2, app)" in findings_of["app-south"],
      "single-app findings are lines on their app's would-be issue body")
check(all(f"**{fid}** (P2, fleet)" in findings_of["fleet-config"] for fid, (scope, _) in want.items() if scope == "fleet")
      and not any(f"**{fid}**" in findings_of["fleet-config"] for fid, (scope, _) in want.items() if scope == "app"),
      "cross-app findings are lines on fleet-config's digest body, single-app ones are not")
check(not any("INV-" in findings_of[t] for t in ("project-scaffolding",))
      and not any(f"**{fid}**" in findings_of[t] for t in APPS for fid, (scope, _) in want.items() if scope == "fleet"),
      "no cross-app finding lands on an app issue or on project-scaffolding's")
body_leaks = [(t, w) for t, b in bodies.items() for w in CAPTURED if w in b]
check(not body_leaks, f"no body carries a label, a control key or a screenshot path: {body_leaks[:3]}")
page = (out / fleet.DIGEST_HTML).read_text(encoding="utf-8")
check('id="inventory"' in page and "INV-03-button" in page and "cross-app" in page and "Frobnicate" not in page,
      "the digest page has an Inventory section, with no masked label on it")
_sweep(out, fixtures.get)
check((out / fleet.DIGEST_JSON).read_bytes() == first_json, "re-running the sweep on the same inventories gives byte-identical digest JSON")

# ---- without inventories nothing changes ---------------------------------------------------------------

plain_out = WORK / "20261018T130000Z"
plain = _sweep(plain_out, lambda t: None)
plain_json = json.loads((plain_out / fleet.DIGEST_JSON).read_text(encoding="utf-8"))
check("inventory" not in plain_json and list(plain_json) == ["schema_version", "stamp", "generated_at", "rubric_version", "judgment",
                                                               "apps", "spec", "scaffold", "promoted", "filing"],
      f"no inventory anywhere -> the digest keeps exactly its pre-#1500 keys: {list(plain_json)}")
check('id="inventory"' not in (plain_out / fleet.DIGEST_HTML).read_text(encoding="utf-8"), "and the digest page has no Inventory section")
for t in APPS:
    r = _review(t, {})
    expect = filing.file_body(r["doc"], "r1", None, "", "2026-10-18", accepted={}, problems=[], promoted=set(plain["promoted"]))["body"]
    check((plain_out / f"issue-{t}.md").read_text(encoding="utf-8") == expect, f"{t}: the app body is byte-identical to the pre-#1500 filing")
check(fleet.compare_inventories(list(APPS), specs, lambda t: None) is None, "compare_inventories with no inventory is None, never an empty section")
check([a["overall"] for a in plain["apps"]] == [a["overall"] for a in dig["apps"]] and [a["failed"] for a in plain["apps"]] == [a["failed"] for a in dig["apps"]],
      "per-app scores and failing rules are the same with and without inventories")
capture.utc_now = _real_now

# per-app rules never read the inventory: the same metrics with and without it evaluate identically
base = json.loads((FIX / "metrics_violating.json").read_text(encoding="utf-8"))
with_inv = json.loads(json.dumps(base))
for s in with_inv["screens"]:
    s.setdefault("metrics", {})["inventory"] = _metrics("app-south")["screens"][0]["metrics"]["inventory"]
vspecs = rb.load_specs(FIX / "spec_violating.md", FIX / "spec_violating.md")
a, b = ev.evaluate(base, rubric, vspecs), ev.evaluate(with_inv, rubric, vspecs)
check([(r["id"], r["status"]) for r in a["rules"]] == [(r["id"], r["status"]) for r in b["rules"]] and a["overall"] == b["overall"],
      "rule results and the overall score are identical with and without an inventory on every screen")

# ---- option counts and group keys (fleet-config#1505) ---------------------------------------------------------------------


def _ctl(kind: str, comp: str, label: str, **extra) -> dict:
    return {"key": f"{kind}.x", "kind": kind, "component": comp, "role": "", "label": label, "family": "system-ui", "px": 14,
            "weight": "400", "n": 1, **extra}


def _one_screen(target: str, controls: list) -> dict:
    return {"target": target, "run": "r", "source": "s", "screens": [{"id": "desktop-light-home", "inventory": {"unmeasured": None, "controls": controls, "text": []}}]}


# Two segmented groups on one screen: a 3-way time range and a 2-way sort. Merged they read as one 5-way group; apart they are two.
_two = _one_screen("app-two", [_ctl("segmented", "vendored:segmented", "Day", group="div#range"), _ctl("segmented", "vendored:segmented", "Week", group="div#range"),
                               _ctl("segmented", "vendored:segmented", "Month", group="div#range"),
                               _ctl("segmented", "vendored:segmented", "Sort by name", group="div#order"), _ctl("segmented", "vendored:segmented", "Sort by date", group="div#order")])
_merged = _one_screen("app-two", [{k: v for k, v in c.items() if k != "group"} for c in _two["screens"][0]["inventory"]["controls"]])
_sel = _one_screen("app-sel", [_ctl("select", "vendored:select-native", "Range", options=3)])
# An Add opener on the secondary tier beside a vendored Save: INV-02 groups only the commit. The same Add with no `opens` is a commit.
_add_open = _one_screen("app-open", [_ctl("button", "bespoke", "Add section", opens=True), _ctl("button", "vendored:button", "Save")])
_add_plain = _one_screen("app-plain", [_ctl("button", "bespoke", "Add section"), _ctl("button", "vendored:button", "Save")])
_sec_open = inv.compare([_add_open], {}, CATALOG)
_sec_plain = inv.compare([_add_plain], {}, CATALOG)
_commit_apps = lambda s: {a for f in s["findings"] if f["id"] == "INV-02-commit" for a in f["divergent"]}  # noqa: E731
check(not _commit_apps(_sec_open) and not any(f["id"] == "INV-02-open" for f in _sec_open["findings"]),
      "an Add opener is not grouped with the commit buttons, and alone it is no finding")
check(_commit_apps(_sec_plain) == {"app-plain"}, "an Add that opens nothing is still grouped with the commit buttons")
# A disclosure (a fold title, a details summary) is no action, no overflow menu and never unclassified.
_sec_disc = inv.compare([_one_screen("app-fold", [_ctl("disclosure", "bespoke", "Done today"), _ctl("disclosure", "bespoke", "More options"),
                                                  _ctl("button", "vendored:button", "Save")])], {}, CATALOG)
check(not _sec_disc["findings"] and not _sec_disc["unclassified"],
      f"a disclosure is no action, no overflow menu and not unclassified -- {_sec_disc['findings']} {_sec_disc['unclassified']}")
_keyed = inv.compare([_two, _sel], REF, CATALOG)
check(_keyed["unclassified"] == [], f"a select with an option count is placed in its bucket, not unclassified -- {_keyed['unclassified']}")
_by = {f["id"]: f for f in _keyed["findings"]}
check(_by["INV-04-time-range-2-5"]["counts"] == {} and {r["rendering"]: r["apps"] for r in _by["INV-04-time-range-2-5"]["renderings"]}
      == {"segmented": ["app-two"], "select": ["app-sel"]} and _by["INV-04-time-range-2-5"]["divergent"] == ["app-sel"]
      and "INV-04-sort-2-5" not in _by and "INV-04-other-2-5" not in _by,
      f"INV-04: two groups on one screen stay distinct (the 3-way range, the 2-way sort), each in the 2-5 bucket -- {_by.get('INV-04-time-range-2-5')}")
_merged_ids = {f["id"] for f in inv.compare([_merged, _sel], REF, CATALOG)["findings"]}
check("INV-04-time-range-2-5" in _merged_ids,
      "an inventory with no `group` key still compares, as one group per component per screen (the pre-#1505 reading)")
_six = inv.compare([_one_screen("app-six", [_ctl("segmented", "vendored:segmented", f"Opt {i}", group="div#a") for i in range(4)]
                                + [_ctl("segmented", "vendored:segmented", f"Opt {i}", group="div#b") for i in range(4)])], REF, CATALOG)
_merged_six = inv.compare([_one_screen("app-six", [_ctl("segmented", "vendored:segmented", f"Opt {i}") for i in range(8)])], REF, CATALOG)
check(_six["findings"] == [] and [f["id"] for f in _merged_six["findings"]] == ["INV-04-other-6-plus"],
      "two 4-way groups are two 2-5 groups (design.md's segmented, no finding); the same eight merged would read as one 6+ group on a segmented control")
check(json.dumps(_keyed, sort_keys=True) == json.dumps(inv.compare([_sel, _two], REF, CATALOG), sort_keys=True),
      "option counts and group keys keep the output deterministic, whatever the input order")

# ---- unclassified text is never compared (INV-01 must not read a caption-shaped run as `body`) -----------------------------


def _text_screen(target: str, text: list) -> dict:
    return {"target": target, "run": "r", "source": "s", "screens": [{"id": "desktop-light-home", "inventory": {"unmeasured": None, "controls": [], "text": text}}]}


_variant = lambda px, w: {"family": "system-ui", "px": px, "weight": w, "runs": 1}  # noqa: E731
_unc = inv.compare([_text_screen("app-a", [{"role": "body", "runs": 1, "variants": [_variant(16, "400")]},
                                           {"role": "unclassified", "runs": 2, "variants": [_variant(12, "600"), _variant(20, "700")]}]),
                    _text_screen("app-b", [{"role": "body", "runs": 1, "variants": [_variant(16, "400")]},
                                           {"role": "unclassified", "runs": 1, "variants": [_variant(14, "600")]}])], REF, CATALOG)
check(_unc["findings"] == [], f"unclassified text is left out of INV-01: apps that agree on `body` raise nothing -- {[f['id'] for f in _unc['findings']]}")

# ---- a Settings row opens a setting; an action row goes somewhere ---------------------------------------------------------

check(inv.action_of({"label": "Theme", "kind": "button", "component": inv.SETTING_COMPONENT, "opens": True}) == ("setting open", None)
      and inv.action_of({"label": "x", "kind": "button", "component": inv.SETTING_COMPONENT, "navigates": True}) == ("setting open", None),
      "a vendored settings-group row is the setting-open action, whatever its label or whether the capture marked it navigating")
check(inv.action_of({"label": "Context filter", "kind": "button", "component": "bespoke", "navigates": True}) == ("row open", None)
      and inv.action_of({"label": "x", "kind": "button", "component": inv.ROW_COMPONENT}) == ("row open", None),
      "an action-row and any other navigating row stay the row-open action")


def _row_screen(target: str, controls: list) -> dict:
    return {"target": target, "run": "r", "source": "s", "screens": [{"id": "desktop-light-home", "inventory": {"unmeasured": None, "controls": controls, "text": []}}]}


def _row(component: str, kind: str = "button", px: int = 16, **extra) -> dict:
    return {"key": "k", "kind": kind, "component": component, "role": "button", "label": "x", "family": "system-ui", "px": px, "weight": "400", "n": 1, **extra}


_both = inv.compare([_row_screen("app-a", [_row(inv.SETTING_COMPONENT, opens=True), _row(inv.ROW_COMPONENT)]),
                     _row_screen("app-b", [_row(inv.SETTING_COMPONENT, opens=True), _row(inv.ROW_COMPONENT)])], REF, CATALOG + ["settings-group"])
check([f for f in _both["findings"] if f["class"] == "INV-02"] == [],
      f"a settings-group row and an action-row in the same app no longer read as two renderings of one action: {[f['id'] for f in _both['findings']]}")
_split = inv.compare([_row_screen("app-a", [_row(inv.SETTING_COMPONENT, opens=True)]),
                      _row_screen("app-b", [_row(inv.SETTING_COMPONENT, opens=True, px=14)]),
                      _row_screen("app-c", [_row(inv.ROW_COMPONENT)]),
                      _row_screen("app-d", [_row("bespoke", navigates=True)])], REF, CATALOG + ["settings-group"])
_ids = {f["id"]: f["divergent"] for f in _split["findings"] if f["class"] == "INV-02"}
check(_ids == {"INV-02-setting-open": ["app-a", "app-b"], "INV-02-row-open": ["app-d"]},
      f"two renderings of the same setting-open or row-open action still fail INV-02, each under its own action: {_ids}")

# ---- the inventory sweep (fleet-config#1501): stable ids, reader answers, rows, capture + report legs -------------------

from design_review import classify, cli, fleet_inventory  # noqa: E402
from design_review import inventory_sweep as isw  # noqa: E402

unc = {(u["app"], u["reason"]): u for u in sec["unclassified"]}
ids = [u["id"] for u in sec["unclassified"]]
check(all(len(i) == 14 and i.startswith("u-") for i in ids) and len(set(ids)) == len(ids)
      and ids == [u["id"] for u in third["unclassified"]],
      f"every unclassified entry has a distinct stable id, the same in any input order: {ids}")
east_sel, north_word, south_long = (unc[("app-east", inv.R_NO_OPTIONS)], unc[("app-north", inv.R_SHORT_NO_WORD)],
                                    unc[("app-south", inv.R_LONG_LABEL)])

# validate: the valid answers kept, each bad one dropped with a reason that names no label
entries = sec["unclassified"]
good = {"app": "app-east", "answers": [{"id": east_sel["id"], "options": 7, "kind": "select"}]}
got, probs = classify.validate(json.dumps(good), "app-east", classify.entries_for(sec, "app-east"))
check(got == {east_sel["id"]: {"options": 7, "kind": "select"}} and probs == [], f"a well-formed option-count answer is kept: {got} {probs}")
bad = {"answers": [{"id": "u-000000000000", "action": "commit"}, {"id": north_word["id"], "action": "frobnicate"},
                   {"id": north_word["id"], "options": 3}, {"id": east_sel["id"], "options": 0},
                   {"id": east_sel["id"], "action": "commit"}, {"id": south_long["id"], "action": "none"},
                   {"id": south_long["id"], "action": "commit"}, {"id": north_word["id"], "action": "commit"}]}
got, probs = classify.validate(json.dumps(bad), "app-x", entries)
check(got == {south_long["id"]: {"action": None}, north_word["id"]: {"action": "commit"}} and len(probs) == 6,
      f"unknown id, off-vocabulary action, wrong field, non-positive count and a second answer are dropped: {got} {probs}")
check(not [p for p in probs for w in CAPTURED if w in p], "a dropped answer's reason names ids only, never a label")
check(classify.validate("not json", "a", entries)[0] == {} and classify.validate('{"app": "app-north", "answers": []}', "app-east", entries)[1],
      "an unreadable file or another app's answers answer nothing")

# compare with the answers: answered entries leave `unclassified` and are compared as if the DOM had decided them
answers = {east_sel["id"]: {"options": 7, "kind": "select"}, north_word["id"]: {"action": "commit"}, south_long["id"]: {"action": None}}
ans = inv.compare(_apps(), REF, CATALOG, None, targets=list(APPS) + ["app-west"], classified=answers)
ans_by = {f["id"]: f for f in ans["findings"]}
check(ans["unclassified"] == [] and {a["target"]: a["classified"] for a in ans["apps"]} == {"app-east": 2, "app-north": 1, "app-south": 1},
      f"every answered entry left the unclassified list and is counted per app: {ans['unclassified']} {ans['apps']}")
check("app-east" in {a for r in ans_by["INV-04-other-6-plus"]["renderings"] for a in r["apps"]}
      and "app-east" not in ans_by["INV-04-other-6-plus"]["divergent"],
      "a select answered with 7 options joins the 6+ bucket on design.md's control, so it does not diverge")
check("app-north" in {a for r in ans_by["INV-02-commit"]["renderings"] for a in r["apps"]},
      "a control answered `commit` is compared with the other commit renderings")
check({f["id"] for f in sec["findings"]} <= set(ans_by) and json.dumps(ans) == json.dumps(
          inv.compare(shuffled, REF, list(reversed(CATALOG)), None, targets=["app-west"] + list(reversed(APPS)), classified=answers)),
      "answers add renderings, never drop a finding, and the result stays byte-identical in any input order")
check(json.dumps(inv.compare(_apps(), REF, CATALOG, None, targets=list(APPS) + ["app-west"], classified={})) == json.dumps(sec),
      "no answers -> the comparison is exactly what it was")

# the reader prompt: local only, deterministic, every entry with its question and screenshot
shots = {"desktop-light-home": "C:/run/shots/desktop-light-home.png"}
p1 = classify.prompt("app-east", classify.entries_for(sec, "app-east"), shots, "C:/sweep/classify-app-east.json")
check(p1 == classify.prompt("app-east", classify.entries_for(sec, "app-east"), shots, "C:/sweep/classify-app-east.json")
      and east_sel["id"] in p1 and "C:/sweep/classify-app-east.json" in p1 and "how many options" in p1,
      "the prompt is deterministic and names each entry's id, its question and the answers path")
check(("desktop-light-home.png" in p1) == (east_sel["screen"] == "desktop-light-home") and "leave this entry out" in
      classify.prompt("app-east", classify.entries_for(sec, "app-east"), {}, "x"),
      "an entry with no screenshot tells the reader to leave it out, never to guess")

# rows, the repeat check and the summary
h = isw.inventory_hash(fixtures["app-east"])
check(h and h == isw.inventory_hash(json.loads(json.dumps(fixtures["app-east"]))) and isw.inventory_hash(None) is None
      and h != isw.inventory_hash(fixtures["app-north"]), "the inventory hash is stable, per app, and None with no inventory")
check([isw.repeat_state(p, c, d) for p, c, d in (
          (None, "abc", h), ({"commit": "abc", "hash": h}, "abc", h), ({"commit": "abc", "hash": "x"}, "abc", h),
          ({"commit": "old", "hash": h}, "abc", h), ({"commit": "abc", "hash": h}, "abc", None))]
      == ["first", "identical", "changed", "commit changed", "unmeasured"],
      "repeat: first / identical / changed at one commit / commit changed / unmeasured, never identical across commits")
row_doc = {"overlay_coverage": {"status": "measured", "not_walked_count": 0},
           "surface_ids": {"status": "measured", "map": {"file": "docs/ux-surfaces.yaml", "entries": 12, "error": None}, "never_walked": ["sheet.a"]},
           "e2e": {"unmeasured": None, "warning": None, "surfaces": ["a", "b"], "tree": {"state": "restore_failed"}}}
r_ok = isw.app_row({"target": "app-east", "unmeasured": None, "commit": "abc"}, row_doc, fixtures["app-east"])
r_unm = isw.app_row({"target": "app-x", "unmeasured": "SYNTHETIC_UNDECLARED", "commit": None},
                    {"overlay_coverage": {"status": "unknown"}, "surface_ids": {"status": "unknown", "map": None, "never_walked": None}}, None)
check((r_ok["surfaces"], r_ok["never_walked"], r_ok["not_walked"], r_ok["e2e"], r_ok["e2e_surfaces"], r_ok["screens"], r_ok["e2e_tree"])
      == (12, 1, 0, "ok", 2, 2, "restore_failed"),
      f"an adopted app's row: map entries, never walked, NOT_WALKED overlays, e2e outcome, screens: {r_ok}")
check((r_unm["surfaces"], r_unm["never_walked"], r_unm["not_walked"], r_unm["e2e"], r_unm["screens"]) == (None, None, None, "not run", None),
      "an unmeasured app's counts are unknown (None), never 0")
_partial = [isw.app_row({"target": "app-east", "unmeasured": None, "commit": "abc"},
                        {**row_doc, "e2e": {**row_doc["e2e"], **e2e}}, fixtures["app-east"])["e2e"]
            for e2e in ({"timed_out": True, "returncode": 1}, {"timed_out": False, "returncode": 2}, {"timed_out": False, "returncode": 0})]
check(_partial == ["E2E_TIMEOUT_AFTER_CAPTURE", "E2E_FAILED_AFTER_CAPTURE", "ok"],
      f"a suite killed, or exiting non-zero, after capturing is its own e2e word, never ok: {_partial}")
check([isw.repeat_state({"commit": "abc", "hash": h}, "abc", h, partial=True), isw.repeat_state(None, "abc", h, partial=True),
       isw.repeat_state({"commit": "abc", "hash": h}, "abc", None, partial=True)] == ["partial", "partial", "unmeasured"]
      and isw.is_partial("E2E_TIMEOUT_AFTER_CAPTURE") and isw.is_partial("E2E_FAILED_AFTER_CAPTURE") and not isw.is_partial("ok"),
      "repeat: a partial capture is `partial`, never compared as identical or changed")
summ = isw.summary(sec)
check([i["id"] for i in summ["by_role"]] == ["INV-01-caption", "INV-01-heading-4", "INV-01-secondary"]
      and [i["id"] for i in summ["by_action"]] == ["INV-02-commit", "INV-02-destructive"]
      and summ["per_app"]["app-east"] == {"INV-01": 2, "INV-02": 2, "INV-03": 1, "INV-04": 1, "total": 6}
      and sum(c["total"] for c in summ["per_app"].values()) == sum(len(f["divergent"]) for f in sec["findings"]),
      f"the summary groups by role and action and counts divergences per app: {summ['per_app']}")

# the two legs end to end, on fixture runs with a fake filing layer
capture.utc_now = lambda: FIXED_NOW
runs = WORK / "runs"
sweep_docs = {}
for t in APPS:
    rd = runs / t / "20261018T000000Z"
    rd.mkdir(parents=True)
    m = _metrics(t)
    for s in m["screens"]:
        s["screenshot"] = f"{s['id']}.png"
    (rd / "metrics.json").write_text(json.dumps(m), encoding="utf-8")
    d = json.loads(json.dumps(compliant))
    d.update(target=t, commit="c0ffee0", e2e={"unmeasured": None, "warning": None, "surfaces": ["home"]},
             overlay_coverage={"status": "measured", "not_walked_count": 0},
             surface_ids={"status": "measured", "no_id": [], "walked": 3,
                          "map": {"file": "docs/ux-surfaces.yaml", "entries": 3, "error": None},
                          "never_walked": ["sheet.fixture"] if t == "app-north" else []})
    (rd / "evaluate.json").write_text(json.dumps(d), encoding="utf-8")
    sweep_docs[t] = (rd, d)


def _sweep_review(name: str, table: dict) -> dict:
    rd, d = sweep_docs[name]
    r = _review(name, table)
    r["row"].update(run_dir=str(rd), run_id=rd.name, commit="c0ffee0")
    return {**r, "doc": json.loads(json.dumps(d))}


sweep_sent: list = []
fake = {"fetch": lambda r, k: (sweep_sent.append(("fetch", r)), {"number": None, "body": ""})[1], "today": "2026-10-18",
        "catalog": {"components": {c: {} for c in CATALOG}, "error": None}}
cap_dir = WORK / "sweep" / "20261018T120000Z"
cap_dir.mkdir(parents=True)
cap = fleet_inventory.run_inventory_capture(rubric, specs, ["desktop"], projects, out_dir=cap_dir, reviewer=_sweep_review, **fake)
sw = cap["inventory_sweep"]
check(sw["phase"] == "capture" and [a["repeat"] for a in sw["apps"]] == ["first"] * 3
      and [(a["surfaces"], a["not_walked"]) for a in sw["apps"]] == [(3, 0)] * 3
      and {a["target"]: a["never_walked"] for a in sw["apps"]} == {"app-north": 1, "app-south": 0, "app-east": 0},
      f"capture: one row per app with its surface count, NOT_WALKED 0 and the repeat check (first run): {sw['apps']}")
check(sorted(sw["classification"]) == ["app-east", "app-north", "app-south"]
      and all((cap_dir / f"classify-{t}.md").is_file() for t in sw["classification"])
      and (cap_dir / fleet_inventory.MANIFEST).is_file() and cap["filing"]["mode"] == "dry-run",
      "capture writes the manifest and one reader prompt per app with unclassified controls, and files nothing")
check(str(sweep_docs["app-east"][0] / "shots" / f"{east_sel['screen']}.png") in (cap_dir / "classify-app-east.md").read_text(encoding="utf-8"),
      "the prompt names each screenshot by its absolute path under the run's shots/ directory, so a reader can open it")
check("**SURF-02** (P2, app)" in (cap_dir / "issue-app-north.md").read_text(encoding="utf-8")
      and "SURF-0" not in (cap_dir / "issue-app-east.md").read_text(encoding="utf-8"),
      "the sweep's app bodies carry the surface-map line where a map entry was never walked, and only there")
again_dir = WORK / "sweep" / "20261018T130000Z"
again_dir.mkdir(parents=True)
again_cap = fleet_inventory.run_inventory_capture(rubric, specs, ["desktop"], projects, out_dir=again_dir, reviewer=_sweep_review, **fake)
check([a["repeat"] for a in again_cap["inventory_sweep"]["apps"]] == ["identical"] * 3,
      "a re-run on unchanged trees gives identical inventories for every app, and the sweep says so")

(cap_dir / "classify-app-east.json").write_text(json.dumps({"app": "app-east", "answers": [{"id": east_sel["id"], "options": 7}]}), encoding="utf-8")
(cap_dir / "classify-app-north.json").write_text(json.dumps({"app": "app-north", "answers": [
    {"id": north_word["id"], "action": "commit"}, {"id": "u-ffffffffffff", "action": "commit"}]}), encoding="utf-8")
west_projects = WORK / "projects-west.toml"
west_projects.write_text(projects.read_text(encoding="utf-8") + f'[app-west]\ncwd_prefix = "{(WORK / "app-west").as_posix()}"\nwebapp_port = 9\n', encoding="utf-8")
rep_dig = fleet_inventory.run_inventory_report(rubric, specs, cap_dir, west_projects, upsert=lambda *a: sweep_sent.append(("upsert",)), **fake)
rs = rep_dig["inventory_sweep"]
check(rs["phase"] == "report" and {a["target"]: (a["classified"], a["unclassified"]) for a in rs["apps"] if a["target"] in APPS}
      == {"app-east": (2, 0), "app-north": (1, 0), "app-south": (0, 1)},
      f"report: the valid answers are applied per app, the unanswered app keeps its entry: {rs['apps']}")
check(rs["classification"]["app-north"]["problems"] == ["answer 1: unknown id 'u-ffffffffffff'"]
      and rs["classification"]["app-south"]["problems"] == ["no answers file: every entry stays unclassified"],
      f"a dropped answer and a missing answers file are reported, not silent: {rs['classification']}")
west = next(a for a in rep_dig["apps"] if a["target"] == "app-west")
check(west["unmeasured"] == fleet_inventory.NOT_IN_SWEEP and next(a for a in rs["apps"] if a["target"] == "app-west")["surfaces"] is None,
      "an app the capture never measured is unmeasured in the report, its counts unknown, never clean")
check(not any(s[0] == "upsert" for s in sweep_sent), f"a dry-run report sends nothing: {sweep_sent}")
sweep_bodies = [p.read_text(encoding="utf-8") for p in cap_dir.glob("issue-*.md")]
sweep_leaks = [w for b in sweep_bodies for w in CAPTURED if w in b]
check(not sweep_leaks and not any("shots" in b for b in sweep_bodies), f"no body carries a label, key or screenshot path: {sweep_leaks[:3]}")
check('id="inventory-sweep"' in (cap_dir / fleet.DIGEST_HTML).read_text(encoding="utf-8")
      and json.loads((cap_dir / fleet.DIGEST_JSON).read_text(encoding="utf-8"))["inventory_sweep"]["phase"] == "report",
      "the rebuilt digest carries the sweep section on the page and in the JSON")
capture.utc_now = _real_now

# the CLI refuses an inventory capture that would file, and a report with no capture
try:
    cli.main(["fleet", "--inventory", "--file"])
    refused = False
except SystemExit as exc:
    refused = exc.code == 2
check(refused, "`fleet --inventory --file` is refused: filing waits for the report leg")
empty_dir = WORK / "no-sweep"
empty_dir.mkdir()
check(cli.main(["fleet-report", str(empty_dir), "--projects-toml", str(projects)]) == 2, "fleet-report without a capture manifest exits 2")

# ---- INV-03's exception list: app-owned shapes are exempt, anything else still diverges ---------------

from design_review import inv03_exempt  # noqa: E402


def _bespoke_app(target: str, *keys: str) -> dict:
    controls = [{"key": k, "kind": "button", "component": "bespoke", "role": "button", "label": "x", "family": "system-ui",
                 "px": 14, "weight": "600", "n": 2} for k in keys]
    return inv.app_inventory(target, {"screens": [{"id": "s1", "metrics": {"inventory": {"controls": controls, "text": []}}}]})


only_listed = inv.compare([_bespoke_app("folder-explorer", "button.list-row", "button#scopePill")], REF, CATALOG)
check(not [f for f in only_listed["findings"] if f["class"] == "INV-03"] and only_listed["counts"]["INV-03"] == 0,
      f"INV-03: a listed shape in its own app is no finding: {only_listed['findings']}")
check(only_listed.get("exempt") == [{"shape": "data row", "app": "folder-explorer", "count": 2},
                                    {"shape": "scope pill", "app": "folder-explorer", "count": 2}],
      f"INV-03: the listed shapes are reported as exempt, counted per control: {only_listed.get('exempt')}")

mixed = inv.compare([_bespoke_app("folder-explorer", "button.list-row", "button.save-btn")], REF, CATALOG)
mixed_f = [f for f in mixed["findings"] if f["class"] == "INV-03"]
check(len(mixed_f) == 1 and mixed_f[0]["counts"] == {"folder-explorer": 2} and "reopens" not in mixed_f[0],
      f"INV-03: an unlisted bespoke button still diverges, and only it is counted: {mixed_f}")
check(mixed["exempt"] == [{"shape": "data row", "app": "folder-explorer", "count": 2}],
      "INV-03: the same app's listed shape is exempt beside the unlisted one")

second = inv.compare([_bespoke_app("folder-explorer", "button.list-row"), _bespoke_app("app-north", "button.list-row")], REF, CATALOG)
second_f = [f for f in second["findings"] if f["class"] == "INV-03"]
check(len(second_f) == 1 and second_f[0]["divergent"] == ["app-north"]
      and second_f[0]["reopens"] == [{"shape": "data row", "owner": "folder-explorer"}],
      f"INV-03: a listed class in a second app diverges and reopens the decision: {second_f}")
second_line = inv.detail(second_f[0])
check("reopens the decision on the data row, listed for folder-explorer" in second_line and "list-row" not in second_line,
      f"INV-03: the line names the shape and owner, never the control key: {second_line}")
check("exempt" in inv.render_section(second) and "folder-explorer data row 2" in inv.render_section(second),
      "INV-03: the Inventory section lists what it left out")
check("exempt" not in sec and all("reopens" not in f for f in sec["findings"]),
      "INV-03: with no listed shape in the inventories the section is what it was before")

glyph = _bespoke_app("facilitation-suite", "button.mp-pin")
glyph["screens"][0]["inventory"]["controls"][0]["kind"] = "icon-button"
pins = inv.compare([glyph], REF, CATALOG)
check(pins["counts"]["INV-03"] == 0 and pins.get("exempt") == [{"shape": "map pin", "app": "facilitation-suite", "count": 2}],
      f"INV-03: a listed shape that renders only a glyph is exempt too: {pins.get('exempt')}")

# the documented table and the code list are one list
core_doc = (REPO / "docs" / "skills" / "design-review-core.md").read_text(encoding="utf-8")
doc_rows = {(m.group(1), m.group(2)): tuple(k.strip("` ") for k in m.group(3).split(","))
            for m in re.finditer(r"^\| (.+?) \((.+?)\) \| (.+?) \|$", core_doc, re.M) if m.group(1) != "Shape"}
code_rows = {(e.shape, e.app): e.keys for e in inv03_exempt.EXEMPT_SHAPES}
check(doc_rows == code_rows, f"INV-03: docs/skills/design-review-core.md lists exactly EXEMPT_SHAPES: {set(doc_rows) ^ set(code_rows)}")
check(len(code_rows) == len(inv03_exempt.EXEMPT_SHAPES), "INV-03: one listing per (shape, app), so none hides another in the table check")

_h.report_and_exit("test_design_inventory", skip_code=SKIP_EXIT)
