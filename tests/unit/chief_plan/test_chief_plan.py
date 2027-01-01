"""Unit tests for skills/_lib/chief_plan.py, the chief's plan-file writer
(fleet-config#1034).

Exercises validation, every mutation, the atomic no-write on a rejected
mutation, the missing/corrupt-file paths and the `chief_ops.py plan` CLI legs
against a throwaway state dir -- no real `~/.claude/hooks/state/chief-plan.json`
touched.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/chief_plan/test_chief_plan.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import chief_plan as cp  # noqa: E402
from chief.plan_cli import add_cli  # noqa: E402
from chief.plan_groups import facts  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
import chief_cli  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

facts.read_issues = lambda refs, parents: {}  # no `gh`: every issue state is unknown

_h = CheckHarness()
check = _h.check

NOW = datetime(2026, 9, 26, 14, 40, 0, tzinfo=timezone.utc)


def _raises(fn, *args, **kwargs) -> str:
    try:
        fn(*args, **kwargs)
    except ValueError as exc:
        return str(exc)
    return ""


def _valid() -> dict:
    doc = cp.empty_plan()
    doc["updated_at"] = "2026-09-26T14:40:00Z"
    cp.add_item(doc, "app-launcher#1273", "Code tab: Chat by default", status="gate")
    cp.add_item(doc, "automation#135", "parking burst trial", note="before Thu 16:00")
    cp.set_lane(doc, "app-launcher", "gate", item="#1273", session="sid-1")
    cp.add_waiting(doc, "Remember the last tab?", ref="app-launcher#1131")
    return doc


# ---- admission weight (fleet-config#2587) -------------------------------------

doc = _valid()
cp.add_item(doc, "app-launcher#1300", "weighted", weight="light")
check(doc["queue"][-1]["weight"] == "light" and cp.validate(doc) == [], "add_item records a weight")
cp.set_item(doc, "app-launcher#1300", weight="heavy")
check(doc["queue"][-1]["weight"] == "heavy", "set_item --weight overrides it")
cp.set_item(doc, "app-launcher#1300", weight="")
check("weight" not in doc["queue"][-1], 'set_item --weight "" clears it back to the default')
check("--weight must be one of" in _raises(cp.set_item, doc, "app-launcher#1300", weight="medium"),
      "an unknown weight is refused")
doc["queue"][-1]["weight"] = "medium"
check(any(".weight: must be one of" in err for err in cp.validate(doc)), "validate refuses an unknown weight")

from chief import plan_cli  # noqa: E402

_parser = argparse.ArgumentParser()
add_cli(_parser)
doc = _valid()
_ns = _parser.parse_args(["add", "fleet-config#9", "t", "--brief", __file__, "--weight", "light"])
plan_cli._mutation("add", _ns, [], [], [])(doc)
check(doc["queue"][-1]["weight"] == "light", "plan add --weight sets the weight it is given")
_ns = _parser.parse_args(["set", "fleet-config#9", "--weight", "heavy"])
plan_cli._mutation("set", _ns, [], [], [])(doc)
check(doc["queue"][-1]["weight"] == "heavy", "plan set --weight overrides the weight")


# ---- dispatch fields: brief and after (fleet-config#1925) ---------------------

doc = _valid()
cp.add_item(doc, "app-one#7", "hand row", brief="E:/tmp/F_lifeos7.md", after="app-launcher#1273, no-lane:app-one")
row = doc["queue"][-1]
check(cp.validate(doc) == [] and row["brief"] == "E:/tmp/F_lifeos7.md"
      and row["after"] == "app-launcher#1273 no-lane:app-one", "add_item stores brief and a normalized after")
cp.set_item(doc, "app-one#7", after="")
check("after" not in doc["queue"][-1] and "brief" in doc["queue"][-1], "an empty after clears just after")
cp.set_item(doc, "app-one#7", brief="")
check("brief" not in doc["queue"][-1], "an empty brief clears it")
check("unknown condition" in _raises(cp.set_item, doc, "app-one#7", after="when ready"),
      "an after that is neither repo#N nor no-lane:<repo> is refused")
check("at least one" in _raises(cp.parse_after, " , "), "an after with no condition is refused")

# ---- umbrella expansion: --children (fleet-config#1941) ---------------------------

doc = cp.empty_plan()
doc["updated_at"] = "2026-09-26T14:40:00Z"
cp.add_item(doc, "project-scaffolding#630", "baseline burn-down", status="parked", kind="umbrella", reason="agreed",
            model="sonnet", brief="E:/tmp/F_burn.md", note="agreed 11-08",
            children="workflow-audit#540, video-tools#407,app-launcher#2218")
rows = {f"{r['repo']}{r['ref']}": r for r in doc["queue"]}
kids = [r for r in doc["queue"] if r["status"] == "queued"]
check(cp.validate(doc) == [] and [f"{r['repo']}{r['ref']}" for r in doc["queue"]]
      == ["project-scaffolding#630", "workflow-audit#540", "video-tools#407", "app-launcher#2218"],
      "children expand to one row each, straight after the parent, in the order given")
check(rows["project-scaffolding#630"]["status"] == "parked" and rows["project-scaffolding#630"]["kind"] == "umbrella"
      and "after" not in rows["project-scaffolding#630"],
      "the parent row stays as written")
check(all(r["after"] == f"no-lane:{r['repo']}" and r["brief"] == "E:/tmp/F_burn.md" and r["model"] == "sonnet"
          and r["note"] == "child of project-scaffolding#630"
          and r["title"] == f"baseline burn-down: {r['repo']}{r['ref']}"
          for r in kids) and len(kids) == 3,
      f"each child is queued after its own repo's lane, with the parent's brief and model (got {kids})")
doc = cp.empty_plan()
cp.add_item(doc, "a#1", "wave", status="parked", kind="umbrella", reason="r", at=1, children="b#2")
cp.add_item(doc, "c#3", "wave two", status="parked", kind="umbrella", reason="r", at=1, children="d#4,e#5")
check([f"{r['repo']}{r['ref']}" for r in doc["queue"]] == ["c#3", "d#4", "e#5", "a#1", "b#2"],
      "with --at the children follow their parent, not the end of the queue")
before = json.dumps(doc, sort_keys=True)
check("<repo>#<number>" in _raises(cp.add_item, doc, "f#6", "t", children="g#7, 8"),
      "a child that is not repo#N is refused")
check("already" in _raises(cp.add_item, doc, "f#6", "t", children="b#2"),
      "a child already in the queue is refused")
check("itself" in _raises(cp.add_item, doc, "f#6", "t", children="f#6"), "a parent cannot be its own child")
check("twice" in _raises(cp.add_item, doc, "f#6", "t", children="g#7,g#7"), "a child named twice is refused")
check("at least one" in _raises(cp.add_item, doc, "f#6", "t", children=" , "), "an empty children list is refused")
check(json.dumps(doc, sort_keys=True) == before, "a refused expansion changes nothing")

bad = _valid()
bad["queue"][0]["after"] = "app-launcher#1273,no-lane:x"
check(any("single-space" in e for e in cp.validate(bad)), "validate rejects an un-normalized after")
bad["queue"][0]["after"] = "later"
bad["queue"][1]["brief"] = ""
check(len(cp.validate(bad)) >= 2, "validate rejects a bad after and an empty brief")
check(cp.validate(_valid()) == [] and "brief" not in _valid()["queue"][0],
      "a row without the new fields stays valid")

# ---- validation --------------------------------------------------------------

good = _valid()
good["history"] = [{"repo": "app-launcher", "ref": "#1", "title": "t", "status": "merged",
                    "closed_at": "2026-09-26T14:40:00Z"}]
check(cp.validate(good) == [], "a finished row may carry the optional closed_at")
good["history"][0]["closed_at"] = "yesterday"
check(any("history[0].closed_at" in e for e in cp.validate(good)), "a closed_at that is no UTC stamp is rejected")

check(cp.validate(_valid()) == [], "the brief's example plan validates")
check(cp.validate([]) != [], "a non-object is rejected")

bad = _valid()
bad["version"] = 2
check(any("version" in e for e in cp.validate(bad)), "an unsupported version is rejected")

bad = _valid()
bad["updated_at"] = "yesterday"
check(any("updated_at" in e for e in cp.validate(bad)), "a non-UTC stamp is rejected")

bad = _valid()
bad["extra"] = 1
check(any("unknown field" in e for e in cp.validate(bad)), "the writer refuses unknown top-level fields")

bad = _valid()
bad["queue"][0]["status"] = "done"
check(any("queue[0].status" in e for e in cp.validate(bad)), "an unknown queue status is rejected")

bad = _valid()
bad["lanes"][0]["status"] = "gating"
check(any("lanes[0].status" in e for e in cp.validate(bad)), "an unknown lane status is rejected")

bad = _valid()
bad["queue"][0]["ref"] = "app-launcher#1273"
check(any("queue[0].ref" in e for e in cp.validate(bad)), "a queue ref must be local #N")

bad = _valid()
bad["waiting_on_roberto"][0]["ref"] = "#1131"
check(any("waiting_on_roberto[0].ref" in e for e in cp.validate(bad)), "a waiting ref must be repo#N")

bad = _valid()
bad["queue"][1]["note"] = "two\nlines"
check(any("one line" in e for e in cp.validate(bad)), "a multi-line note is rejected")

bad = _valid()
bad["queue"][0]["title"] = "x" * (cp.MAX_TEXT + 1)
check(any("longer than" in e for e in cp.validate(bad)), "an over-long title is rejected")

bad = _valid()
bad["queue"].append(dict(bad["queue"][0]))
check(any("already queued" in e for e in cp.validate(bad)), "a duplicate queue item is rejected")

bad = _valid()
bad["lanes"].append({"repo": "app-launcher", "status": "idle"})
check(any("second lane" in e for e in cp.validate(bad)), "two lanes for one repo are rejected")

ok = _valid()
ok["waiting_on_roberto"].append({"text": "no ref needed"})
ok["lanes"].append({"repo": "fleet-config", "status": "idle"})
check(cp.validate(ok) == [], "waiting ref, lane item and lane session are optional")

skill_doc = _valid()
cp.set_lane(skill_doc, "fleet-config", "building", item="skill:upstream-sync", session="sid-9")
check(cp.validate(skill_doc) == [] and skill_doc["lanes"][-1]["item"] == "skill:upstream-sync",
      "a lane item may name a skill run")
check(json.loads(json.dumps(skill_doc)) == skill_doc and cp.validate(json.loads(json.dumps(skill_doc))) == [],
      "a skill-run lane round-trips through JSON")
for bad_item in ("skill:", "skill:Up Sync", "skill:x#1", "upstream-sync", "#0"):
    bad = _valid()
    bad["lanes"][0]["item"] = bad_item
    check(any("lanes[0].item" in e for e in cp.validate(bad)), f"lane item {bad_item!r} is rejected")


# ---- mutations ----------------------------------------------------------------

doc = _valid()
cp.set_lane(doc, "app-launcher", "building", item="#1274")
check(len(doc["lanes"]) == 1 and doc["lanes"][0] == {"repo": "app-launcher", "status": "building", "item": "#1274"},
      "set_lane upserts one lane per repo, replacing the old row")
cp.drop_lane(doc, "app-launcher")
check(doc["lanes"] == [], "drop_lane removes the repo's lane")
check("no lane" in _raises(cp.drop_lane, doc, "app-launcher"), "drop_lane on a missing lane refuses")

doc = _valid()
cp.add_item(doc, "app-one#169", "privacy", at=1)
check([r["ref"] for r in doc["queue"]] == ["#169", "#1273", "#135"], "add_item --at 1 inserts at the top")
check("position" in _raises(cp.add_item, doc, "app-one#170", "t", at=9), "add_item refuses an out-of-range position")
check("<repo>#<number>" in _raises(cp.add_item, doc, "#170", "t"), "add_item needs a qualified ref")

cp.move_item(doc, "app-one#169", 3)
check([r["ref"] for r in doc["queue"]] == ["#1273", "#135", "#169"], "move_item moves to a 1-based position")
check("not in the queue" in _raises(cp.move_item, doc, "app-one#999", 1), "move_item on an unknown ref refuses")

cp.set_item(doc, "automation#135", status="merged", note="")
row = doc["queue"][1]
check(row["status"] == "merged" and "note" not in row, "set_item sets status and an empty note clears it")
cp.set_item(doc, "automation#135", note="shipped 4190488", title="parking burst")
check(doc["queue"][1]["note"] == "shipped 4190488" and doc["queue"][1]["title"] == "parking burst",
      "set_item sets note and title")
check("nothing to set" in _raises(cp.set_item, doc, "automation#135"), "set_item with no change refuses")

# waiting-roberto only behind an answerable question (fleet-config#1102)
wdoc = _valid()
wdoc["waiting_on_roberto"].append({"text": "legacy line", "ref": "automation#135"})  # an old plain item
err = _raises(cp.set_item, wdoc, "automation#135", status="waiting-roberto")
check("plan ask" in err and "automation#135" in err,
      f"set_item --status waiting-roberto without a question refuses, naming plan ask -- {err!r}")
check("plan ask" in _raises(cp.add_item, wdoc, "app-one#180", "t", status="waiting-roberto"),
      "add_item --status waiting-roberto without a question refuses")
cp.add_question(wdoc, "Keep the burst trial on Thursday?", ref="automation#135", recommendation="yes")
cp.set_item(wdoc, "automation#135", status="waiting-roberto")
check(wdoc["queue"][1]["status"] == "waiting-roberto" and cp.validate(wdoc) == [],
      "set_item --status waiting-roberto passes once a plan ask names the ref")
_legacy = _valid()
_legacy["queue"][1]["status"] = "waiting-roberto"
check(cp.validate(_legacy) == [], "a plan file written before #1102 with a bare waiting-roberto row still validates")
_wid = cp.add_waiting(wdoc, "Remember the last tab?", ref="app-launcher#1131")
_wrow = next(r for r in wdoc["waiting_on_roberto"] if r.get("id") == _wid)
check(_wrow.get("question") == "Remember the last tab?" and _wrow.get("repo") == "app-launcher",
      f"plan wait files its text as an answerable question -- {_wrow}")

# model on lanes and queue rows (fleet-config#1101)
mdoc = _valid()
cp.add_item(mdoc, "app-one#171", "sweep fix", model="sonnet")
check(mdoc["queue"][-1]["model"] == "sonnet" and cp.validate(mdoc) == [], "add_item writes a model")
cp.set_item(mdoc, "app-one#171", model="opus")
check(mdoc["queue"][-1]["model"] == "opus", "set_item changes the model")
cp.set_item(mdoc, "app-one#171", model="")
check("model" not in mdoc["queue"][-1], 'set_item --model "" clears it')
for _name in ("fable", "luna", "neon", "grok"):  # every name `dispatch --model` accepts can be recorded
    cp.set_item(mdoc, "app-one#171", model=_name)
    check(mdoc["queue"][-1]["model"] == _name and cp.validate(mdoc) == [], f"set_item records the dispatch model {_name}")
cp.set_item(mdoc, "app-one#171", model="")
check("must be one of" in _raises(cp.set_item, mdoc, "app-one#171", model="haiku"), "set_item refuses an unknown model")
check("must be one of" in _raises(cp.add_item, mdoc, "app-one#172", "t", model="gpt"), "add_item refuses an unknown model")
cp.set_lane(mdoc, "app-launcher", "building", item="#1274", model="opus")
check(mdoc["lanes"][0]["model"] == "opus", "set_lane writes the lane's model")
cp.set_lane(mdoc, "app-launcher", "gate", item="#1274")
check(mdoc["lanes"][0] == {"repo": "app-launcher", "status": "gate", "item": "#1274", "model": "opus"},
      "a lane status change without --model keeps the lane's model")
cp.set_lane(mdoc, "app-launcher", "idle", model="")
check("model" not in mdoc["lanes"][0], 'set_lane --model "" clears it')
check("must be one of" in _raises(cp.set_lane, mdoc, "fleet-config", "building", model="Opus"), "set_lane refuses an unknown model")
bad = _valid()
bad["queue"][0]["model"] = "haiku"
bad["lanes"][0]["model"] = 5
check(any("queue[0].model" in e for e in cp.validate(bad)) and any("lanes[0].model" in e for e in cp.validate(bad)),
      "validate refuses an unknown model on a lane or queue row")

cp.remove_item(doc, "app-one#169")
check([r["ref"] for r in doc["queue"]] == ["#1273", "#135"], "remove_item drops the item")

cp.add_waiting(doc, "Tab persistence?")
cp.add_waiting(doc, "Inset rows?", ref="app-launcher#1128")
check(cp.clear_waiting(doc, "app-launcher#1128") is True, "clear_waiting reports a match")
cp.clear_waiting(doc, "Tab persistence?")
cp.clear_waiting(doc, "1")
check(doc["waiting_on_roberto"] == [], "clear_waiting matches by ref, by exact text and by 1-based index")
check(cp.clear_waiting(doc, "gone") is False and cp.clear_waiting(doc, "7") is False,
      "clear_waiting on no match (id or index) is a no-op that reports False")


# ---- structured questions (fleet-config#1049) ---------------------------------

def _question(**extra) -> dict:
    row = {"id": "q1", "text": "Merge the two capture copies?", "repo": "app-one",
           "ref": "app-one#171", "question": "Merge the two capture copies?",
           "detail": "Two copies of one session diverged.", "recommendation": "Merge.",
           "options": [{"label": "Merge", "description": "keep one", "recommended": True},
                       {"label": "Leave"}]}
    row.update(extra)
    doc = _valid()
    doc["waiting_on_roberto"] = [row]
    return doc


def _errors(doc: dict, needle: str) -> bool:
    return any(needle in e for e in cp.validate(doc))


check(cp.validate(_question()) == [], "a fully structured question validates")
check(cp.validate(_question(multi=True, options=[{"label": "A", "recommended": True},
                                                 {"label": "B", "recommended": True}])) == [],
      "multi allows several recommended options")
old_v1 = _valid()
old_v1["waiting_on_roberto"] = [{"text": "legacy", "ref": "app-launcher#1131"}, {"text": "bare"}]
check(cp.validate(old_v1) == [], "an old v1 file (text/ref only, no id) is still valid")
check(_errors(_question(id="1abc"), "waiting_on_roberto[0].id: must be a lowercase letter"),
      "an id must start with a letter (so unwait can tell it from an index)")
dup = _question()
dup["waiting_on_roberto"].append({"id": "q1", "text": "again"})
check(_errors(dup, "waiting_on_roberto[1].id: q1 is already used"), "a duplicate id is rejected")
check(_errors(_question(repo="app-launcher"), "repo: app-launcher does not match ref app-one#171"),
      "a repo that contradicts the ref is rejected")
check(_errors(_question(repo="bad repo"), "waiting_on_roberto[0].repo: must be a repo name"),
      "a malformed repo is rejected")
check(_errors(_question(detail=""), "waiting_on_roberto[0].detail: must not be empty"),
      "an empty detail is rejected")
check(_errors(_question(question="two\nlines"), "waiting_on_roberto[0].question: must be one line"),
      "a multi-line question is rejected")
check(cp.validate(_question(detail="x" * cp.MAX_PROSE)) == []
      and _errors(_question(detail="x" * (cp.MAX_PROSE + 1)), "detail: longer than"),
      "detail takes the longer prose cap, and no more")
check(_errors(_question(options=[{"label": str(n)} for n in range(5)]), "at most 4 options, got 5"),
      "more than four options are rejected")
check(_errors(_question(options="Merge"), "waiting_on_roberto[0].options: must be a list"),
      "options must be a list")
check(_errors(_question(options=[{"description": "no label"}]), "options[0]: missing field(s) label"),
      "an option needs a label")
check(_errors(_question(options=[{"label": "A", "why": "x"}]), "options[0]: unknown field(s) why"),
      "an option refuses unknown fields")
check(_errors(_question(options=[{"label": "A"}, {"label": "A"}]), "options[1].label: 'A' is already"),
      "duplicate option labels are rejected")
check(_errors(_question(options=[{"label": "A", "recommended": "yes"}]), "recommended: must be true or false"),
      "recommended must be a bool")
check(_errors(_question(options=[{"label": "A", "recommended": True}, {"label": "B", "recommended": True}]),
              "2 options are recommended; at most one unless multi"),
      "two recommended options without multi are rejected")
check(_errors(_question(multi="yes"), "waiting_on_roberto[0].multi: must be true or false"),
      "multi must be a bool")
bare = _question()
del bare["waiting_on_roberto"][0]["options"]
bare["waiting_on_roberto"][0]["multi"] = True
check(_errors(bare, "multi: needs options"), "multi without options is rejected")

doc = cp.empty_plan()
doc["updated_at"] = "2026-09-26T14:40:00Z"
first = cp.add_question(doc, "  Merge   the capture copies?  ", ref="app-one#171",
                        detail="Two copies diverged.", recommendation="Merge them.",
                        options=["Merge::keep one", "Leave"], recommended=["Merge"])
row = doc["waiting_on_roberto"][0]
check(first == "q1" and row["repo"] == "app-one" and row["text"] == "Merge the capture copies?"
      and row["options"] == [{"label": "Merge", "description": "keep one", "recommended": True},
                             {"label": "Leave"}] and cp.validate(doc) == [],
      "add_question auto-ids, derives repo from ref, trims text and parses options")
plain = cp.add_waiting(doc, "Tab persistence?")
check(plain == "q2", "a plain wait gets the next auto id too")
cp.clear_waiting(doc, "q1")
check(cp.add_question(doc, "Next?", repo="fleet-config") == "q3",
      "a cleared id is not reissued while a later one is waiting")
long_q = "why " * 80
cp.add_question(doc, long_q, item_id="long-one")
check(len(doc["waiting_on_roberto"][-1]["text"]) == cp.MAX_TEXT and cp.validate(doc) == [],
      "a long question's card text is cut to MAX_TEXT")
check("not one of the --option labels" in _raises(cp.add_question, doc, "Q?", options=["A"],
                                                  recommended=["B"]),
      "--recommended must name an --option label")
check("needs a label" in _raises(cp.add_question, doc, "Q?", options=["::desc only"]),
      "an --option with no label refuses")
cp.clear_waiting(doc, "long-one")
check([r["id"] for r in doc["waiting_on_roberto"]] == ["q2", "q3"], "clear_waiting matches by id")


# ---- load / update against a real file ---------------------------------------

tmp = Path(tempfile.mkdtemp(prefix="chief_plan_test_"))
try:
    path = tmp / cp.STATE_FILENAME
    check(cp.load(path) == cp.empty_plan(), "a missing file loads as the empty plan")

    written = cp.update(path, lambda d: cp.add_item(d, "fleet-config#1034", "plan file"), now=NOW)
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    check(on_disk == written and on_disk["updated_at"] == "2026-09-26T14:40:00Z",
          "update writes the validated document with a fresh updated_at")
    check(not any(p.name.endswith(".tmp") for p in tmp.iterdir()), "update leaves no temp file behind")

    before = path.read_bytes()
    err = _raises(cp.update, path, lambda d: cp.add_item(d, "fleet-config#1034", "dup"))
    check("already queued" in err and path.read_bytes() == before,
          "a rejected mutation raises and leaves the file byte-identical")
    err = _raises(cp.update, path, lambda d: cp.add_waiting(d, "bad\x07bell"))
    check("control characters" in err and path.read_bytes() == before,
          "a control character is rejected before anything is written")

    path.write_text("{not json", encoding="utf-8")
    check("plan clear" in _raises(cp.load, path), "a corrupt file is refused, pointing at `plan clear`")
    check("plan clear" in _raises(cp.update, path, lambda d: None),
          "a mutation never builds on (or overwrites) a corrupt file")
    check(path.read_text(encoding="utf-8") == "{not json", "the corrupt file is left for inspection")
    reset = cp.update(path, lambda d: None, now=NOW, reset=True)
    check(reset["queue"] == [] and cp.validate(json.loads(path.read_text(encoding="utf-8"))) == [],
          "clear (reset=True) replaces a corrupt file with a valid empty plan")

    path.write_text(json.dumps({"version": 2}), encoding="utf-8")
    check("not a valid v1 plan" in _raises(cp.load, path), "a future-version file is refused, not rewritten")

    old = os.environ.get("CLAUDE_HOOKS_STATE_DIR")
    os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(tmp)
    try:
        check(cp.plan_file() == tmp / "chief-plan.json", "plan_file honours CLAUDE_HOOKS_STATE_DIR")
    finally:
        if old is None:
            os.environ.pop("CLAUDE_HOOKS_STATE_DIR", None)
        else:
            os.environ["CLAUDE_HOOKS_STATE_DIR"] = old

    # ---- CLI legs through chief_ops.py -----------------------------------------
    cli_dir = tmp / "cli"

    def plan(*argv: str) -> subprocess.CompletedProcess:
        return chief_cli.run("plan", *argv, state_dir=cli_dir)

    brief = str(tmp / "brief.md")
    Path(brief).write_text("scope\n", encoding="utf-8")
    r = plan("add", "app-launcher#1273", "Code tab: Chat by default")
    check(r.returncode == 2 and "without a readable brief" in r.stderr and "--brief <path>" in r.stderr
          and not (cli_dir / "chief-plan.json").exists(),
          f"CLI add of a queued row with no brief is refused and writes nothing ({r.stderr.strip()[:160]})")
    r = plan("add", "app-launcher#1273", "Code tab: Chat by default", "--brief", str(tmp / "absent.md"))
    check(r.returncode == 2 and "without a readable brief" in r.stderr, "CLI add refuses a brief that cannot be read")
    r = plan("add", "app-launcher#1273", "Code tab: Chat by default", "--brief", brief)
    check(r.returncode == 0 and "PLAN=written" in r.stdout and "rows=1 queued=1 " in r.stdout
          and "POSITION=1 of 1 queued" in r.stdout.splitlines(),
          f"CLI add writes and reports one line (rc={r.returncode}, {r.stderr.strip()[:120]})")
    r = plan("set", "app-launcher#1273", "--status", "gate")
    check(r.returncode == 0, "CLI set changes status")
    r = plan("lane", "app-launcher", "gate", "--item", "#1273")
    check(r.returncode == 0 and "lanes=1" in r.stdout, "CLI lane upserts a lane")
    r = plan("set", "app-launcher#1273", "--model", "sonnet")
    shown = json.loads(plan("show").stdout)["queue"][0]
    check(r.returncode == 0 and shown.get("model") == "sonnet",
          f"CLI set --model writes the model ({r.stderr.strip()[:120]})")
    check(shown.get("weight") in cp.WEIGHTS, f"CLI add stores a default weight, so show lists it (got {shown})")
    r = plan("lane", "app-launcher", "building", "--item", "#1273", "--model", "opus")
    check(r.returncode == 0 and json.loads(plan("show").stdout)["lanes"][0].get("model") == "opus",
          "CLI lane --model writes the lane's model")
    before = (cli_dir / "chief-plan.json").read_bytes()
    r = plan("add", "app-launcher#1274", "x", "--model", "haiku")
    check(r.returncode == 2 and "ERROR:" in r.stderr and "--model must be one of" in r.stderr
          and (cli_dir / "chief-plan.json").read_bytes() == before,
          f"CLI add --model with an unknown value exits 2 and writes nothing ({r.stderr.strip()[:120]})")
    r = plan("set", "app-launcher#1273", "--model", "")
    check(r.returncode == 0 and "model" not in json.loads(plan("show").stdout)["queue"][0], 'CLI set --model "" clears it')
    before = (cli_dir / "chief-plan.json").read_bytes()
    r = plan("set", "app-launcher#1273", "--status", "waiting-roberto")
    check(r.returncode == 2 and "plan ask" in r.stderr and (cli_dir / "chief-plan.json").read_bytes() == before,
          f"CLI set --status waiting-roberto without a question exits 2, names plan ask, writes nothing ({r.stderr.strip()[:160]})")
    r = plan("wait", "Remember the last tab?", "--ref", "app-launcher#1131")
    check(r.returncode == 0 and "waiting=1" in r.stdout, "CLI wait adds a waiting item")
    check(json.loads(plan("show").stdout)["waiting_on_roberto"][0].get("question") == "Remember the last tab?",
          "CLI wait files an answerable question (#1102)")
    before = (cli_dir / "chief-plan.json").read_bytes()
    r = plan("add", "app-launcher#1273", "again")
    check(r.returncode == 2 and "ERROR:" in r.stderr and (cli_dir / "chief-plan.json").read_bytes() == before,
          "CLI refusal exits 2 and writes nothing")
    r = plan("show")
    shown = json.loads(r.stdout) if r.returncode == 0 else {}
    check(shown.get("queue", [{}])[0].get("status") == "gate" and shown.get("lanes", [{}])[0].get("item") == "#1273",
          "CLI show prints the plan as written")

    r = plan("ask", "Merge the capture copies?", "--ref", "app-one#171",
             "--detail", "Two copies diverged.", "--recommend", "Merge them.",
             "--option", "Merge::keep one", "--option", "Leave", "--recommended", "Merge")
    check(r.returncode == 0 and "waiting=2" in r.stdout and r.stdout.strip().endswith("id=q2"),
          f"CLI ask writes and reports the new id ({r.stdout.strip()[-40:]!r}, {r.stderr.strip()[:120]})")
    r = plan("show")
    shown = json.loads(r.stdout) if r.returncode == 0 else {}
    asked = (shown.get("waiting_on_roberto") or [{}])[-1]
    check(asked.get("repo") == "app-one" and asked.get("recommendation") == "Merge them."
          and asked.get("options", [{}])[0].get("recommended") is True,
          "CLI ask round-trips through show")
    asked_line = [ln for ln in r.stdout.splitlines() if 'Merge the capture copies?' in ln]
    check(r.stdout.count("\n") <= 15 and len(asked_line) == 1
          and json.loads(asked_line[0].strip().rstrip(",")) == asked,
          "CLI show prints one row per line, a question's options on its own line")
    before = (cli_dir / "chief-plan.json").read_bytes()
    r = plan("ask", "Pick?", "--option", "A", "--option", "B", "--recommended", "A", "--recommended", "B")
    check(r.returncode == 2 and "at most one unless multi" in r.stderr
          and (cli_dir / "chief-plan.json").read_bytes() == before,
          "CLI ask refuses two recommendations without --multi and writes nothing")
    r = plan("ask", "Pick some?", "--id", "pick", "--option", "A", "--option", "B",
             "--recommended", "A", "--recommended", "B", "--multi", "--text", "Pick")
    check(r.returncode == 0 and r.stdout.strip().endswith("id=pick"), "CLI ask takes --id, --multi and --text")
    r = plan("ask", "Again?", "--id", "pick")
    check(r.returncode == 2 and "pick is already used" in r.stderr, "CLI ask refuses a duplicate --id")
    r = plan("unwait", "q2")
    check(r.returncode == 0 and "waiting=2" in r.stdout, "CLI unwait removes an item by id")
    def plan_here(*argv: str) -> str:
        parser = argparse.ArgumentParser()
        add_cli(parser)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            args = parser.parse_args(["--plan-file", str(cli_dir / "chief-plan.json"), *argv])
            assert args.func(args) == 0
        return out.getvalue()

    out = plan_here("unwait", "q2")
    check("UNWAIT=none id=q2" in out and "waiting=2" in out,
          "CLI unwait of an id that is not waiting prints UNWAIT=none, exits 0 and writes nothing")

    def dismiss_here(*argv: str) -> tuple:
        parser = argparse.ArgumentParser()
        add_cli(parser)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            args = parser.parse_args(["--plan-file", str(cli_dir / "chief-plan.json"), "dismiss", *argv])
            rc = args.func(args)
        return rc, out.getvalue().strip()

    plan_path = cli_dir / "chief-plan.json"
    plan_here("ask", "Leave the slots idle?", "--id", "slots-idle")
    seen = cp.load(plan_path)["updated_at"]
    plan_path.write_text(plan_path.read_text(encoding="utf-8").replace(seen, "2026-01-01T00:00:00Z"), encoding="utf-8")
    before = plan_path.read_bytes()
    rc, out = dismiss_here("slots-idle", "--updated-at", seen)
    check(rc == 1 and out == "DISMISS=stale id=slots-idle updated_at=2026-01-01T00:00:00Z"
          and plan_path.read_bytes() == before,
          f"CLI dismiss with a stale --updated-at refuses with DISMISS=stale and writes nothing ({out!r})")
    rc, out = dismiss_here("nope")
    check(rc == 0 and out == "DISMISS=none id=nope" and plan_path.read_bytes() == before,
          f"CLI dismiss of an id not waiting prints DISMISS=none, exits 0 and writes nothing ({out!r})")
    rc, out = dismiss_here("slots-idle", "--updated-at", "2026-01-01T00:00:00Z")
    after = cp.load(plan_path)
    check(rc == 0 and out == f"DISMISSED=slots-idle updated_at={after['updated_at']}"
          and '"id": "slots-idle"' not in json.dumps(after),
          f"CLI dismiss with the current --updated-at removes the row ({out!r})")
    record = json.loads((cli_dir / "chief-slots-dismissed.json").read_text(encoding="utf-8"))
    check(record.get("idle") is None and record.get("dismissed_at"),
          "dismissing slots-idle leaves a dismissal record for the idle-slot gate, count not yet bound")
    plan_here("lane", "fleet-config", "building", "--item", "skill:upstream-sync")
    lane = next((x for x in cp.load(cli_dir / "chief-plan.json")["lanes"] if x["repo"] == "fleet-config"), {})
    check(lane.get("item") == "skill:upstream-sync", "CLI lane takes a skill:<name> item and the plan keeps it")
    check("skill:<name>" in _raises(plan_here, "lane", "fleet-config", "building", "--item", "upstream-sync"),
          "CLI lane still refuses a bare word item")
    plan_here("drop-lane", "fleet-config")
    r = plan("add", "app-one#9", "hand row", "--brief", brief, "--after", "app-one#8,no-lane:fleet-config")
    row = next((x for x in json.loads(plan("show").stdout)["queue"] if x["ref"] == "#9"), {})
    check(r.returncode == 0 and row.get("brief") == brief
          and row.get("after") == "app-one#8 no-lane:fleet-config",
          f"CLI add writes brief and a normalized after ({r.stderr.strip()[:120]})")
    r = plan("set", "app-one#9", "--after", "")
    row = next((x for x in json.loads(plan("show").stdout)["queue"] if x["ref"] == "#9"), {})
    check(r.returncode == 0 and "after" not in row and "brief" in row, "CLI set --after '' clears only after")
    before = (cli_dir / "chief-plan.json").read_bytes()
    r = plan("set", "app-one#9", "--after", "soon")
    check(r.returncode == 2 and "unknown condition" in r.stderr and (cli_dir / "chief-plan.json").read_bytes() == before,
          "CLI set refuses an unparseable after and writes nothing")
    before = (cli_dir / "chief-plan.json").read_bytes()
    r = plan("set", "app-one#9", "--brief", "")
    check(r.returncode == 2 and (cli_dir / "chief-plan.json").read_bytes() == before,
          "CLI set --brief '' on a queued row is refused and writes nothing")
    plan("set", "app-one#9", "--status", "gate")
    r = plan("set", "app-one#9", "--brief", "")
    row = next((x for x in json.loads(plan("show").stdout)["queue"] if x["ref"] == "#9"), {})
    check(r.returncode == 0 and "brief" not in row, "CLI set --brief '' clears the brief off a row that is not queued")
    r = plan("set", "app-one#9", "--status", "queued")
    check(r.returncode == 2 and "without a readable brief" in r.stderr,
          f"CLI set --status queued without a brief is refused ({r.stderr.strip()[:160]})")
    r = plan("add", "project-scaffolding#630", "burn", "--status", "parked", "--kind", "umbrella",
             "--reason", "one wave", "--brief", brief, "--children", "workflow-audit#540,video-tools#407")
    queue = json.loads(plan("show").stdout)["queue"]
    check(r.returncode == 0 and [f"{x['repo']}{x['ref']}" for x in queue[-3:]]
          == ["project-scaffolding#630", "workflow-audit#540", "video-tools#407"]
          and queue[-1]["after"] == "no-lane:video-tools" and queue[-1]["status"] == "queued",
          f"CLI add --children writes the parent and one queued row per child ({r.stderr.strip()[:120]})")
    before = (cli_dir / "chief-plan.json").read_bytes()
    r = plan("add", "project-scaffolding#631", "burn two", "--status", "parked", "--kind", "umbrella",
             "--reason", "one wave", "--children", "workflow-audit#540")
    check(r.returncode == 2 and "already" in r.stderr and (cli_dir / "chief-plan.json").read_bytes() == before,
          "CLI add --children refuses a duplicate child and writes nothing")
    r = plan("clear")
    check(r.returncode == 0 and "rows=0 queued=0 history=0 " in r.stdout, "CLI clear resets to an empty plan")
finally:
    remove_dir(tmp)


# state-machine-proof: chief-queue-row
# Illegal transitions are refused: waiting-roberto without a question, parked without a kind, a kind
# on a row that is not parked, an unrecognised status, and a status outside the closed set.
def test_queue_row_refuses_illegal_transitions() -> None:
    doc = _valid()
    cp.add_item(doc, "app-a#1", "a row")
    check("plan ask" in _raises(cp.set_item, doc, "app-a#1", status=cp.QueueStatus.WAITING_ROBERTO),
          "a row cannot wait on the owner without a plan ask")
    check("kind" in _raises(cp.set_item, doc, "app-a#1", status=cp.QueueStatus.PARKED),
          "a row cannot be parked without a kind")
    check("--kind" in _raises(cp.set_item, doc, "app-a#1", status=cp.QueueStatus.GATE, kind="owner"),
          "a kind only applies to a parked row")
    doc["queue"][0]["status"] = "shipping"
    check(any("status" in problem for problem in cp.validate(doc)), "an unrecognised status fails validation")
    try:
        cp.QueueStatus("shipping")
        closed = False
    except ValueError:
        closed = True
    check(closed, "QueueStatus is closed: an unknown value is refused")


test_queue_row_refuses_illegal_transitions()

_h.report_and_exit("test_chief_plan")
