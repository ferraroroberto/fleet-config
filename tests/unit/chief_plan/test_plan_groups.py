"""The rules that keep the plan's groups true (`chief/plan_groups/`): closed rows close out, held rows clear
themselves, umbrellas need children, records stay off the plan, and `plan audit` lists what is left.

No `gh` and no `tailscale`: the two readers are replaced, and every plan is a throwaway file.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/chief_plan/test_plan_groups.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import chief_plan as cp  # noqa: E402
import gh_issue_fetch  # noqa: E402
from chief import plan_cli  # noqa: E402
from chief.plan_groups import facts, history  # noqa: E402
from chief.plan_groups.status import WAITING  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

_DIR = throwaway_dir("plan_groups_")
_PLAN = _DIR / "chief-plan.json"
_JOURNAL = _DIR / "chief-journal.jsonl"

_ASKS = "waiting_on_roberto"  # term-name-exempt: the plan file's own vocabulary
OPEN, DONE, DROPPED = facts.Issue(False), facts.Issue(True, True), facts.Issue(True, False)
WORLD: dict = {}
MACHINES: dict = {"state": {}}
facts.read_issues = lambda refs, parents: {r.lower(): WORLD[r] for r in refs if WORLD.get(r) is not None}
facts.read_machines = lambda: MACHINES["state"]


def labelled(*names: str) -> facts.Issue:
    return facts.Issue(False, labels=frozenset(names))


def row(ref: str, status: str = "queued", **extra: str) -> dict:
    repo, local = cp.split_ref(ref)
    return {"repo": repo, "ref": local, "title": f"title {ref}", "status": status, "brief": __file__, **extra}


def held(ref: str, gate: str, **extra: str) -> dict:
    return row(ref, "parked", kind="blocked-by", blocked_by=gate, reason="waits", **extra)


def store(*rows: dict, world: dict, asks: tuple = ()) -> None:
    WORLD.clear()
    WORLD.update(world)
    _JOURNAL.unlink(missing_ok=True)
    waiting = [{"id": f"q{i}", "text": "?", "question": "?", "ref": ref} for i, ref in enumerate(asks, 1)]
    _PLAN.write_text(json.dumps({**cp.empty_plan(), "updated_at": "2026-01-01T00:00:00Z", "queue": list(rows),
                                 _ASKS: waiting}), encoding="utf-8")


def rows() -> dict:
    return {facts.row_ref(r): r for r in history.all_rows(cp.load(_PLAN))}


def journal() -> list:
    if not _JOURNAL.exists():
        return []
    return [json.loads(line)["text"] for line in _JOURNAL.read_text(encoding="utf-8").splitlines()]


def plan(*argv: str) -> tuple:
    """`(exit code, stdout, stderr)` of one `plan` command in this process; a refusal is exit 2."""
    parser = argparse.ArgumentParser()
    plan_cli.add_cli(parser)
    out, err = io.StringIO(), io.StringIO()
    if argv[0] == "add":
        argv = (*argv, "--brief", __file__)
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = plan_cli._run(parser.parse_args(["--plan-file", str(_PLAN), *argv]))
        except ValueError as exc:
            code = 2
            print(exc, file=err)
    return code, out.getvalue(), err.getvalue()


# ---- rule 1: a closed issue leaves the open groups ------------------------------------

store(held("a#1", "z#9"), row("a#2"), row("a#3", WAITING), row("a#4"), row("a#5", "merged"),
      world={"a#1": DONE, "a#2": DROPPED, "a#3": DONE, "z#9": OPEN}, asks=("a#3",))
code, out, err = plan("show")
now = rows()
check([now[f"a#{n}"]["status"] for n in range(1, 6)] == ["merged", "closed", "merged", "queued", "merged"],
      f"show closes out completed and not-planned rows and leaves an unread one alone (got {now})")
check(not {"kind", "blocked_by", "reason", "clears", "live"} & set(now["a#1"]), "a closed-out row keeps no hold")
check(sorted(journal()) == ["closed, not planned: title a#2", "merged: title a#1", "merged: title a#3"],
      f"each closed row writes one journal line (got {journal()})")
check([r["ref"] for r in json.loads(out)["queue"]] == ["#4"] and "PLAN_UNKNOWN=a#4" in err and "PLAN_UNKNOWN" not in out,
      f"show prints the settled plan alone on stdout and names the unread row on stderr (got {err!r})")
before = _PLAN.read_bytes()
plan("show")
check(_PLAN.read_bytes() == before, "showing a settled plan rewrites nothing, so updated_at still means changed")

# ---- rules 2 and 7: every write clears what its blocker released -------------------------

store(held("a#1", "z#1"), held("a#2", "z#2"), held("a#3", "z#3"), row("a#4", after="z#1 no-lane:a"),
      row("a#5", WAITING, clears="z#1"), row("a#6", WAITING, clears="z#2"),
      row("a#7", "parked", kind="owner", reason="his step"), row("a#8", "parked", kind="owner", reason="his step"),
      world={**{f"a#{n}": OPEN for n in range(1, 8)}, "a#8": labelled("needs-owner"), "z#1": DONE, "z#2": OPEN},
      asks=("a#5", "a#6"))
code, out, err = plan("add", "b#1", "an unrelated row")
now = rows()
check([now[f"a#{n}"]["status"] for n in range(1, 9)]
      == ["queued", "parked", "parked", "queued", "queued", WAITING, "queued", "parked"],
      f"an unrelated write frees blocked-by, waiting and owner rows whose gate cleared, and no other (got {now})")
check(now["a#4"]["after"] == "no-lane:a", "a closed issue leaves an `after` gate and the rest of it stays")
check(now["a#2"]["live"] == "z#2 is open" and now["a#2"]["clears"] == "z#2",
      f"a row still blocked says why, live, and what clears it (got {now['a#2']})")
check(now["a#3"]["live"].startswith("unknown") and "z#3" in now["a#3"]["live"],
      f"a blocker that cannot be read keeps the row blocked and says unknown (got {now['a#3']})")
check(len([line for line in journal() if line.startswith("unblocked:")]) == 4 and "PLAN_UNBLOCKED=a#1 blocker=z#1" in out,
      f"each row freed writes one journal line (got {journal()}, {out!r})")

# A blocker that is itself unblocked frees its dependants from Blocked, and they still wait for it to ship.
store(held("a#1", "a#2"), held("a#2", "z#1"), held("a#3", "a#1"),
      world={"a#1": OPEN, "a#2": OPEN, "a#3": OPEN, "z#1": DONE})
plan("show")
now = rows()
check([now[f"a#{n}"]["status"] for n in range(1, 4)] == ["queued"] * 3
      and [now[f"a#{n}"].get("after") for n in range(1, 4)] == ["a#2", None, "a#1"],
      f"an unblocked blocker moves its chain to Queued behind it in one write (got {now})")
store(held("a#1", "a#2"), row("a#2", after="a#1"), world={"a#1": OPEN, "a#2": OPEN})
plan("show")
check(rows()["a#1"]["status"] == "parked", "two rows are never queued behind each other")

# ---- rule 8: a machine or a date clears a row too -----------------------------------------

MACHINES["state"] = {"desk": True, "laptop": False}
store(held("a#1", "machine:Desk"), held("a#2", "machine:laptop"), held("a#3", "machine:attic"),
      held("a#4", "date:2026-01-01"), held("a#5", "date:2999-01-01"), world={f"a#{n}": OPEN for n in range(1, 6)})
plan("show")
now = rows()
check([now[f"a#{n}"]["status"] for n in range(1, 6)] == ["queued", "parked", "parked", "queued", "parked"],
      f"an online machine and a reached date clear a row (got {now})")
check([now[r]["live"] for r in ("a#2", "a#3", "a#5")]
      == ["laptop is offline", "unknown: machine:attic could not be read", "waits until 2999-01-01"],
      "each says what it waits for, and a machine Tailscale does not list is unknown")

# ---- rule 3: only an issue with children is an umbrella -------------------------------------

parent = facts.Issue(False, children={"a#8": None, "a#9": True})
store(world={"a#1": OPEN, "a#2": parent, "a#8": OPEN})
_umbrella = ("--status", "parked", "--kind", "umbrella", "--reason", "a wave")
check(plan("add", "a#1", "t", *_umbrella)[0] == 2 and not rows(), "an issue with no child is refused as an umbrella")
check("could not confirm" in plan("add", "a#7", "t", *_umbrella)[2], "an unread issue is not confirmed, not refused as childless")
check(plan("add", "a#2", "t", *_umbrella)[0] == 0 and rows()["a#2"]["live"] == "1 of 2 child issues open",
      f"an issue that links children is accepted and counts them (got {rows()})")
check(plan("add", "a#1", "t", *_umbrella, "--children", "b#1")[0] == 0 and rows()["a#1"]["children"] == "b#1",
      "--children names them when the issue does not")
WORLD["a#8"] = DONE
code, out, err = plan("audit")
check("PLAN_CLOSE_OUT=a#2" in out and "PLAN_CLOSE_OUT=a#1" not in out and rows()["a#2"]["status"] == "parked",
      f"an umbrella whose children all closed is reported for close-out, not moved (got {out!r})")

# ---- rule 4: records stay off the plan -----------------------------------------------------

store(row("a#1"), row("a#2"), world={"a#1": labelled("adr"), "a#2": OPEN, "a#3": labelled("meta", "docs")})
code, out, err = plan("add", "a#3", "a log")
check(code == 2 and "meta" in err and "a#3" not in rows(), f"adding a record is refused (got {err!r})")
plan("show")
check(list(rows()) == ["a#2"] and journal() == ["dropped from the plan: a#1 is a record (adr), not work"],
      f"a record already on the plan is dropped with a journal line (got {rows()}, {journal()})")
code, out, err = plan("add", "a#4", "GitHub is down")
check(code == 0 and "PLAN_UNKNOWN=a#4" in out, f"an unread label is said, never passed as checked (got {out!r})")

# ---- rule 5: a held row stores its reason and what clears it ----------------------------------

store(row("a#1"), world={"a#1": OPEN, "z#2": OPEN})
for argv, word in ((("--kind", "blocked-by z#2"), "reason"), (("--reason", "waits"), "kind"),
                   (("--reason", "waits", "--clears", "someday"), "condition"),
                   (("--reason", "waits", "--kind", "owner", "--clears", "z#2"), "match")):
    code, out, err = plan("set", "a#1", "--status", "parked", *argv)
    check(code == 2 and word in err and rows()["a#1"]["status"] == "queued", f"parked with {argv} is refused (got {err!r})")
code, out, err = plan("set", "a#1", "--status", "parked", "--reason", "needs it", "--clears", "z#2")
check(code == 0 and {k: rows()["a#1"].get(k) for k in ("kind", "blocked_by", "reason", "clears")}
      == {"kind": "blocked-by", "blocked_by": "z#2", "reason": "needs it", "clears": "z#2"},
      f"--clears alone says the kind, and both are stored (got {rows()})")
plan("set", "a#1", "--status", "queued")
check(not {"reason", "clears", "live", "kind"} & set(rows()["a#1"]), "a row no longer held drops them")

# ---- rule 6: plan audit ------------------------------------------------------------------------

store(row("a#1"), row("a#2", "parked", kind="umbrella", note="why"), row("a#3", WAITING),
      row("a#4"), held("a#5", "z#1"), world={"a#1": DONE, "a#2": OPEN, "a#3": OPEN, "a#4": labelled("adr"),
                                             "a#5": OPEN, "z#1": DONE})
code, out, err = plan("audit")
check(code == 1 and all(f"rule={n} " in out for n in range(1, 6)), f"the audit names each broken rule (got {out!r})")
check(rows()["a#1"]["status"] == "queued", "a plain audit changes nothing")
code, out, err = plan("audit", "--migrate")
now = rows()
check(now["a#1"]["status"] == "merged" and "a#4" not in now and now["a#5"]["status"] == "queued"
      and now["a#2"]["reason"] == "why" and "rule=1" not in out and "rule=3 a#2" in out,
      f"--migrate settles the rows and keeps the note as the reason; what needs a person is left (got {out!r})")
store(row("a#1"), world={"a#1": OPEN})
check(plan("audit")[0] == 0, "a plan with nothing wrong exits 0")
store(row("a#1"), world={})
code, out, err = plan("audit")
check(code == 3 and "PLAN_AUDIT=unknown" in out, f"a plan that could not be read is unknown, not clean (got {out!r})")

# ---- the lock: state is read before it, and judged on what the lock loads --------------------------

store(held("a#1", "z#1"), world={"a#1": OPEN, "z#1": DONE, "z#2": OPEN})
_read = facts.read_issues


def _read_then_race(refs, parents):
    check(not _PLAN.with_name(_PLAN.name + ".lock").exists(), "GitHub is read before the plan lock is taken")
    doc = json.loads(_PLAN.read_text(encoding="utf-8"))
    doc["queue"][0]["blocked_by"] = "z#2"  # another writer re-parks the row while GitHub answers
    _PLAN.write_text(json.dumps(doc), encoding="utf-8")
    return _read(refs, parents)


facts.read_issues = _read_then_race
cp.update(_PLAN, lambda d: None)
facts.read_issues = _read
check(rows()["a#1"]["status"] == "parked" and rows()["a#1"]["blocked_by"] == "z#2",
      f"a row re-parked meanwhile is judged on its new blocker (got {rows()})")

# ---- finished rows live in `history`, and a position counts queued rows only --------------------------

# A plan written before `history` existed: its finished rows sit in the queue.
old = [row("a#1", "merged", note="abc"), row("a#2"), row("a#3", "closed"), row("a#4", "building"), row("a#5", "gate"),
       held("a#6", "z#1"), row("a#7")]
store(*old, world={"z#1": OPEN})
stored = json.loads(_PLAN.read_text(encoding="utf-8"))
stored.pop("history", None)
_PLAN.write_text(json.dumps(stored), encoding="utf-8")
code, out, err = plan("add", "b#1", "new")
on_disk = json.loads(_PLAN.read_text(encoding="utf-8"))
check(code == 0 and "POSITION=3 of 3 queued" in out.splitlines(),
      f"add prints the place among queued rows, not the row count (got {out!r} {err!r})")
check("rows=6 queued=3 history=2 " in out and "queue=" not in out, f"the summary counts each list by name (got {out!r})")
check([r["ref"] for r in on_disk["queue"]] == ["#2", "#4", "#5", "#6", "#7", "#1"] and on_disk["history"] == [old[0], old[2]],
      f"the first write moves finished rows over whole and in order, and loses none (got {on_disk})")

code, out, _err = plan("move", "b#1", "--to", "1")
check("POSITION=1 of 3 queued" in out.splitlines(), f"move prints the new place (got {out!r})")
code, out, _err = plan("move", "a#4", "--to", "1")
check("POSITION=none reason=building" in out.splitlines(), f"a row that is not queued has no place (got {out!r})")

store(row("a#1", "merged"), row("a#2", after="a#1"), world={"a#2": OPEN})  # GitHub says nothing about a#1
code, out, _err = plan("add", "a#3", "third")
check("after" not in rows()["a#2"] and "PLAN_UNBLOCKED=a#2" in out, f"--after on a row in the history still clears (got {out!r})")

before = _PLAN.read_bytes()
for argv, word in ((("add", "a#1", "again"), "history"), (("move", "a#1", "--to", "1"), "no place in the queue"),
                   (("add", "b#2", "wave", "--children", "a#1"), "already on the plan")):
    code, _out, err = plan(*argv)
    check(code == 2 and word in err and _PLAN.read_bytes() == before, f"{argv} on a finished ref is refused (got {err!r})")
code, _out, err = plan("set", "a#1", "--note", "abc1234")
check(code == 0 and cp.load(_PLAN)["history"][0]["note"] == "abc1234", f"a finished row's note can still be set (got {err!r})")
code, _out, err = plan("set", "a#1", "--status", "queued")
check(code == 0 and [r["ref"] for r in cp.load(_PLAN)["queue"]] == ["#2", "#3", "#1"] and cp.load(_PLAN)["history"] == [],
      f"a reopened row goes back to the end of the queue (got {err!r})")
plan("set", "a#1", "--status", "merged")
code, _out, err = plan("remove", "a#1")
check(code == 0 and "a#1" not in rows(), f"remove reaches the history (got {err!r})")

both = cp.load(_PLAN)
both["history"] = [row("a#2", "merged"), row("a#9")]
found = " ".join(cp.validate(both))
check("history[0]: a#2 is already queued" in found and "history[1].status" in found,
      f"one ref sits in one list, and the history takes finished rows only (got {found!r})")

# ---- closed_at: the time a row finished, the same as its journal line -----------------------------


def stamps() -> dict:
    """`{ref: ts}` of the journal's closing lines, newest winning."""
    lines = [json.loads(line) for line in _JOURNAL.read_text(encoding="utf-8").splitlines()]
    return {e["ref"]: e["ts"] for e in lines if e["kind"] == "merged" or e["text"].startswith("closed, not planned")}


