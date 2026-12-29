"""chief_ops drain queue triggers: a label, a red default-branch workflow and a schedule each add
exactly one plan row carrying `trigger`, only behind their own switch, only for owner-authored
issues without an owner-check label, never twice for the same event (fleet-config#2463).

No live launcher, no `gh`: the launcher transport, the issue fetch and every CI reader are
replaced, and every state file lives in a throwaway directory.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/chief_ops/drain/test_drain_triggers.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _suite import _h, check, co  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

# isort: split
import chief_plan  # noqa: E402
from chief import triggers  # noqa: E402
from chief.drain import drain  # noqa: E402

_TMP = Path(tempfile.mkdtemp(prefix="chief_drain_triggers_"))
_TOML = _TMP / "projects.toml"
_TOML.write_text('[site]\ncwd_prefix = "<root>/site"\nauto_ship = false\n\n'
                 '[app-a]\ncwd_prefix = "<root>/app-a"\n', encoding="utf-8")
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(_TMP / "state")
os.environ["FLEET_PROJECTS_TOML"] = str(_TOML)
os.environ.pop(co.LAUNCHER_SESSION_ID_ENV_VAR, None)

_OWNER = triggers.OWNER
_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def _issue(repo, number, labels=(), author=_OWNER, title="work"):
    return {"number": number, "title": title, "body": "plain issue", "author": {"login": author} if author else None,
            "labels": [{"name": name} for name in labels], "repository": {"name": repo}}


def _on(**extra):
    return {"auto_drain": True, "trigger_label": False, "trigger_label_name": "chief-queue",
            "trigger_ci": False, "trigger_schedule": False, "trigger_schedules": [], **extra}


def _ledger(events=(), marks=None):
    return {"version": 1, "refs": {}, "events": {event: {"ref": "x#1", "at": "2026-12-01T00:00:00Z"}
                                                 for event in events}, "marks": marks or {}}


def _collect(settings, issues, taken=None, ledger=None, now=_NOW, unread=(), dry_run=False):
    return triggers.collect(settings, issues, set(unread), dict(taken or {}), ledger or _ledger(),
                            {"site"}, now, dry_run)


# ---- switches: off, missing or unreadable queue nothing --------------------------------

_labelled = [_issue("app-a", 1, labels=("chief-queue",))]
for name, settings in (("all off", _on()), ("missing keys", {"auto_drain": True}),
                       ("unreadable", None), ("non-boolean", _on(trigger_label="yes"))):
    picked = _collect(settings, _labelled)
    check(not picked.adds and not picked.events, f"triggers {name}: nothing is queued (got {picked.adds})")
check(any("DRAIN_TRIGGER_LABEL=off reason=settings-unreadable" in line for line in _collect(None, []).lines),
      "an unreadable settings block says so per trigger")
check(not _collect(_on(), []).lines, "a trigger switched off prints nothing")
check(any("setting-missing" in line for line in _collect({"auto_drain": True}, []).lines),
      "a trigger setting the launcher does not serve says so")
check(any("label-name-unreadable" in line for line in _collect(_on(trigger_label=True, trigger_label_name=""), _labelled).lines)
      and not _collect(_on(trigger_label=True, trigger_label_name=""), _labelled).adds,
      "an empty label name queues nothing and says so")


# ---- label ------------------------------------------------------------------------

_label_issues = [
    _issue("app-a", 1, labels=("chief-queue",), title="queue me\nplease"),
    _issue("app-a", 2, labels=("Chief-Queue",), author="stranger"),
    _issue("app-a", 3, labels=("chief-queue", "needs-owner")),
    _issue("app-a", 4, labels=("chief-queue", "needs-validation")),
    _issue("app-a", 5, labels=("chief-queue", "audit-meta")),
    _issue("app-a", 6, labels=("chief-queue",)),
    _issue("app-a", 7, labels=("chief-queue",)),
    _issue("site", 8, labels=("chief-queue",)),
    _issue("app-a", 9, labels=("enhancement",)),
    _issue("app-a", 10, labels=("chief-queue",), author=None),
]
picked = _collect(_on(trigger_label=True), _label_issues, taken={"app-a#6": ""},
                  ledger=_ledger(events=("label:app-a#7",)))
skips = dict(picked.skips)
check([a["ref"] for a in picked.adds] == ["app-a#1"], f"only the eligible labelled issue is queued (got {picked.adds})")
check(picked.adds[0]["trigger"] == "label" and picked.adds[0]["model"] is None
      and picked.adds[0]["title"] == "queue me please" and picked.adds[0]["kind"] == triggers.ISSUE_KIND,
      f"a label row carries trigger=label, no model and a flat title (got {picked.adds[0]})")
check(list(picked.events) == ["label:app-a#1"], f"the label event is recorded (got {list(picked.events)})")
check(skips.get("app-a#2") == "not-owner-authored trigger=label", "a stranger's labelled issue is never queued")
check(skips.get("app-a#10") == "author-unknown trigger=label", "an issue with no readable author is never queued")
check(skips.get("app-a#3") == "label-needs-owner trigger=label", "needs-owner is excluded")
check(skips.get("app-a#4") == "label-needs-validation trigger=label", "needs-validation is excluded")
check(skips.get("app-a#5") == "label-audit-meta trigger=label", "audit-meta is excluded")
check(skips.get("app-a#6") == "in-plan trigger=label", "a ref already in the plan is not queued twice")
check(skips.get("app-a#7") == "removed-from-plan trigger=label", "a removed row is not re-added by the same label event")
check(skips.get("site#8") == "auto-ship-off trigger=label", "an auto_ship = false repo is excluded")
check("app-a#9" not in skips, "an issue without the label is not the label trigger's business")


# ---- schedule -----------------------------------------------------------------------

def _local(day_offset, hh, mm):
    base = _NOW.astimezone()
    return datetime(base.year, base.month, base.day, hh, mm).astimezone() + timedelta(days=day_offset)


_due = _local(0, 9, 30)
_entry = {"every": "daily", "at": "09:30", "ref": "app-a#20", "brief": "C:/briefs/b.md"}
_sched_issues = [_issue("app-a", 20), _issue("app-a", 21, author="stranger"), _issue("app-a", 22, labels=("needs-owner",))]
_since = _due - timedelta(minutes=5)
_now = _due + timedelta(minutes=5)

picked = _collect(_on(trigger_schedule=True, trigger_schedules=[_entry]), _sched_issues, now=_now)
check(not picked.adds and picked.marks.get(triggers.MARK_SCHEDULE)
      and "DRAIN_TRIGGER_SCHEDULE=armed reason=first-pass" in picked.lines,
      "the first pass with the schedule switch on only records the time (no backfill)")

_marks = {triggers.MARK_SCHEDULE: _since.astimezone(timezone.utc).isoformat()}
picked = _collect(_on(trigger_schedule=True, trigger_schedules=[_entry]), _sched_issues,
                  ledger=_ledger(marks=_marks), now=_now)
check([a["ref"] for a in picked.adds] == ["app-a#20"] and picked.adds[0]["trigger"] == "schedule"
      and picked.adds[0]["brief"] == "C:/briefs/b.md", f"a due entry queues its ref once with its brief (got {picked.adds})")
_event = next(iter(picked.events), "")
check(len(picked.events) == 1 and _event.startswith("schedule:app-a#20:"), f"one event per due time (got {picked.events})")

picked = _collect(_on(trigger_schedule=True, trigger_schedules=[_entry]), _sched_issues,
                  ledger=_ledger(events=(_event,), marks=_marks), now=_now)
check(not picked.adds and dict(picked.skips).get("app-a#20") == "removed-from-plan trigger=schedule",
      "a removed schedule row is not re-added by the same due time")

_later = {triggers.MARK_SCHEDULE: _now.astimezone(timezone.utc).isoformat()}
picked = _collect(_on(trigger_schedule=True, trigger_schedules=[_entry]), _sched_issues,
                  ledger=_ledger(marks=_later), now=_now + timedelta(hours=1))
check(not picked.adds and not picked.skips, "an entry that has not fallen due since the last pass queues nothing")

picked = _collect(_on(trigger_schedule=True, trigger_schedules=[_entry]), _sched_issues,
                  ledger=_ledger(marks=_later), now=_now + timedelta(days=1))
check([a["ref"] for a in picked.adds] == ["app-a#20"], "the next day's due time is a new event")

_week = {triggers.MARK_SCHEDULE: (_now - timedelta(days=40)).astimezone(timezone.utc).isoformat()}
picked = _collect(_on(trigger_schedule=True, trigger_schedules=[_entry]), _sched_issues, ledger=_ledger(marks=_week), now=_now)
check(len(picked.adds) == 1 and len(picked.events) == triggers.SCHEDULE_LOOKBACK_DAYS + 1,
      f"a long gap queues the entry once, with the missed due times of the lookback only (got {len(picked.events)})")

_weekday = triggers.WEEKDAYS[_due.weekday()]
_other = triggers.WEEKDAYS[(_due.weekday() + 1) % 7]
check(triggers.due_times({"every": _weekday, "at": "09:30"}, _since, _now) == [_due]
      and triggers.due_times({"every": _other, "at": "09:30"}, _since, _now) == [],
      "a weekday entry falls due only on its weekday")

_bad = [{"every": "someday", "at": "09:30", "ref": "app-a#20"}, {"every": "daily", "at": "9:30", "ref": "app-a#20"},
        {"every": "daily", "at": "09:30", "ref": "not a ref"}, "a string",
        {"every": "daily", "at": "09:30", "ref": "app-a#21"}, {"every": "daily", "at": "09:30", "ref": "app-a#22"},
        {"every": "daily", "at": "09:30", "ref": "app-a#99"}, {"every": "daily", "at": "09:30", "ref": "gone#3"}]
picked = _collect(_on(trigger_schedule=True, trigger_schedules=_bad), _sched_issues,
                  ledger=_ledger(marks=_marks), now=_now, unread=("gone",))
reasons = [reason for _, reason in picked.skips]
check(not picked.adds, f"no bad, foreign, gated or unreadable entry is queued (got {picked.adds})")
check(reasons.count("entry-unreadable trigger=schedule") == 4, f"each unparseable entry says so (got {reasons})")
check(dict(picked.skips).get("app-a#21") == "not-owner-authored trigger=schedule", "a stranger's issue is never scheduled")
check(dict(picked.skips).get("app-a#22") == "label-needs-owner trigger=schedule", "an owner-check label blocks a schedule")
check(dict(picked.skips).get("app-a#99") == "issue-not-open trigger=schedule", "a closed issue is not scheduled")
check(dict(picked.skips).get("gone#3") == "fetch-error trigger=schedule", "an unread repo is unknown, not closed")
check(any("schedules-unreadable" in line for line in _collect(
      _on(trigger_schedule=True, trigger_schedules="nope"), [], ledger=_ledger(marks=_marks), now=_now).lines),
      "an unreadable schedule list says so")


# ---- red CI ---------------------------------------------------------------------------

_WORKFLOW_IDS = {"gate": 11, "docs": 12, "lint": 13}


def _run(rid, conclusion, workflow="gate", status="completed"):
    return {"databaseId": rid, "workflowName": workflow, "workflowDatabaseId": _WORKFLOW_IDS[workflow],
            "status": status, "conclusion": conclusion,
            "url": f"https://github.com/o/r/actions/runs/{rid}"}


_streak = [_run(9, None, status="in_progress"), _run(8, "failure"), _run(7, "cancelled"), _run(6, "failure"),
           _run(5, "success"), _run(4, "failure"), _run(3, "success", workflow="docs")]
check(triggers.red_streaks(_streak) == [{"workflow": "gate", "workflow_id": 11, "run_id": 6, "url": _streak[3]["url"]}],
      f"a streak starts at its first red run after the last green one (got {triggers.red_streaks(_streak)})")
check(triggers.red_streaks([_run(2, "success"), _run(1, "failure")]) == [], "a workflow green again has no streak")
check(triggers.red_streaks([]) == [], "no runs, no streak")

_title, _body = triggers.red_issue_text("main", {"workflow": "gate", "run_id": 6, "url": _streak[3]["url"]})
check(_title == "main is red: gate" and "gate" in _body and _streak[3]["url"] in _body and ":\\" not in _body,
      "the red-CI issue names only the workflow, the branch and GitHub's run link")


class _Ci:
    def __init__(self, runs=None, fail_repos=(), repos=None, open_fails=False, states=None):
        # Workflow id -> the state GitHub reports; an exception makes that read fail.
        self.states = states or {}
        self.runs = runs or {}
        self.fail_repos = set(fail_repos)
        self.repos = repos
        self.opened = []
        self.reads = 0
        self.open_fails = open_fails

    def list_repos(self):
        if isinstance(self.repos, Exception):
            raise self.repos
        return self.repos if self.repos is not None else {name: "main" for name in self.runs}

    def runs_of(self, repo, branch):
        self.reads += 1
        if repo in self.fail_repos:
            raise RuntimeError("HTTP 502")
        return self.runs.get(repo, [])

    def run_gh(self, args, **_):
        """The workflow-state read, `gh api repos/<owner>/<repo>/actions/workflows/<id>`."""
        assert args[0] == "api", f"unexpected gh call: {args}"
        state = self.states.get(int(args[1].rsplit("/", 1)[-1]), "active")
        if isinstance(state, Exception):
            return argparse.Namespace(returncode=1, stdout="", stderr=str(state))
        return argparse.Namespace(returncode=0, stdout=json.dumps({"state": state}), stderr="")

    def open_issue(self, repo, branch, streak):
        if self.open_fails:
            raise RuntimeError("label refused")
        self.opened.append((repo, branch, streak["workflow"]))
        return {"number": 100 + len(self.opened), "title": f"{branch} is red", "repository": {"name": repo}}


def _ci(ci, open_issues=(), taken=None, seen=(), last=None, now=_NOW, dry_run=False):
    picked = triggers.Picked()
    prior, triggers.git_run.run_gh = triggers.git_run.run_gh, ci.run_gh
    try:
        triggers.select_ci({triggers._ref(i).lower(): i for i in open_issues}, dict(taken or {}), set(seen), {"site"},
                           last, now, dry_run, picked, ci.list_repos, ci.runs_of, ci.open_issue)
    finally:
        triggers.git_run.run_gh = prior
    return picked


_red = [_run(2, "failure"), _run(1, "success")]
ci = _Ci({"app-a": _red, "app-b": [_run(5, "success")], "app-c": _red, "app-d": _red, "site": _red, "app-e": _red},
         fail_repos=("app-e",))
picked = _ci(ci, open_issues=[_issue("app-c", 40, labels=("ci-red-main",))], taken={"app-d#41": "ci-red"})
check([a["ref"] for a in picked.adds] == ["app-a#101"] and picked.adds[0]["trigger"] == "ci"
      and picked.adds[0]["kind"] == triggers.CI_RUN_KIND and ci.opened == [("app-a", "main", "gate")],
      f"a new red streak opens one issue and queues one row (got {picked.adds}, opened {ci.opened})")
check(list(picked.events) == ["ci:app-a:gate:2"], f"the streak event is recorded (got {list(picked.events)})")
skips = dict(picked.skips)
check(skips.get("app-c:gate") == "red-main-open trigger=ci", "a repo with an open ci-red-main issue gets no second one")
check(skips.get("app-d:gate") == "red-main-open trigger=ci", "a repo with a red row in the plan gets no second one")
check(skips.get("site:gate") == "auto-ship-off trigger=ci", "an auto_ship = false repo is excluded")
check(skips.get("app-e", "").startswith("ci-unreadable (HTTP 502)"), "an unreadable run list says so and is never green")
check(picked.marks.get(triggers.MARK_CI) == "2026-12-07T12:00:00Z", "the CI read time goes in the ledger")

ci = _Ci({"app-a": [_run(3, "failure", workflow="gate"), _run(2, "failure", workflow="lint"), _run(1, "success")]})
picked = _ci(ci)
check(len(ci.opened) == 1 and len(picked.adds) == 1, "two red workflows in one repo open one issue")

ci = _Ci({"app-a": _red})
picked = _ci(ci, seen=("ci:app-a:gate:2",))
check(not picked.adds and not ci.opened and dict(picked.skips).get("app-a:gate") == "removed-from-plan trigger=ci",
      "a removed red row is not re-added by the same streak")

ci = _Ci({"app-a": _red})
picked = _ci(ci, last=_NOW - timedelta(minutes=10))
check(ci.reads == 0 and not picked.adds and any("read-recently" in line for line in picked.lines),
      "CI is read at most every 15 minutes")
picked = _ci(ci, last=_NOW - timedelta(minutes=16))
check(ci.reads == 1 and len(picked.adds) == 1, "past 15 minutes CI is read again")

ci = _Ci({"app-a": _red})
picked = _ci(ci, dry_run=True)
check(not ci.opened and not picked.adds and not picked.marks and any(l.startswith("DRAIN_WOULD_OPEN=app-a") for l in picked.lines),
      "a dry run opens no issue and records nothing")

ci = _Ci({"app-a": _red}, open_fails=True)
picked = _ci(ci)
check(not picked.adds and not picked.events and dict(picked.skips).get("app-a", "").startswith("ci-issue-open-failed"),
      "a refused issue open queues nothing and records no event")

ci = _Ci(repos=RuntimeError("gh down"))
picked = _ci(ci)
check(not picked.adds and not picked.marks and any("DRAIN_TRIGGER_CI=unknown reason=repos-unreadable" in l for l in picked.lines),
      "an unreadable repo list is unknown, queues nothing and keeps the read time")


# A red streak counts only while its workflow is still active (fleet-config#2734).
for _state in ("deleted", "disabled_manually", "disabled_inactivity", "disabled_fork"):
    ci = _Ci({"app-a": _red}, states={11: _state})
    picked = _ci(ci)
    check(not ci.opened and not picked.adds and not picked.events
          and dict(picked.skips).get("app-a:gate") == f"workflow-{_state} trigger=ci",
          f"a {_state} workflow's red streak opens no issue (got {ci.opened}, {picked.skips})")

for _state in (RuntimeError("HTTP 502"), "something_new", None):
    ci = _Ci({"app-a": _red}, states={11: _state})
    picked = _ci(ci)
    check(not ci.opened and not picked.adds and not picked.events
          and dict(picked.skips).get("app-a:gate", "").startswith("workflow-state-unknown"),
          f"a workflow state of {_state!r} is unknown, not active-red (got {ci.opened}, {picked.skips})")

ci = _Ci({"app-a": [_run(3, "failure", workflow="lint"), _run(2, "failure"), _run(1, "success")]},
         states={13: "deleted"})
picked = _ci(ci)
check(ci.opened == [("app-a", "main", "gate")], f"a dead workflow does not hide an active red one (got {ci.opened})")


# ---- the ledger keeps events and marks; old schedule events are pruned ---------------

_old = {"schedule:a#1:2026-10-01T09:30": {"ref": "a#1", "at": "2026-10-01T09:30:00Z"},
        "label:a#2": {"ref": "a#2", "at": "2026-01-01T00:00:00Z"}}
_merged = triggers.merge_events(_old, {"label:a#3": {"ref": "a#3", "at": "2026-12-07T12:00:00Z"}}, _NOW)
check(set(_merged) == {"label:a#2", "label:a#3"}, f"old schedule events are pruned, label events kept (got {set(_merged)})")

_bad_plan = {**chief_plan.empty_plan(), "updated_at": "2026-12-07T12:00:00Z"}
chief_plan.add_item(_bad_plan, "app-a#1", "x", trigger="label")
check(not chief_plan.validate(_bad_plan), "a row with a known trigger validates")
_bad_plan["queue"][0]["trigger"] = "webhook"
check(any("trigger" in error for error in chief_plan.validate(_bad_plan)), "an unknown trigger fails validation")
try:
    chief_plan.add_item(chief_plan.empty_plan(), "app-a#1", "x", trigger="webhook")
    _refused = False
except ValueError:
    _refused = True
check(_refused, "add_item refuses an unknown trigger")


# ---- cmd_drain end to end: the row lands in the plan with its trigger, once --------------

class _Launcher:
    def __init__(self, settings):
        self.settings = settings
        self.posted = []

    def request(self, base_url, path, method="GET", body=None, timeout=10.0):
        if path == "/api/board/chief/settings":
            return {"settings": {"worker_cap": 0 if self.settings.get("cap_zero") else 3,
                                 "worker_cap_scope": "all", **self.settings}}
        if path == "/api/board":
            # A live lane on app-a holds dispatch back, so the run only queues.
            return {"columns": {"claude_turn": [{"session_id": "busy0000", "agent": "claude", "label": "",
                                                 "project": "app-a", "status": "working", "age_seconds": 1,
                                                 "alive": True, "kind": "pty"}], "your_turn": []},
                    "live_sessions": {"available": True}, "stale": False}
        if path == "/api/jobs":
            return {"jobs": []}
        if path == "/api/board/issues/start":
            self.posted.append(body)
            return {"session": {"session_id": "lane1"}}
        raise AssertionError(f"unexpected path: {path}")


def _drain(settings, issues, dry_run=False):
    plan_path = _TMP / "plan.json"
    prior = (co.launcher._request, co.launcher.fetch_issue_state, co.chief_managed.mark)
    fake = _Launcher(settings)
    co.launcher._request = fake.request
    co.launcher.fetch_issue_state = lambda repo, number, owner=None: {"state": "OPEN", "labels": []}
    co.chief_managed.mark = lambda *a, **k: {}
    try:
        args = argparse.Namespace(dry_run=dry_run, plan_file=str(plan_path), base_url=co.DEFAULT_BASE_URL)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = drain.cmd_drain(args, fetch=lambda: (list(issues), []))
    finally:
        co.launcher._request, co.launcher.fetch_issue_state, co.chief_managed.mark = prior
    return rc, out.getvalue(), plan_path, fake


remove_dir(_TMP / "state")
_ledger_path = _TMP / "state" / drain.LEDGER_FILENAME
_issues = [_issue("app-a", 1, labels=("chief-queue",)), _issue("app-a", 2, labels=("chief-queue",), author="stranger")]

rc, out, plan_path, fake = _drain(_on(trigger_label=False), _issues)
check(rc == 0 and not plan_path.exists() and "DRAIN_ADDED" not in out, f"label switch off: nothing queued (got {out!r})")

rc, out, plan_path, fake = _drain(_on(trigger_label=True), _issues, dry_run=True)
check("DRAIN_WOULD_ADD=app-a#1 kind=issue model=default trigger=label" in out and not plan_path.exists()
      and not _ledger_path.exists(), f"dry run previews the trigger row and writes nothing (got {out!r})")

rc, out, plan_path, fake = _drain(_on(trigger_label=True), _issues)
_queue = json.loads(plan_path.read_text(encoding="utf-8"))["queue"]
check([(r["repo"], r["ref"], r.get("trigger"), r.get("model")) for r in _queue] == [("app-a", "#1", "label", None)],
      f"one queued row carrying trigger=label and no model (got {_queue})")
check("DRAIN_SKIPPED=app-a#2 reason=not-owner-authored trigger=label" in out, "the stranger's issue is reported, not queued")
_led = json.loads(_ledger_path.read_text(encoding="utf-8"))
check("label:app-a#1" in _led["events"] and _led["refs"].get("app-a#1", {}).get("kind") == "issue",
      f"the ledger records the event and the ref (got {_led})")

rc, out, plan_path, fake = _drain(_on(trigger_label=True), _issues)
check(len(json.loads(plan_path.read_text(encoding="utf-8"))["queue"]) == 1, "a second pass adds no second row")

chief_plan.update(plan_path, lambda d: d["queue"].clear())
rc, out, plan_path, fake = _drain(_on(trigger_label=True), _issues)
check(not json.loads(plan_path.read_text(encoding="utf-8"))["queue"]
      and "DRAIN_SKIPPED=app-a#1 reason=removed-from-plan" in out, "a removed row stays removed")

# The audit intake's ledger rows survive a trigger write, and an old ledger without events still loads.
_ledger_path.write_text(json.dumps({"version": 1, "refs": {"app-a#9": {"kind": "stale"}}}), encoding="utf-8")
drain.remember(_ledger_path, [], {"label:app-a#5": {"ref": "app-a#5", "at": "2026-12-07T12:00:00Z"}}, {"ci_read": "x"})
_led = json.loads(_ledger_path.read_text(encoding="utf-8"))
check(_led["refs"] == {"app-a#9": {"kind": "stale"}} and "label:app-a#5" in _led["events"] and _led["marks"] == {"ci_read": "x"},
      f"a ledger written before the triggers keeps its refs and gains events and marks (got {_led})")
drain.remember(_ledger_path, [{"ref": "app-a#10", "kind": "stale"}])
check("label:app-a#5" in json.loads(_ledger_path.read_text(encoding="utf-8"))["events"],
      "an audit-only write keeps the trigger events")

remove_dir(_TMP)
_h.report_and_exit("test_drain_triggers")
