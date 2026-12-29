"""chief_ops drain: a parked `blocked-by` row is re-queued once its blocker is merged in the plan or
closed on GitHub, and only then (fleet-config#2710). An open or unreadable blocker keeps it parked;
an `owner` row whose label is still on and an `umbrella` row stay parked; `slots-idle` counts the row the same way drain would.

No live launcher, no `gh`: the launcher transport and the issue-state reader are replaced, and every
state file lives in a throwaway directory.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/chief_ops/drain/test_drain_unblock.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

# The chief_ops suites' shared preamble lives one folder up.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _suite import _h, _session_card, check, co  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

# isort: split
import chief_plan  # noqa: E402
from chief import journal  # noqa: E402
from chief.drain import drain  # noqa: E402
from chief.plan_groups import facts  # noqa: E402

_TMP = Path(tempfile.mkdtemp(prefix="chief_drain_unblock_"))
_TOML = _TMP / "projects.toml"
_TOML.write_text('[app-a]\ncwd_prefix = "<root>/app-a"\n', encoding="utf-8")
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(_TMP / "state")
os.environ["FLEET_PROJECTS_TOML"] = str(_TOML)
os.environ.pop(co.LAUNCHER_SESSION_ID_ENV_VAR, None)

_PLAN = _TMP / "plan.json"
_JOURNAL = journal.journal_for_plan(_PLAN)
_BRIEF = _TMP / "brief.md"
_BRIEF.write_text("Issue: the hand-written scope for this lane.\n", encoding="utf-8")
_CLOSED = {"state": "CLOSED", "labels": []}
_OPEN = {"state": "OPEN", "labels": []}


class FakeLauncher:
    """Drain on, cap 3, no live lane; every start is a new card."""

    def __init__(self):
        self.cards = []
        self.posted = []

    def request(self, base_url, path, method="GET", body=None, timeout=10.0):
        if path == "/api/board/chief/settings":
            return {"settings": {"auto_drain": True, "worker_cap": 3, "worker_cap_scope": "all",
                                 "chief_ask_when_lane_free": True}}
        if path in ("/api/board", co.launcher.FRESH_BOARD_PATH):
            return {"columns": {"claude_turn": list(self.cards), "your_turn": []},
                    "live_sessions": {"available": True}, "stale": False}
        if path == "/api/jobs":
            return {"jobs": []}
        if path == "/api/board/issues/start":
            self.posted.append(body)
            sid = f"lane{len(self.posted)}"
            self.cards.append(_session_card(project=body["repo"], session_id=sid))
            return {"session": {"session_id": sid}, "launched": f"/issue-start {body['number']}"}
        raise AssertionError(f"unexpected path: {path}")


def _parked(ref, kind, blocker=None, brief=True):
    """A parked row written as `plan set --status parked --kind ...` leaves it (no owner-label read)."""
    repo, local = chief_plan.split_ref(ref)
    row = {"repo": repo, "ref": local, "title": f"title {ref}", "status": "parked", "kind": kind}
    if blocker:
        row["blocked_by"] = blocker
    if brief:
        row["brief"] = str(_BRIEF)
    return row


def _plan(*rows):
    plan = chief_plan.empty_plan()
    plan["queue"] = [dict(row) for row in rows]
    return plan


def _patched(states, reads):
    """Replace the launcher and the issue-state reader; `reads` collects each `(repo, number)` read."""
    def _state(repo, number, owner=None):
        reads.append((repo, number))
        return states.get((repo, number)) or _OPEN
    return _state


def _call(fake, states, fn, reads=None):
    reads = [] if reads is None else reads
    prior = (co.launcher._request, co.launcher.fetch_issue_state, co.chief_managed.mark, facts.read_issues)

    def _issues(refs, parents):
        found = {}
        for ref in refs:
            repo, local = chief_plan.split_ref(ref)
            reads.append((repo, int(local[1:])))
            state = states.get((repo, int(local[1:]))) or _OPEN
            if "error" not in state:
                found[ref.lower()] = facts.Issue(state["state"] == "CLOSED", True,
                                                 frozenset(label["name"] for label in state["labels"]))
        return found

    facts.read_issues = _issues
    co.launcher._request = fake.request
    co.launcher.fetch_issue_state = _patched(states, reads)
    co.chief_managed.mark = lambda *a, **k: {}
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = fn()
    finally:
        co.launcher._request, co.launcher.fetch_issue_state, co.chief_managed.mark, facts.read_issues = prior
    return rc, out.getvalue()


def _drain(fake, states, plan=None, dry_run=False, reads=None):
    if plan is not None:
        remove_dir(_TMP / "state")
        _JOURNAL.unlink(missing_ok=True)
        _PLAN.write_text(json.dumps({**plan, "updated_at": "2026-12-21T00:00:00Z"}), encoding="utf-8")
    args = argparse.Namespace(dry_run=dry_run, plan_file=str(_PLAN), base_url=co.DEFAULT_BASE_URL)
    rc, out = _call(fake, states, lambda: drain.cmd_drain(args, fetch=lambda: ([], [])), reads)
    return rc, out, chief_plan.load(_PLAN)


def _rows(doc):
    return {f"{r['repo']}{r['ref']}": r for r in doc["queue"]}


def _unblock_notes():
    if not _JOURNAL.exists():
        return []
    entries = [json.loads(line) for line in _JOURNAL.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [(e["ref"], e["text"]) for e in entries if e["text"].startswith("unblocked:")]


# ---- one plan, every case ---------------------------------------------------------

_MIXED = _plan(
    _parked("app-a#1", "blocked-by", "app-b#10"),      # blocker closed on GitHub
    _parked("app-a#2", "blocked-by", "app-b#20"),      # blocker still open
    _parked("app-a#3", "blocked-by", "app-b#30"),      # blocker unreadable
    _parked("app-a#4", "owner"),                       # the owner label is still on
    _parked("app-a#5", "umbrella"),                    # an umbrella never clears itself
    _parked("app-c#6", "blocked-by", "app-b#40"),      # blocker marked merged in the plan
    {"repo": "app-b", "ref": "#40", "title": "the merged blocker", "status": "merged"},
)
_STATES = {("app-b", 10): _CLOSED, ("app-b", 30): {"error": "gh error"}, ("app-b", 40): _OPEN,
           ("app-a", 4): {"state": "OPEN", "labels": [{"name": "needs-owner"}]}}

fake = FakeLauncher()
reads = []
rc, out, doc = _drain(fake, _STATES, plan=_MIXED, reads=reads)
rows = _rows(doc)
check(rc == 0, f"the drain pass succeeds (got rc={rc}, {out!r})")
check(rows["app-a#1"]["status"] in ("queued", "building") and "kind" not in rows["app-a#1"]
      and "blocked_by" not in rows["app-a#1"],
      f"a row whose blocker closed is queued, its kind and blocker dropped (got {rows['app-a#1']})")
check(rows["app-c#6"]["status"] in ("queued", "building") and "blocked_by" not in rows["app-c#6"],
      f"a row whose blocker is merged in the plan is queued (got {rows['app-c#6']})")
check(rows["app-a#2"]["status"] == "parked" and rows["app-a#2"]["blocked_by"] == "app-b#20",
      f"a row whose blocker is still open stays parked (got {rows['app-a#2']})")
check(rows["app-a#3"]["status"] == "parked" and rows["app-a#3"]["blocked_by"] == "app-b#30",
      f"a row whose blocker cannot be read stays parked (got {rows['app-a#3']})")
check([(rows[ref]["status"], rows[ref]["kind"]) for ref in ("app-a#4", "app-a#5")]
      == [("parked", "owner"), ("parked", "umbrella")], "a still-labelled owner row and an umbrella stay parked")
check("DRAIN_UNBLOCKED=app-a#1 blocker=app-b#10" in out and "DRAIN_UNBLOCKED=app-c#6 blocker=app-b#40" in out
      and "DRAIN_UNBLOCKED=app-a#2" not in out and "DRAIN_UNBLOCKED=app-a#3" not in out,
      f"each promotion prints one DRAIN_UNBLOCKED line (got {out!r})")
check(_unblock_notes() == [("app-a#1", "unblocked: app-a#1 (blocker app-b#10 closed)"),
                           ("app-c#6", "unblocked: app-c#6 (blocker app-b#40 closed)")],
      f"each promotion writes one journal line (got {_unblock_notes()})")
check([(b["repo"], b["number"]) for b in fake.posted] == [("app-a", 1), ("app-c", 6)],
      f"the re-queued rows start in free slots under the normal queued-row rules (got {fake.posted})")

# A second pass is a no-op: nothing more is promoted or journalled.
rc, out, doc = _drain(fake, _STATES)
check("DRAIN_UNBLOCKED" not in out and len(_unblock_notes()) == 2,
      f"the promotion is idempotent across passes (got {out!r}, {_unblock_notes()})")

# A re-queued row still needs its own brief: with none it is queued but not started.
fake = FakeLauncher()
rc, out, doc = _drain(fake, _STATES, plan=_plan(_parked("app-a#7", "blocked-by", "app-b#10", brief=False)))
check(_rows(doc)["app-a#7"]["status"] == "queued" and not fake.posted
      and "DRAIN_SKIPPED=app-a#7 reason=no-brief" in out,
      f"a re-queued row with no brief is queued but not dispatched (got {out!r})")

# A dry run previews the promotion and writes nothing.
fake = FakeLauncher()
rc, out, doc = _drain(fake, _STATES, plan=_plan(_parked("app-a#1", "blocked-by", "app-b#10")), dry_run=True)
check("DRAIN_WOULD_UNBLOCK=app-a#1 blocker=app-b#10" in out and "DRAIN_WOULD_DISPATCH=app-a#1" in out,
      f"a dry run previews the promotion and its dispatch (got {out!r})")
check(_rows(doc)["app-a#1"]["status"] == "parked" and not _unblock_notes() and not fake.posted,
      "a dry run writes no plan, no journal and dispatches nothing")

# ---- slots-idle agrees with drain ------------------------------------------------------

for label, states, want in (("closed", _STATES, "reason=dispatchable-rows"),
                            ("open", {("app-b", 10): _OPEN}, "reason=no-eligible-rows")):
    remove_dir(_TMP / "state")
    _PLAN.write_text(json.dumps({**_plan(_parked("app-a#1", "blocked-by", "app-b#10")),
                                 "updated_at": "2026-12-21T00:00:00Z"}), encoding="utf-8")
    args = argparse.Namespace(plan_file=str(_PLAN), base_url=co.DEFAULT_BASE_URL)
    rc, out = _call(FakeLauncher(), states, lambda: drain.cmd_slots_idle(args))
    check(want in out, f"slots-idle with the blocker {label} reads {want} (got {out!r})")
    check(chief_plan.load(_PLAN)["queue"][0]["status"] == "parked", f"slots-idle ({label}) writes nothing")

remove_dir(_TMP)
_h.report_and_exit("test_drain_unblock")
