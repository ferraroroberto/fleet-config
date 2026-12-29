"""Unit tests for design_lint's vendored byte-compare, sibling duplicate detection, the shipped-spec smoke, accepted exceptions (fleet-config#836), the retired range-tab (fleet-config#1407) and the use of a vendored component's markup and classes.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/unit/design_lint/test_vendored_and_exceptions.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
from pathlib import Path

from _suite import _h, check  # noqa: E402

# isort: split
import design_lint as dl  # noqa: E402
from design_lint.opt_in import OPT_IN_CONTRACTS  # noqa: E402
from design_lint_support import (  # noqa: E402
    APP_ICON_INDEX,
    GOOD_CSS,
    HIT_SPEC_940,
    PRE_MODAL_HTML,
    legacy_files,
)
from throwaway_dir import remove_dir, throwaway_dir  # noqa: E402

# ---- vendored byte-compare ----

scaffold = Path(throwaway_dir("dl-scaf-"))
approot = Path(throwaway_dir("dl-app-"))
try:
    ref = scaffold / "app/webapp/static/_vendored/switch"
    ref.mkdir(parents=True)
    (ref / "switch.css").write_text(".toggle{}", encoding="utf-8")
    (ref / "switch.js").write_text("export function switchEl(){}", encoding="utf-8")
    ref2 = scaffold / "app/webapp/static/_vendored/card"
    ref2.mkdir(parents=True)
    (ref2 / "card.css").write_text(".card{}", encoding="utf-8")

    mine = approot / "app/webapp/static/_vendored/switch"
    mine.mkdir(parents=True)
    (mine / "switch.css").write_text(".toggle{}", encoding="utf-8")       # identical
    (mine / "switch.js").write_text("export function forked(){}", encoding="utf-8")  # forked

    res = dl.vendored(approot, scaffold)
    comps = res["components"]
    check(comps["switch"]["status"] == "FORKED", "edited vendored file -> FORKED")
    check(comps["switch"]["files"]["switch.css"] == "IDENTICAL", "byte-identical file detected")
    check(comps["switch"]["files"]["switch.js"] == "FORKED", "diverged file flagged FORKED")
    check(comps["card"]["status"] == "NOT_ADOPTED", "component absent from app -> NOT_ADOPTED")
finally:
    remove_dir(scaffold)
    remove_dir(approot)


# ---- grouped _vendored/: either side may group components, and history follows ----

_gs = Path(throwaway_dir("dl-grpscaf-"))
_ga = Path(throwaway_dir("dl-grpapp-"))
try:
    _old = _gs / "app/webapp/static/_vendored/nav"
    _old.mkdir(parents=True)
    (_old / "nav-tabs.css").write_text(".old{}", encoding="utf-8")
    _git = ["git", "-C", str(_gs), "-c", f"core.hooksPath={_gs / 'no-hooks'}", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for _args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "flat"]):
        subprocess.run([*_git, *_args], check=True, capture_output=True)
    _new = _gs / "app/webapp/static/_vendored/shell/nav"
    _new.parent.mkdir(parents=True)
    _old.rename(_new)
    (_new / "nav-tabs.css").write_text(".new{}", encoding="utf-8")
    for _args in (["add", "-A"], ["commit", "-q", "-m", "grouped"]):
        subprocess.run([*_git, *_args], check=True, capture_output=True)

    _mine = _ga / "app/webapp/static/_vendored/nav"
    _mine.mkdir(parents=True)
    (_mine / "nav-tabs.css").write_text(".old{}", encoding="utf-8")  # the pre-grouping copy
    subprocess.run(["git", "-C", str(_ga), "init", "-q"], check=True, capture_output=True)
    _entry = dl.vendored(_ga, _gs)["components"]["nav"]
    check(_entry["status"] == "FORKED", "a flat app copy is compared with the grouped scaffold one")
    check(_entry["copy_state"]["nav-tabs.css"]["state"] == "behind",
          "a copy from before the grouping reads as behind, not edited")

    _grouped = _ga / "app/webapp/static/_vendored/shell/nav"
    _grouped.parent.mkdir(parents=True)
    _mine.rename(_grouped)
    (_grouped / "nav-tabs.css").write_text(".new{}", encoding="utf-8")
    check(dl.vendored(_ga, _gs)["components"]["nav"]["status"] == "IDENTICAL", "a grouped app copy is found")
finally:
    remove_dir(_gs)
    remove_dir(_ga)


# ---- vendored icons-sprite: per-symbol compare, not whole-file (#284 finding 4) ----

_spr_scaf = Path(throwaway_dir("dl-sprscaf-"))
_spr_app = Path(throwaway_dir("dl-sprapp-"))
try:
    _sref = _spr_scaf / "app/webapp/static/_vendored/icons"
    _sref.mkdir(parents=True)
    (_sref / "icons-sprite.html").write_text(
        '<symbol id="i-home"><path d="M0 0"/></symbol>'
        '<symbol id="i-star"><path d="M1 1"/></symbol>',
        encoding="utf-8")

    _sapp = _spr_app / "app/webapp/static/_vendored/icons"
    _sapp.mkdir(parents=True)
    # trimmed subset, byte-identical to the scaffold's matching symbol
    (_sapp / "icons-sprite.html").write_text(
        '<symbol id="i-home"><path d="M0 0"/></symbol>', encoding="utf-8")

    _sres = dl.vendored(_spr_app, _spr_scaf)
    check(_sres["components"]["icons"]["files"]["icons-sprite.html"] == "IDENTICAL (trimmed)",
          "trimmed-but-identical sprite subset -> IDENTICAL (trimmed), not FORKED")
    check(_sres["components"]["icons"]["status"] == "IDENTICAL",
          "a trimmed-identical sprite doesn't fork the whole icons component")

    # a hand-edited symbol IS a genuine fork
    (_sapp / "icons-sprite.html").write_text(
        '<symbol id="i-home"><path d="M9 9"/></symbol>', encoding="utf-8")
    _sres2 = dl.vendored(_spr_app, _spr_scaf)
    check(_sres2["components"]["icons"]["files"]["icons-sprite.html"] == "FORKED",
          "a hand-edited symbol is still genuinely FORKED")

    # untrimmed, fully identical set — no "(trimmed)" suffix
    (_sapp / "icons-sprite.html").write_text(
        '<symbol id="i-home"><path d="M0 0"/></symbol>'
        '<symbol id="i-star"><path d="M1 1"/></symbol>',
        encoding="utf-8")
    _sres3 = dl.vendored(_spr_app, _spr_scaf)
    check(_sres3["components"]["icons"]["files"]["icons-sprite.html"] == "IDENTICAL",
          "a full, untrimmed identical set reports plain IDENTICAL")

    # app-only symbol absent from the reference (local-llm-hub scenario, #389):
    # every shared symbol is byte-identical, but the app also vendors a
    # glyph the reference sprite never had -> still IDENTICAL (trimmed),
    # not FORKED, since the extra symbol isn't drift by itself.
    (_sapp / "icons-sprite.html").write_text(
        '<symbol id="i-home"><path d="M0 0"/></symbol>'
        '<symbol id="i-only-in-app"><path d="M2 2"/></symbol>',
        encoding="utf-8")
    _sres4 = dl.vendored(_spr_app, _spr_scaf)
    check(_sres4["components"]["icons"]["files"]["icons-sprite.html"] == "IDENTICAL (trimmed)",
          "app-only symbol absent from reference -> IDENTICAL (trimmed), not FORKED (#389)")
    check(_sres4["components"]["icons"]["status"] == "IDENTICAL",
          "an app-only extra symbol doesn't fork the whole icons component (#389)")

    # a genuinely different shared symbol must still fork, even with an
    # unrelated app-only extra symbol present alongside it.
    (_sapp / "icons-sprite.html").write_text(
        '<symbol id="i-home"><path d="M9 9"/></symbol>'
        '<symbol id="i-only-in-app"><path d="M2 2"/></symbol>',
        encoding="utf-8")
    _sres5 = dl.vendored(_spr_app, _spr_scaf)
    check(_sres5["components"]["icons"]["files"]["icons-sprite.html"] == "FORKED",
          "a genuinely-diverged shared symbol still forks, even alongside an app-only extra (#389)")
finally:
    remove_dir(_spr_scaf)
    remove_dir(_spr_app)


# ---- vendored-root discovery: non-scaffold static layouts (fleet-config#291, #292) ----

for _layout_name, _static_prefix in (("app_web/static", "app_web/static"),  # local-llm-hub (#291)
                                       ("app/static", "app/static")):        # grocery (#292)
    _scaf = Path(throwaway_dir("dl-scaf2-"))
    _app = Path(throwaway_dir("dl-app2-"))
    try:
        _ref = _scaf / "app/webapp/static/_vendored/switch"
        _ref.mkdir(parents=True)
        (_ref / "switch.css").write_text(".toggle{}", encoding="utf-8")

        _mine = _app / _static_prefix / "_vendored/switch"
        _mine.mkdir(parents=True)
        (_mine / "switch.css").write_text(".toggle{}", encoding="utf-8")

        _res = dl.vendored(_app, _scaf)
        check(_res["app_has_vendored_dir"] is True,
              f"{_layout_name}: discovered without the hardcoded app/webapp/static/ prefix")
        check(_res["components"]["switch"]["status"] == "IDENTICAL",
              f"{_layout_name}: byte-identical vendored copy reports IDENTICAL, not NOT_ADOPTED")
    finally:
        remove_dir(_scaf)
        remove_dir(_app)

# a second `_vendored` copy elsewhere is not the app's: the scaffold layout wins over an
# alphabetically earlier `app/player/static`, and else the static dir holding the app shell (#1087)
for _case, _dirs, _want in (
        ("scaffold layout over app/player", {"app/player/static": False, "app/webapp/static": False}, "app/webapp/static"),
        ("the shell's static dir over a bare one", {"web/a/static": False, "web/b/static": True}, "web/b/static")):
    _app = Path(throwaway_dir("dl-app3-"))
    try:
        for _d, _shell in _dirs.items():
            (_app / _d / "_vendored/switch").mkdir(parents=True)
            if _shell:
                (_app / _d / "index.html").write_text("<!doctype html>", encoding="utf-8")
        _found = dl.find_vendored_root(_app)
        check(_found is not None and _found.relative_to(_app).as_posix() == f"{_want}/_vendored",
              f"vendored root: {_case} -> {_want} -- {_found}")
    finally:
        remove_dir(_app)

# nav-contract provenance follows the same discovery, not just the vendored lens (#291)
_t = Path(throwaway_dir("dl-nav2-"))
try:
    (_t / "s.css").write_text(GOOD_CSS, encoding="utf-8")
    _vend = _t / "app_web/static/_vendored/nav"
    _vend.mkdir(parents=True)
    (_vend / "nav-tabs.css").write_text("/* vendored */", encoding="utf-8")
    _out = {c["id"]: c for c in dl.contracts(_t, [_t / "s.css"], [], [], {})}
    check(_out["nav-contract"]["status"] == "PASS", "app_web/static layout: nav signals + shell PASS")
    check("vendored" in _out["nav-contract"]["detail"],
          "app_web/static layout: nav-contract provenance reads vendored, not hand-carried (#291)")
finally:
    remove_dir(_t)


# ---- sibling duplicate detection ----

sib = Path(throwaway_dir("dl-sib-"))
try:
    (sib / "a.js").write_text(
        "function schedule(ms) {}\nexport function unique1() {}\n", encoding="utf-8")
    (sib / "b.js").write_text(
        "function schedule(ms) {}\nconst fmtW = (v) => v;\n"
        "/* function schedule(fake) {} */\n", encoding="utf-8")
    (sib / "c.js").write_text("const fmtW = () => 0;\nfunction init() {}\n", encoding="utf-8")
    dupes = dl.siblings(sib, [sib / "a.js", sib / "b.js", sib / "c.js"])
    names = {d["name"] for d in dupes}
    check("schedule" in names, "same-name function across 2 files flagged (the #369 case)")
    check("fmtW" in names, "const-arrow duplicates flagged")
    check("unique1" not in names, "single-file definition not flagged")
    check("init" not in names, "stoplist name ignored")
    sched = next(d for d in dupes if d["name"] == "schedule")
    check(len(sched["sites"]) == 2, "commented-out definition not counted")
finally:
    remove_dir(sib)


# ---- real-spec smoke: the shipped design.md parses and carries v2 groups ----

real_spec = Path(__file__).resolve().parent.parent.parent.parent / "design.md"   # the repo's own spec, so a branch checks its own edit
if real_spec.is_file():
    parsed = dl.parse_spec(real_spec.read_text(encoding="utf-8", errors="replace"))
    check(parsed.get("colors.canvas") == "#ffffff", "real design.md: canvas parses")
    check(parsed.get("components.switch.trackOn") == parsed.get("colors.accent-fill"),
          "real design.md: switch trackOn resolves to accent-fill (the accent decision, #1200)")
    check(parsed.get("icons.size.nav-tab") == "20px",
          "real design.md: nav-tab icon step is the phone-validated 20px")
    check((parsed.get("colors.accent-soft") or "").startswith("color-mix("),
          "real design.md: accent-soft is the color-mix derivation (#296)")
    check(parsed.get("components.button-tint.backgroundColor")
          == parsed.get("colors.accent-soft"),
          "real design.md: button-tint fill resolves to accent-soft")
    check(parsed.get("components.button-ghost.backgroundColor") == "transparent",
          "real design.md: ghost = transparent (the settled vocabulary, #296)")

# host-identity-exempt: guards the live design spec on this machine, which only the real home holds
real_dark = Path.home() / ".claude" / "design.dark.md"
if real_dark.is_file():
    parsed_dark = dl.parse_spec(real_dark.read_text(encoding="utf-8", errors="replace"))
    check(parsed_dark.get("colors.canvas") == "#0d1117",
          "real design.dark.md: dark canvas parses (the dark theme-color meta, #290)")

source_spec = Path(__file__).resolve().parent.parent.parent.parent / "design.md"
parsed_source = dl.parse_spec(source_spec.read_text(encoding="utf-8", errors="replace"))
check(parsed_source.get("app-icon.generator") == "brand_gen"
      and parsed_source.get("app-icon.maskable") == "icon-512-maskable.png",
      "source design.md: app-icon family contract parses")


# ---- accepted exceptions: [[design.accepted]] in .fleet.toml (fleet-config#836) ----

ACCEPT_SPEC = """---
icons:
  size:
    inline: 16px