store(row("a#1"), row("a#2"), row("a#3", "merged"), world={"a#2": DROPPED})
code, out, err = plan("set", "a#1", "--status", "merged")
now = rows()
check(code == 0 and {ref: now[ref].get("closed_at") for ref in ("a#1", "a#2")} == stamps(),
      f"a row set merged or closed out by a write gets its journal line's time (got {now}, {stamps()})")
check("closed_at" not in now["a#3"], "a row already finished when the file was loaded gets no invented time")
plan("set", "a#1", "--status", "queued")
check("closed_at" not in rows()["a#1"], "a re-queued row loses closed_at")
_JOURNAL.unlink()
cp.update(_PLAN, lambda d: cp.set_item(d, "a#1", "merged"), now=cp.parse_stamp("2030-05-06T07:08:09Z"))
check(rows()["a#1"]["closed_at"] == "2030-05-06T07:08:09Z", "closed again, it gets the new time")

store(row("a#1", "merged"), row("a#2", "closed"), row("a#3", "merged"), world={})
_JOURNAL.write_text("".join(json.dumps({"ts": ts, "kind": kind, "ref": ref, "text": text}) + "\n" for ts, kind, ref, text in (
    ("2026-01-02T00:00:00Z", "merged", "a#1", "merged: once"),
    ("2026-01-03T00:00:00Z", "merged", "a#1", "merged: again"),
    ("2026-01-04T00:00:00Z", "note", "a#1", "closed out a#1"),
    ("2026-01-05T00:00:00Z", "note", "a#2", "closed, not planned: title a#2"),
    ("2026-01-06T00:00:00Z", "parked", "a#3", "parked: title a#3"))), encoding="utf-8")