app-icon:
  generator: brand_gen
  apple: icon-180.png
  regular-small: icon-192.png
  regular-large: icon-512.png
  maskable: icon-512-maskable.png
  favicon: favicon.ico
---
"""
ICON_PATHS = ["static/icon-180.png", "static/icon-192.png", "static/icon-512.png",
              "static/icon-512-maskable.png", "static/favicon.ico"]
GENERATOR_DETAIL = "shared brand_gen.render_set generator not adopted"


def _git_repo(path: Path, files: dict[str, str]) -> None:
    for name, body in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(body, encoding="utf-8")
    # An empty hooksPath keeps the user's global commit hooks off a synthetic repo.
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", f"core.hooksPath={path / 'no-hooks'}", "-c", "user.name=t",
                  "-c", "user.email=t@t", "commit", "-qm", "init"]):
        subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


def lint_accepted(fleet_toml: str | None, index: str = APP_ICON_INDEX,
                  upstream: dict[str, str] | None = None,
                  linked_worktree: bool = False) -> dict:
    """Run the real `contracts` CLI on a legacy-generator app repo; return
    `{"rows": {id: row}, "warns": [accepted-exception details]}`.

    `linked_worktree` lints a `git worktree add` checkout of the app placed
    in another folder, with no upstream beside it."""
    base = Path(throwaway_dir("dl-acc-"))
    away = Path(throwaway_dir("dl-away-")) if linked_worktree else None
    try:
        app_files = {"index.html": index, **legacy_files}
        if fleet_toml is not None:
            app_files[".fleet.toml"] = fleet_toml
        (base / "app").mkdir()
        _git_repo(base / "app", app_files)
        if upstream is not None:
            (base / "upstream").mkdir()
            _git_repo(base / "upstream", upstream)
        app = base / "app"
        if away is not None:
            app = away / "checkout"
            subprocess.run(["git", "-C", str(base / "app"), "-c",
                            f"core.hooksPath={base / 'no-hooks'}", "worktree", "add",
                            "-q", "--detach", str(app)], check=True, capture_output=True)
        (base / "spec.md").write_text(ACCEPT_SPEC, encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            dl.main(["contracts", str(app), "--spec", str(base / "spec.md"),
                     "--spec-dark", str(base / "spec.md")])
        out = json.loads(buf.getvalue())
        return {"rows": {c["id"]: c for c in out if c["id"] != "accepted-exception"},
                "warns": [c["detail"] for c in out if c["id"] == "accepted-exception"]}
    finally:
        remove_dir(base)
        if away is not None:
            remove_dir(away)


def accepted_toml(**overrides: object) -> str:
    fields = {"check": "app-icon-family", "target": "index.html",
              "detail": GENERATOR_DETAIL, "reason": "copies of upstream's generated set",
              "record": "https://example.invalid/issues/23",
              "identical_to": "../upstream", "paths": ICON_PATHS}
    fields.update(overrides)
    lines = ["[[design.accepted]]"]
    lines += [f"{k} = {json.dumps(v)}" for k, v in fields.items() if v is not None]
    return "\n".join(lines) + "\n"


UPSTREAM_SAME = {p: legacy_files[p] for p in ICON_PATHS}

baseline = lint_accepted(None)
check(baseline["rows"]["app-icon-family"]["status"] == "FAIL"
      and baseline["rows"]["app-icon-family"]["detail"] == GENERATOR_DETAIL
      and not baseline["warns"],
      "no declaration -> the generator FAIL is raised exactly as before")

live = lint_accepted(accepted_toml(), upstream=UPSTREAM_SAME)
icon = live["rows"]["app-icon-family"]
check(icon["status"] == "ACCEPTED" and icon["detail"] == GENERATOR_DETAIL
      and icon.get("accepted", {}).get("raised_status") == "FAIL"
      and icon["accepted"]["reason"] == "copies of upstream's generated set"
      and "sha256 identical" in icon["accepted"]["verified"]
      and not live["warns"],
      "live exception with a passing sha256 assertion -> ACCEPTED, still listed, "
      "never dropped (#836)")

drifted = lint_accepted(accepted_toml(),
                        upstream={**UPSTREAM_SAME, "static/icon-512.png": "regenerated"})
icon = drifted["rows"]["app-icon-family"]
check(icon["status"] == "FAIL"
      and icon.get("exception", {}).get("state") == "verify-fail"
      and "static/icon-512.png" in icon["detail"],
      "upstream blob no longer identical -> the finding is re-raised with why")

gone = lint_accepted(accepted_toml())
icon = gone["rows"]["app-icon-family"]
check(icon["status"] == "FAIL"
      and icon.get("exception", {}).get("state") == "verify-unknown",
      "assertion that cannot be established (no upstream repo) -> re-raised, "
      "unknown is never accepted")

# `identical_to` names a sibling of the repo, so a linked worktree elsewhere (the
# update bot gates in one under the temp folder) looks beside the primary checkout.
moved = lint_accepted(accepted_toml(), upstream=UPSTREAM_SAME, linked_worktree=True)
check(moved["rows"]["app-icon-family"]["status"] == "ACCEPTED" and not moved["warns"],
      "linked worktree outside the fleet folder -> sibling found beside the primary")
moved_gone = lint_accepted(accepted_toml(), linked_worktree=True)
check(moved_gone["rows"]["app-icon-family"]["status"] == "FAIL"
      and moved_gone["rows"]["app-icon-family"].get("exception", {}).get("state")
      == "verify-unknown",
      "linked worktree with a genuinely missing sibling -> still raised")

unasserted = lint_accepted(accepted_toml(identical_to=None, paths=None))
icon = unasserted["rows"]["app-icon-family"]
check(icon["status"] == "ACCEPTED"
      and icon["accepted"]["verified"] == "no verifiable assertion declared",
      "exception without an assertion -> ACCEPTED, and says nothing was verified")

new_problem = lint_accepted(
    accepted_toml(), upstream=UPSTREAM_SAME,
    index='<head><link rel="manifest" href="/static/manifest.webmanifest">'
          '<link rel="icon" href="/static/favicon.ico"></head>')
check(new_problem["rows"]["app-icon-family"]["status"] == "FAIL"
      and any("matched no current" in w for w in new_problem["warns"]),
      "a new problem in the same check changes the detail -> FAIL re-raised and "
      "the stale declaration reported")

malformed = lint_accepted(accepted_toml(reason=None), upstream=UPSTREAM_SAME)
check(malformed["rows"]["app-icon-family"]["status"] == "FAIL"
      and any("missing reason" in w for w in malformed["warns"]),
      "declaration without a reason is ignored and reported, never applied")

half_assert = lint_accepted(accepted_toml(paths=None), upstream=UPSTREAM_SAME)
check(half_assert["rows"]["app-icon-family"]["status"] == "FAIL"
      and any("identical_to and paths go together" in w for w in half_assert["warns"]),
      "identical_to without paths is ignored and reported")

broken = lint_accepted("[[design.accepted]\n")
check(broken["rows"]["app-icon-family"]["status"] == "FAIL"
      and any("could not read .fleet.toml" in w for w in broken["warns"]),
      "unparseable .fleet.toml -> findings raised, the read failure reported")

# a [design] table with no [[design.accepted]] array (e.g. only [design.review],
# as parking-manager declares) is not malformed -> no accepted-exception WARN
# (fleet-config#1061)
review_only = lint_accepted("[design.review]\nsomething = true\n")
check(review_only["rows"]["app-icon-family"]["status"] == "FAIL"
      and not review_only["warns"],
      "[design] present without [[design.accepted]] -> no accepted-exception WARN")

# a modal-header FAIL is acceptable: its evidence names the dialog's file, so
# `target` matches (fleet-config#953 — it once carried evidence: null)
modal_raised = lint_accepted(None, index=PRE_MODAL_HTML)["rows"]["modal-header"]
check(modal_raised["status"] == "FAIL"
      and (modal_raised["evidence"] or "").startswith("index.html:"),
      "modal-header FAIL carries the dialog's file:line as evidence")
modal_accepted = lint_accepted(
    accepted_toml(check="modal-header", target="index.html",
                  detail=modal_raised["detail"], identical_to=None, paths=None),
    index=PRE_MODAL_HTML)
check(modal_accepted["rows"]["modal-header"]["status"] == "ACCEPTED"
      and not modal_accepted["warns"],
      "a modal-header FAIL is accepted via [[design.accepted]], no stray WARN")

# The detail embeds `<target>:<line>`, so an edit above the dialog shifts it. An
# entry pins the check, the file and the message, not the line (fleet-config#1475).
check(re.search(r"index\.html:\d+", modal_raised["detail"]) is not None,
      "modal-header detail embeds the evidence line the entry used to pin")
modal_shifted = lint_accepted(
    accepted_toml(check="modal-header", target="index.html",
                  detail=modal_raised["detail"], identical_to=None, paths=None),
    index="\n\n\n\n" + PRE_MODAL_HTML)
shifted_row = modal_shifted["rows"]["modal-header"]
check(shifted_row["evidence"] != modal_raised["evidence"]
      and shifted_row["status"] == "ACCEPTED" and not modal_shifted["warns"],
      "an entry still matches when only the line number after the target moved")
modal_other = lint_accepted(
    accepted_toml(check="modal-header", target="index.html",
                  detail=re.sub(r"(index\.html:\d+).*", r"\1 a different problem", modal_raised["detail"]),
                  identical_to=None, paths=None),
    index="\n\n\n\n" + PRE_MODAL_HTML)
check(modal_other["rows"]["modal-header"]["status"] == "FAIL"
      and any("matched no current" in w for w in modal_other["warns"]),
      "a different message in the same check and file is still raised after the line shifts")

# A repo-level finding has no evidence file, so no `target` can name it. The
# minimal two-line entry (`check` + `reason`) accepts it (fleet-config#1322).
RENDERED_LEG = '[[design.accepted]]\ncheck = "rendered-leg"\nreason = "no live instance here"\n'
leg_raised = baseline["rows"]["rendered-leg"]
check(leg_raised["status"] == "WARN" and not leg_raised["evidence"],
      "rendered-leg WARN is repo-level: it carries no evidence file")
minimal = lint_accepted(RENDERED_LEG)
leg = minimal["rows"]["rendered-leg"]
check(leg["status"] == "ACCEPTED" and leg["detail"] == leg_raised["detail"]
      and leg["accepted"]["raised_status"] == "WARN"
      and leg["accepted"]["reason"] == "no live instance here"
      and not minimal["warns"],
      "check + reason alone accepts a repo-level finding, still listed, no stray WARN")
pinned = lint_accepted(RENDERED_LEG + f"detail = {json.dumps(leg_raised['detail'])}\n")
check(pinned["rows"]["rendered-leg"]["status"] == "ACCEPTED" and not pinned["warns"],
      "a repo-level entry with the finding's exact detail accepts it")
changed = lint_accepted(RENDERED_LEG + 'detail = "an older detail"\n')
check(changed["rows"]["rendered-leg"]["status"] == "WARN"
      and any("matched no current" in w for w in changed["warns"]),
      "a repo-level entry whose detail changed re-raises the finding and reports the entry")
untargeted = lint_accepted('[[design.accepted]]\ncheck = "app-icon-family"\nreason = "r"\n')
check(untargeted["rows"]["app-icon-family"]["status"] == "FAIL"
      and any("matched no current" in w for w in untargeted["warns"]),
      "an entry without target never accepts a finding that has an evidence file")
nothing = lint_accepted('[[design.accepted]]\ncheck = "no-such-check"\nreason = "r"\n')
check(any("no-such-check" in w and "matched no current" in w for w in nothing["warns"]),
      "a minimal entry whose check matches nothing is a stale-declaration WARN")
no_detail = lint_accepted(accepted_toml(detail=None), upstream=UPSTREAM_SAME)
check(no_detail["rows"]["app-icon-family"]["status"] == "FAIL"
      and any("missing detail" in w for w in no_detail["warns"]),
      "a targeted entry still needs its detail, exactly as before")
no_check = lint_accepted('[[design.accepted]]\nreason = "r"\n')
check(any("missing check" in w for w in no_check["warns"]),
      "an entry without check is ignored and reported")


# ---- range-tab retired in favour of segmented (fleet-config#1407) ----

def _contracts_range_tab(files: dict[str, str]) -> dict:
    t = Path(throwaway_dir("dl-rt-"))
    try:
        for name, body in files.items():
            path = t / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        return {c["id"]: c for c in dl.contracts(
            t, sorted(t.rglob("*.css")), sorted(t.rglob("*.html")),
            sorted(t.rglob("*.js")), HIT_SPEC_940)}
    finally:
        remove_dir(t)


_RT_HTML = '<div class="range-tabs"><button class="range-tab active">Day</button></div>\n'
_RT_JS = 'const row = `<div class="range-tabs">${opts}</div>`;\n'
_RT_CSS = ".range-tabs { display: flex; }\n.range-tab.active { background: var(--accent-soft); }\n"
_SEG_HTML = '<div class="segmented"><button aria-pressed="true">Day</button></div>\n'

rt_app = _contracts_range_tab({"app/static/index.html": _RT_HTML,
                               "app/static/view.js": _RT_JS,
                               "app/static/style.css": _RT_CSS})["range-tab"]
check(rt_app["status"] == "WARN" and "use segmented" in rt_app["detail"]
      and "app/static/index.html:1" in rt_app["detail"]
      and "app/static/view.js:1" in rt_app["detail"]
      and "app/static/style.css:1" in rt_app["detail"],
      "range-tab: app markup, JS and CSS are flagged with file:line and 'use segmented' (#1407)")

rt_clean = _contracts_range_tab({"app/static/index.html": _SEG_HTML})["range-tab"]
check(rt_clean["status"] == "PASS",
      "range-tab: an app already on segmented passes (#1407)")

rt_vendored = _contracts_range_tab({
    "app/static/_vendored/range-tab/range-tab.css": _RT_CSS,
    "app/static/_vendored/range-tab/range-tab.js": _RT_JS,
    "app/static/index.html": _SEG_HTML})["range-tab"]
check(rt_vendored["status"] == "PASS",
      "range-tab: the scaffold's deprecated `_vendored/` copy is not an app-authored site (#1407)")

rt_mixed = _contracts_range_tab({
    "app/static/_vendored/range-tab/range-tab.css": _RT_CSS,
    "app/static/index.html": _RT_HTML})["range-tab"]
check(rt_mixed["status"] == "WARN" and "_vendored" not in rt_mixed["detail"].split(": ", 1)[-1],
      "range-tab: an app's own use is flagged even beside the vendored copy, naming only its own file (#1407)")

rt_names = _contracts_range_tab({
    "app/static/style.css": ".time-range-tab { x: 1 }\n:root { --range-tab-bg: red; }\n/* .range-tab old */\n"})["range-tab"]
check(rt_names["status"] == "PASS",
      "range-tab: a longer class name, a custom property and a comment are not hits (#1407)")

# ---- settings-markup and vendored-class-override ----

_SG = "app/static/_vendored/surfaces/settings-group/settings-group.css"
_SG_CSS = """
.settings-page { --settings-canvas: red; }
dialog.settings-page { margin: 0; }
.settings-group-label { font-weight: 700; }
.card.settings-group { border: 0; }
.settings-row { display: flex; }
.settings-row-value { color: var(--muted); }
"""
_PAGE = """<dialog class="settings-page"><h2 class="settings-page-title">Settings</h2>
<h3 class="settings-group-label">Display</h3>
<section class="card settings-group"><button class="settings-row">Text size</button></section></dialog>
"""
_SHEET = """<dialog class="detail-dialog settings-sheet"><h3 class="overline">Senders</h3>
<h3 class="opt-group-title">Per agent</h3><div class="settings-group settings-group--nested"></div></dialog>"""
# The two ways an app drew its own Settings beside the linked stylesheet: a header above the card, and one inside it.
_ABOVE = '<h2 class="settings-overline">Display</h2>\n<section class="card settings-group"></section>'
_INSIDE = '<section class="settings-group"><h2 class="overline item-group-head">Display</h2></section>'


def vendored_use(rule: str, html: str = _PAGE, css: str = "", js: str = "", component: bool = True) -> dict:
    files = {"app/static/index.html": html, "app/static/app.css": css, "app/static/app.js": js}
    return _contracts_range_tab({**files, **({_SG: _SG_CSS} if component else {})})[rule]


for html in (_ABOVE, _INSIDE):
    row = vendored_use("settings-markup", html)
    check(row["status"] == "FAIL" and "no settings-page shell and no settings-group-label" in row["detail"]
          and row["evidence"] == "app/static/index.html:1", f"settings-markup: a hand-built Settings fails: {row}")
for kw, why in (({"html": _PAGE + _ABOVE}, "one local header beside the shared page"),
                ({"html": _PAGE.replace("<section", '<p class="overline">More</p><section')}, "an overline in the page"),
                ({"html": _PAGE + '<h3>Data</h3><section class="card settings-group"></section>'}, "a plain heading"),
                ({"js": "h.className = 'settings-overline';"}, "a local overline set from JavaScript")):
    row = vendored_use("settings-markup", **kw)
    check(row["status"] == "FAIL" and "group header is not" in row["detail"], f"settings-markup: {why} fails: {row}")
for kw, want, why in (({}, "PASS", "the shared markup"),
                      ({"html": _PAGE + _SHEET}, "PASS", "headings in a detail sheet"),
                      ({"html": "<main></main>", "js": f"root.innerHTML = `{_PAGE}`;"}, "PASS", "a page built in JavaScript"),
                      ({"html": _PAGE + f"<!-- {_ABOVE} -->"}, "PASS", "a header in a comment"),
                      ({"html": _ABOVE, "component": False}, "NA", "an app without the component")):
    row = vendored_use("settings-markup", **kw)
    check(row["status"] == want, f"settings-markup: {want} for {why}: {row}")

for css in (".settings-row { min-height: 52px; }",
            ".item-group, .settings-group { display: grid; }",
            ".card.settings-group { margin-top: 0; }",
            ".settings-row + .settings-row { border-top: 1px solid red; }",
            ".settings-row .settings-row-value { max-width: 50%; }",
            "[data-theme=\"dark\"] .settings-row { color: red; }",
            "@media (max-width: 520px) { .settings-row::before { left: 0; } }",
            "/* vendored-class-override-exempt: */\n.settings-row { gap: 0; }"):
    row = vendored_use("vendored-class-override", css=css)
    check(row["status"] == "WARN" and "(settings-group) at app/static/app.css:" in row["detail"], f"vendored-class-override: reported for {css!r}: {row}")
for css in (".settings-page { --settings-canvas: blue; }",
            ".card { padding: 0; }",
            ".settings-row > .segmented { margin-left: auto; }",
            "#remoteRow .settings-row-value { white-space: normal; }",
            ".feature-row .settings-row { gap: 0; }",
            ".settings-row[hidden], .settings-row:disabled { display: none; }",
            "a.settings-row { color: inherit; }",
            ".settings-row-date { width: 100%; }",
            _SG_CSS,
            "/* vendored-class-override-exempt: the select draws its own boundary */\n.settings-row { gap: 0; }"):
    row = vendored_use("vendored-class-override", css=css)
    check(row["status"] == "PASS", f"vendored-class-override: {css!r} passes: {row}")
check(vendored_use("vendored-class-override", css=".settings-row { gap: 0; }", component=False)["status"] == "NA",
      "vendored-class-override: NA with nothing vendored")
check("vendored-class-override" in OPT_IN_CONTRACTS and "settings-markup" not in OPT_IN_CONTRACTS,
      "the override check waits for a repo's switch_on; the Settings check counts everywhere")


_h.report_and_exit("test_vendored_and_exceptions")