code, out, err = plan("audit", "--migrate")
now = rows()
check([now[f"a#{n}"].get("closed_at") for n in (1, 2, 3)] == ["2026-01-03T00:00:00Z", "2026-01-05T00:00:00Z", None]
      and "closed_at=2" in out,
      f"--migrate backfills from the newest closing line and leaves a row with none without (got {now}, {out!r})")

# ---- what GitHub's answer means ----------------------------------------------------------------------

check(facts.task_children("a", "- [ ] #1 step\n- [x] 2. me/b#2\n- see #3\n* [ ] https://github.com/me/c/issues/4\n"
                          "- [ ] prose only\n") == ["a#1", "b#2", "c#4"], "children are the task-list items' issues")


class _Reply:
    returncode = 1  # `gh` exits 1 when any one ref does not resolve, and still prints the rest
    stdout = json.dumps({"data": {"r0": {"item": {"__typename": "PullRequest", "state": "MERGED"}}, "r1": {"item": None}}})


_run_gh = gh_issue_fetch.git_run.run_gh
gh_issue_fetch.git_run.run_gh = lambda *a, **k: _Reply()
check(list(gh_issue_fetch.fetch_states(["a#1", "a#2"])) == ["a#1"], "a partial answer keeps what was read and omits the rest")
gh_issue_fetch.git_run.run_gh = _run_gh
check(facts._parse("a#1", {"__typename": "PullRequest", "state": "MERGED"}).completed
      and not facts._parse("a#1", {"__typename": "Issue", "state": "CLOSED", "stateReason": "NOT_PLANNED"}).completed
      and facts._parse("a#1", {"__typename": "Issue", "state": "CLOSED", "stateReason": None}).completed,
      "merged and completed are done work; not planned is not")

_h.report_and_exit("test_plan_groups")
