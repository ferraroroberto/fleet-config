"""chief_ops drain: the switch, every intake exclusion, dry-run writing nothing, and dispatch
filling free slots from the top of drain's own rows against a fake launcher (fleet-config#1881).

No live launcher, no `gh`, no real lane: the launcher transport, the issue fetch and the
owner-label read are replaced, and every state file lives in a throwaway directory.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/chief_ops/test_drain.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import tempfile
import time
import urllib.error
from pathlib import Path

from _suite import _h, _session_card, check, co  # noqa: E402

# isort: split
import chief_plan  # noqa: E402
from chief import admission, brief_rules, drain, journal, repo_hold, switches  # noqa: E402

_TMP = Path(tempfile.mkdtemp(prefix="chief_drain_"))
_TOML = _TMP / "projects.toml"
_TOML.write_text(
    '[site]\ncwd_prefix = "E:/automation/site"\nauto_ship = false\n\n'
    '[app-a]\ncwd_prefix = "E:/automation/app-a"\n',
    encoding="utf-8",
)
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(_TMP / "state")
os.environ["FLEET_PROJECTS_TOML"] = str(_TOML)
os.environ.pop(co.LAUNCHER_SESSION_ID_ENV_VAR, None)


_OPEN = "## Findings\n\n- [ ] an open finding\n- [x] a fixed one"
# The standing perf-review ledger with no work: tables, no checkbox (parking-manager's shape).
_PERF_CLEAN = ("## Phone-load budgets\n\n| Check | Budget | Measured | |\n|---|---|---|---|\n"
               "| Cold launch: ready (ms) | 3000 | 1212 | ✅ |\n\n## Fixes\n\n_Nothing over budget._\n\n"
               "## Run log\n- 2026-10-31 build `3cbaa9c`: 11 pass, 0 over budget")


def _issue(repo, number, kind="design-drift", labels=(), title="findings", findings=_OPEN):
    body = f"<!-- audit-managed: kind={kind} -->\n\n{findings}" if kind else "plain issue"
    return {"number": number, "title": title, "body": body,
            "labels": [{"name": name} for name in labels], "repository": {"name": repo}}


# ---- the switch ----------------------------------------------------------------

def _switch(reply):
    return switches.settings_switch(reply, drain.SWITCH_KEY, "DRAIN")


check(_switch({"settings": {"auto_drain": True}}) is None, "auto_drain true is on")
check(_switch({"settings": {"auto_drain": False}}) == "DRAIN=off reason=switch-off",
      "auto_drain false is off")
check(_switch({"settings": {"worker_cap": 3}}) == "DRAIN=off reason=setting-missing",
      "a missing auto_drain key reads as off with its own reason")
check((_switch({"settings": {"auto_drain": "yes"}}) or "").startswith(
      "DRAIN=off reason=setting-not-boolean"), "a non-boolean auto_drain is never on")
check(_switch(["not", "a", "dict"]) == "DRAIN=off reason=settings-unreadable",
      "an unreadable settings reply is off")


# ---- intake: each exclusion ------------------------------------------------------

_plan = chief_plan.empty_plan()
chief_plan.add_item(_plan, "app-a#5", "hand-queued", status="merged")
chief_plan.set_lane(_plan, "app-a", "building", item="#6")
_issues = [
    _issue("app-a", 1, title="eligible\nsecond line"),
    _issue("app-a", 2, kind=None),
    _issue("app-a", 3, kind="cleanup-deferred"),
    _issue("app-a", 4, labels=("needs-owner",)),
    _issue("app-a", 5),
    _issue("app-a", 6),
    _issue("app-a", 7),
    _issue("site", 8),
    _issue("app-a", 9, labels=("needs-validation",)),
    _issue("app-a", 10, labels=("audit-meta",)),
    _issue("app-a", 11, kind="perf-review"),
    _issue("app-a", 12, kind="some-new-kind"),
    _issue("app-a", 13, kind="perf-review", findings=_PERF_CLEAN),
    _issue("app-a", 14, findings="## Findings\n\n- [x] fixed\n- [X] also fixed"),
    _issue("app-a", 15, kind="perf-review",
           findings=_PERF_CLEAN.replace("_Nothing over budget._", "- [ ] cold launch over budget")),
]
adds, skips = drain.select_intake(_issues, _plan, {"app-a#7"}, {"site"})
skip_reasons = dict(skips)
check(skip_reasons.get("app-a#13") == "no-open-findings",
      "a perf-review ledger whose Fixes reads 'Nothing over budget' is excluded")
check(skip_reasons.get("app-a#14") == "no-open-findings", "an issue whose findings are all checked is excluded")
check([a["ref"] for a in adds] == ["app-a#1", "app-a#11", "app-a#12", "app-a#15"],
      f"intake adds only the eligible audit issues, in order (got {[a['ref'] for a in adds]})")
check("app-a#2" not in skip_reasons, "an issue with no audit marker is ignored, not reported")
check(skip_reasons.get("app-a#3") == "kind-cleanup-deferred", "cleanup-deferred is excluded")
check(skip_reasons.get("app-a#4") == "label-needs-owner", "needs-owner is excluded")
check(skip_reasons.get("app-a#9") == "label-needs-validation", "needs-validation is excluded")
check(skip_reasons.get("app-a#10") == "label-audit-meta", "the audit-meta ledger is excluded")
check(skip_reasons.get("app-a#5") == "in-plan", "a row already in the plan (any status) is excluded")
check(skip_reasons.get("app-a#6") == "in-plan", "a lane's current item is excluded")
check(skip_reasons.get("app-a#7") == "removed-from-plan", "a ref drain queued before and the chief removed is excluded")
check(skip_reasons.get("site#8") == "auto-ship-off", "an auto_ship = false repo is excluded")
models = {a["ref"]: a["model"] for a in adds}
check(models == {"app-a#1": "sonnet", "app-a#11": "opus", "app-a#12": "sonnet", "app-a#15": "opus"},
      f"model comes from the kind table, defaulting to sonnet (got {models})")
check(adds[0]["title"] == "eligible second line", "a multi-line title is flattened for the plan")
check(drain.no_ship_repos({"site": {"auto_ship": False}, "x": {"auto_ship": True}, "y": {}}) == {"site"},
      "only an explicit auto_ship = false opts a repo out")
check(drain.marker_kind("  \n<!-- audit-managed: kind=stale -->\nbody") == "stale"
      and drain.marker_kind("see <!-- audit-managed: kind=stale -->") is None,
      "the marker counts only on the body's first line")


# ---- intake: a repo's red-main issue (ci-red-main label, no audit marker) ----------------

def _red(repo, number, labels=(), body="Main's nightly gate is red.\n\nLatest failing run: 123."):
    return {"number": number, "title": "main's nightly gate is red", "body": body,
            "labels": [{"name": name} for name in ("ci-red-main", *labels)], "repository": {"name": repo}}


_red_plan = chief_plan.empty_plan()
chief_plan.add_item(_red_plan, "app-a#35", "already queued")
chief_plan.set_lane(_red_plan, "app-a", "building", item="#36")
_red_issues = [
    _issue("app-a", 30),                                         # an audit row first in fetch order
    _red("app-a", 31),
    _red("app-a", 32, labels=("needs-owner",)),
    _red("app-a", 33, labels=("needs-validation",)),
    _red("app-a", 34, labels=("audit-meta",)),
    _red("app-a", 35),
    _red("app-a", 36),
    _red("app-a", 37),
    _red("site", 38),
    _red("app-a", 39, body="<!-- audit-managed: kind=stale -->\n\n- [ ] a finding"),
]
red_adds, red_skips = drain.select_intake(_red_issues, _red_plan, {"app-a#37"}, {"site"})
red_reasons = dict(red_skips)
check([a["ref"] for a in red_adds] == ["app-a#31", "app-a#39", "app-a#30"],
      f"a ci-red-main issue is queued with no findings list, red-main ahead of audit (got {[a['ref'] for a in red_adds]})")
check({a["ref"]: a["kind"] for a in red_adds}["app-a#39"] == "ci-red",
      "the ci-red-main label decides the kind even over an audit marker")
check(red_adds[0]["model"] == "sonnet", "a ci-red row runs on sonnet")
check(red_reasons.get("app-a#32") == "label-needs-owner", "a ci-red-main issue with needs-owner is excluded")
check(red_reasons.get("app-a#33") == "label-needs-validation", "a ci-red-main issue with needs-validation is excluded")
check(red_reasons.get("app-a#34") == "label-audit-meta", "a ci-red-main issue with the audit-meta label is excluded")
check(red_reasons.get("app-a#35") == "in-plan", "a ci-red-main issue already in the plan is excluded")
check(red_reasons.get("app-a#36") == "in-plan", "a ci-red-main issue a lane holds is excluded")
check(red_reasons.get("app-a#37") == "removed-from-plan", "a ci-red-main issue the chief removed is excluded")
check(red_reasons.get("site#38") == "auto-ship-off", "a ci-red-main issue in an auto_ship = false repo is excluded")

# A red-main row lands ahead of the audit rows drain queued earlier, behind a red-main row already there.
_order = chief_plan.empty_plan()
chief_plan.add_item(_order, "app-a#1", "hand row")
chief_plan.add_item(_order, "app-a#2", "audit row")
chief_plan.add_item(_order, "app-a#3", "audit row")
_ledger_rows = {"app-a#2": {"kind": "stale"}, "app-a#3": {"kind": "stale"}}
drain.apply_adds(_order, [{"ref": "app-b#4", "kind": "ci-red", "model": "sonnet", "title": "red"},
                          {"ref": "app-c#5", "kind": "ci-red", "model": "sonnet", "title": "red"},
                          {"ref": "app-d#6", "kind": "stale", "model": "sonnet", "title": "audit"}], _ledger_rows)
_queue = [f"{r['repo']}{r['ref']}" for r in _order["queue"]]
check(_queue == ["app-a#1", "app-b#4", "app-c#5", "app-a#2", "app-a#3", "app-d#6"],
      f"red-main rows go ahead of queued audit rows, in order; audit adds go last (got {_queue})")


# ---- cmd_drain end to end against a fake launcher ------------------------------------

class FakeLauncher:
    def __init__(self, settings, cards=(), start_exc=None, cap=3, lag=False, late_cards=()):
        self.settings = settings
        self.late_cards = list(late_cards)  # sessions that start after drain's own board read
        self.board_reads = 0
        self.lag = lag  # a fresh spawn is not on the board yet, as seen seconds after a real start
        self.cards = list(cards)
        self.start_exc = start_exc
        self.cap = cap
        self.posted = []
        self.unread = False

    def request(self, base_url, path, method="GET", body=None, timeout=10.0):
        if path == "/api/board/chief/settings":
            if isinstance(self.settings, Exception):
                raise self.settings
            # Scope `all`: every live card holds a slot, so the cap is decided by the fake board alone.
            return {"settings": {"worker_cap": self.cap, "worker_cap_scope": "all", **self.settings}}
        if path == "/api/board":
            self.board_reads += 1
            if self.board_reads == 2:
                self.cards.extend(self.late_cards)
            if self.unread:
                # The launcher still answers when it cannot read the session-host: empty columns.
                return {"columns": {"claude_turn": [], "your_turn": []}, "stale": False,
                        "live_sessions": {"available": False, "error": "session-host unreachable"}}
            return {"columns": {"claude_turn": list(self.cards), "your_turn": []},
                    "live_sessions": {"available": True}, "stale": False}
        if path == "/api/jobs":
            return {"jobs": []}
        if path == "/api/board/issues/start":
            self.posted.append(body)
            if self.start_exc is not None:
                raise self.start_exc
            sid = f"lane{len(self.posted)}"
            if not self.lag:
                self.cards.append(_session_card(project=body["repo"], session_id=sid))
            return {"session": {"session_id": sid}, "launched": f"/issue-start {body['number']}"}
        raise AssertionError(f"unexpected path: {path}")


def _run(fake, issues, dry_run=False, plan=None, states=None, actor=None):
    """`states` maps `(repo, number)` to the issue state `gh` would report; unlisted refs are open."""
    plan_path = _TMP / "plan.json"
    if plan is not None:
        plan_path.write_text(json.dumps({**plan, "updated_at": "2026-11-06T00:00:00Z"}), encoding="utf-8")
    fetched = []

    def _fetch():
        fetched.append(True)
        return list(issues), []

    prior = (co.launcher._request, co.launcher.fetch_issue_state, co.chief_managed.mark)
    co.launcher._request = fake.request
    co.launcher.fetch_issue_state = lambda repo, number, owner=None: (
        (states or {}).get((repo, number)) or {"state": "OPEN", "labels": [{"name": "enhancement"}]})
    co.chief_managed.mark = lambda *a, **k: {}
    try:
        args = argparse.Namespace(dry_run=dry_run, plan_file=str(plan_path), base_url=co.DEFAULT_BASE_URL)
        if actor is not None:
            args.actor = actor
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = drain.cmd_drain(args, fetch=_fetch)
    finally:
        co.launcher._request, co.launcher.fetch_issue_state, co.chief_managed.mark = prior
    return rc, out.getvalue(), plan_path, bool(fetched)


def _reset():
    shutil.rmtree(_TMP / "state", ignore_errors=True)
    (_TMP / "plan.json").unlink(missing_ok=True)
    _journal_path.unlink(missing_ok=True)


_journal_path = journal.journal_for_plan(_TMP / "plan.json")


def _dispatched():
    """`(ref, actor)` for each `dispatched` journal entry drain wrote, in order."""
    if not _journal_path.exists():
        return []
    entries = [json.loads(line) for line in _journal_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [(e["ref"], e.get("actor")) for e in entries if e["kind"] == "dispatched"]


_ledger = _TMP / "state" / drain.LEDGER_FILENAME
_briefs = _TMP / "state" / drain.BRIEF_DIRNAME
_four = [_issue("app-a", 1), _issue("busy", 2), _issue("app-b", 3, kind="perf-review"), _issue("app-c", 4)]
_busy_card = _session_card(project="busy", session_id="busy0000")

# Off and unreadable: nothing is fetched, written or dispatched.
for label, settings in (("missing", {}), ("off", {"auto_drain": False}),
                        ("unreadable", urllib.error.URLError("refused"))):
    _reset()
    fake = FakeLauncher(settings)
    rc, out, plan_path, fetched = _run(fake, _four)
    check(rc == 0 and out.startswith("DRAIN=off"), f"switch {label}: prints DRAIN=off (got {out!r})")
    check(not fetched and not plan_path.exists() and not _ledger.exists() and not fake.posted,
          f"switch {label}: fetches, writes and dispatches nothing")
check("reason=setting-missing" in _run(FakeLauncher({}), _four)[1],
      "a launcher without auto_drain yet prints reason=setting-missing")

# Dry run: lists the adds and the dispatches it would make, writes nothing.
_reset()
fake = FakeLauncher({"auto_drain": True}, cards=[_busy_card])
rc, out, plan_path, _ = _run(fake, _four, dry_run=True)
check(rc == 0 and "DRAIN_WOULD_ADD=app-a#1" in out and "DRAIN_WOULD_ADD=app-c#4" in out,
      f"dry-run lists what it would add (got {out!r})")
check("DRAIN_WOULD_DISPATCH=app-a#1" in out and "DRAIN_WOULD_DISPATCH=app-b#3" in out
      and "DRAIN_WOULD_DISPATCH=app-c#4" not in out and "DRAIN_SKIPPED=busy#2 reason=repo-busy" in out,
      "dry-run previews dispatch into the free slots only, skipping the busy repo")
check("free_slots=2" in out, "dry-run reports the free slots (cap 3, one live session)")
check(not plan_path.exists() and not _ledger.exists() and not _briefs.exists() and not fake.posted,
      "dry-run writes no plan, ledger or brief and dispatches nothing")
check(_dispatched() == [], "dry-run journals no dispatch (fleet-config#2547)")

# Live run: fills the two free slots top-down, skips the busy repo, stops on the cap refusal.
_reset()
_hand = chief_plan.empty_plan()
chief_plan.add_item(_hand, "app-z#9", "hand-queued row")
fake = FakeLauncher({"auto_drain": True}, cards=[_busy_card])
rc, out, plan_path, _ = _run(fake, _four, plan=_hand)
doc = chief_plan.load(plan_path)
posted = [(b["repo"], b["number"], b.get("model")) for b in fake.posted]
check(posted == [("app-a", 1, "sonnet"), ("app-b", 3, "opus")],
      f"dispatch fills free slots from the top of drain's rows with the kind's model (got {posted})")
check(_dispatched() == [("app-a#1", None), ("app-b#3", None)],
      f"each lane drain starts is journalled once, with no actor when the chief ran it (got {_dispatched()})")
check("DRAIN_SKIPPED=busy#2 reason=repo-busy" in out, "an occupied repo is skipped")
check("DRAIN=done added=4 dispatched=2" in out and "DRAIN_STOPPED" not in out and "app-c#4 " not in out.replace("DRAIN_ADDED=app-c#4 ", ""),
      f"the pass stops once the free slots are filled, then the summary line (got {out!r})")
check(all(b["repo"] != "app-z" for b in fake.posted), "a hand-queued row with no brief is not dispatched")
check("DRAIN_SKIPPED=app-z#9 reason=no-brief" in out, f"a hand-queued row with no brief says why (got {out!r})")
lanes = {lane["repo"]: lane for lane in doc["lanes"]}
check(lanes.get("app-a", {}).get("session") == "lane1" and lanes["app-a"].get("item") == "#1"
      and lanes.get("app-b", {}).get("model") == "opus",
      f"each dispatch records its lane as `plan lane` does (got {doc['lanes']})")
status = {f"{r['repo']}{r['ref']}": r["status"] for r in doc["queue"]}
check(status == {"app-z#9": "queued", "app-a#1": "building", "busy#2": "queued",
                 "app-b#3": "building", "app-c#4": "queued"}, f"queue statuses after the drain (got {status})")
check("app-a#1" in fake.posted[0]["brief"] and "design-drift" in fake.posted[0]["brief"]
      and "no plan gate" in fake.posted[0]["brief"], "the per-kind brief names the issue and kind")
check(set(json.loads(_ledger.read_text(encoding="utf-8"))["refs"]) == {"app-a#1", "busy#2", "app-b#3", "app-c#4"},
      "the ledger records every ref drain queued")

# A row the chief removed is never re-added on a later turn.
chief_plan.update(plan_path, lambda d: chief_plan.remove_item(d, "app-c#4"))
fake = FakeLauncher({"auto_drain": True}, cards=list(fake.cards))
rc, out, plan_path, _ = _run(fake, _four)
check("DRAIN_SKIPPED=app-c#4 reason=removed-from-plan" in out and "added=0" in out,
      f"a removed row stays removed (got {out!r})")

# An unconfirmed dispatch stops the drain with no retry.
_reset()
fake = FakeLauncher({"auto_drain": True},
                    start_exc=urllib.error.HTTPError("u", 503, "unavailable", {}, None))
rc, out, plan_path, _ = _run(fake, _four)
check(len(fake.posted) == 1 and "DRAIN_STOPPED=app-a#1 reason=unconfirmed" in out
      and "dispatched=0" in out, f"an unconfirmed dispatch stops the drain, no retry (got {out!r})")
check(all(r["status"] == "queued" for r in chief_plan.load(plan_path)["queue"]),
      "an unconfirmed dispatch records no lane")
check(_dispatched() == [], f"an unconfirmed dispatch journals nothing (got {_dispatched()})")

# Run by the autopilot, the lane drain starts is journalled as the autopilot's.
_reset()
fake = FakeLauncher({"auto_drain": True}, cards=[_busy_card])
_run(fake, _four, actor="autopilot")
check(_dispatched() == [("app-a#1", "autopilot"), ("app-b#3", "autopilot")],
      f"the autopilot's drain journals its lanes with actor autopilot (got {_dispatched()})")

# A repo another dispatch path is starting a lane in is skipped with its own reason; the rows behind it still go.
_reset()
_held = _TMP / "state" / repo_hold.HOLD_FILENAME
_held.parent.mkdir(parents=True, exist_ok=True)
_held.write_text(json.dumps({"app-a": {"at": time.time(), "ref": "app-a#1", "sid": None, "token": "other"}}),
                 encoding="utf-8")
fake = FakeLauncher({"auto_drain": True})
rc, out, plan_path, _ = _run(fake, _four)
posted = [(b["repo"], b["number"]) for b in fake.posted]
check(posted == [("busy", 2), ("app-b", 3), ("app-c", 4)] and out.count("DRAIN_SKIPPED=app-a#1 reason=repo-dispatch-in-flight") == 1
      and "DRAIN_STOPPED" not in out,
      f"a repo held by another dispatch is skipped once and the drain goes on (got {posted}, {out!r})")
_rows = json.loads(_held.read_text(encoding="utf-8"))
check(set(_rows) == {"app-a"} and _rows["app-a"]["token"] == "other",
      "drain leaves another dispatch's hold alone and drops its own once the Board lists the lane")

# A drain-owned row's issue is re-read live before dispatch: closed or unreadable is skipped, open goes out.
_reset()
fake = FakeLauncher({"auto_drain": True}, cap=5)
rc, out, plan_path, _ = _run(fake, [_issue("app-a", 1), _issue("app-b", 2), _issue("app-c", 3)],
                             states={("app-a", 1): {"state": "CLOSED", "labels": []},
                                     ("app-b", 2): {"error": "gh error"}})
check("DRAIN_SKIPPED=app-a#1 reason=issue-closed" in out,
      f"a drain-owned row whose issue closed after intake is skipped (got {out!r})")
check("DRAIN_SKIPPED=app-b#2 reason=state-unknown" in out,
      f"a drain-owned row with an unreadable issue state is skipped, never passed (got {out!r})")
check([b["number"] for b in fake.posted] == [3], f"only the open drain-owned row is dispatched (got {fake.posted})")

# A red-main issue: queued as `ci-red`, dispatched ahead of an audit row, briefed with the generic ci-red brief.
_reset()
_red_issue = _red("app-b", 2)
rc, out, plan_path, _ = _run(FakeLauncher({"auto_drain": True}, cap=1), [_issue("app-a", 1), _red_issue], dry_run=True)
check("DRAIN_WOULD_ADD=app-b#2 kind=ci-red model=sonnet" in out and "DRAIN_WOULD_DISPATCH=app-b#2" in out
      and "DRAIN_WOULD_DISPATCH=app-a#1" not in out,
      f"dry-run queues the red-main issue and dispatches it first (got {out!r})")
_reset()
fake = FakeLauncher({"auto_drain": True}, cap=1)
rc, out, plan_path, _ = _run(fake, [_issue("app-a", 1), _red_issue])
check("DRAIN_ADDED=app-b#2 kind=ci-red model=sonnet" in out and [b["number"] for b in fake.posted] == [2],
      f"a live pass adds the red-main issue and dispatches it ahead of the audit row (got {out!r})")
check("DRAIN_BRIEF=" in out and "source=generic" in out, f"the red-main lane gets the generic brief (got {out!r})")
check("app-b#2" in fake.posted[0]["brief"] and "ci-red" in fake.posted[0]["brief"]
      and "gh run view" in fake.posted[0]["brief"] and "Never re-run a workflow" in fake.posted[0]["brief"]
      and "Where further instructions come from" in fake.posted[0]["brief"],
      "the ci-red brief carries the shared preamble and the red-main instructions")
check([f"{r['repo']}{r['ref']}" for r in chief_plan.load(plan_path)["queue"]] == ["app-b#2", "app-a#1"],
      "the red-main row sits ahead of the audit row in the plan")
check(json.loads(_ledger.read_text(encoding="utf-8"))["refs"]["app-b#2"]["kind"] == "ci-red",
      "the ledger records the red-main row's kind")
# Run again with the audit row queued first on an earlier turn: the new red-main row still goes ahead of it.
_reset()
_early = chief_plan.empty_plan()
chief_plan.add_item(_early, "app-a#1", "audit row earlier")
_ledger.parent.mkdir(parents=True, exist_ok=True)
_ledger.write_text(json.dumps({"version": 1, "refs": {"app-a#1": {"kind": "design-drift"}}}), encoding="utf-8")
rc, out, plan_path, _ = _run(FakeLauncher({"auto_drain": True}, cards=[_busy_card], cap=1), [_issue("app-a", 1), _red_issue],
                             plan=_early)
check([f"{r['repo']}{r['ref']}" for r in chief_plan.load(plan_path)["queue"]] == ["app-b#2", "app-a#1"],
      "a red-main row found on a later turn is queued ahead of audit rows already waiting")

# ---- hand-queued rows (fleet-config#1925) ----------------------------------------------

_BRIEF = _TMP / "hand-brief.md"
_BRIEF.write_text("Issue: the hand-written scope for this lane.\n", encoding="utf-8")
_EMPTY_BRIEF = _TMP / "empty-brief.md"
_EMPTY_BRIEF.write_text("  \n", encoding="utf-8")


def _hand_plan(*rows, extra=None):
    """A plan of hand-queued rows: `(ref, fields)` pairs in order."""
    plan = chief_plan.empty_plan()
    for ref, fields in rows:
        chief_plan.add_item(plan, ref, f"title {ref}", **{k: v for k, v in fields.items() if k != "status"})
        if "status" in fields:
            plan["queue"][-1]["status"] = fields["status"]
    for fn in extra or []:
        fn(plan)
    return plan


def _hand(plan, states=None, cards=(), dry_run=False, settings=None, managed=None):
    _reset()
    if managed is not None:
        (_TMP / "state").mkdir(parents=True, exist_ok=True)
        (_TMP / "state" / "chief-managed.json").write_text(json.dumps(managed), encoding="utf-8")
    fake = FakeLauncher({"auto_drain": True, **(settings or {})}, cards=list(cards))
    rc, out, plan_path, _ = _run(fake, [], dry_run=dry_run, plan=plan, states=states)
    return fake, out, chief_plan.load(plan_path)


_brief = str(_BRIEF)

# Each skip reason, in one plan: every row is hand-queued and none is dispatched.
plan = _hand_plan(
    ("app-a#1", {}),                                                    # no brief
    ("app-a#2", {"brief": str(_TMP / "gone.md")}),                      # brief file missing
    ("app-a#3", {"brief": str(_EMPTY_BRIEF)}),                          # brief file empty
    ("app-a#4", {"brief": _brief, "after": "app-a#40"}),                # blocker still open
    ("app-a#5", {"brief": _brief, "after": "no-lane:busy"}),            # lane live in the named repo
    ("busy#6", {"brief": _brief}),                                      # its own repo is busy
    ("app-a#7", {"brief": _brief}),                                     # needs-owner
    ("app-a#8", {"brief": _brief}),                                     # needs-validation
    ("app-a#9", {"brief": _brief}),                                     # audit-meta
    ("app-a#10", {"brief": _brief}),                                    # closed
    ("app-a#11", {"brief": _brief}),                                    # gh could not say
    ("app-a#12", {"brief": _brief, "status": "parked"}),                # not queued: never considered
    ("app-a#13", {"brief": _brief, "status": "merged"}),
    ("app-a#14", {"brief": _brief, "status": "waiting-roberto"}),
    ("app-a#15", {"brief": _brief, "status": "building"}),
)
states = {
    ("app-a", 40): {"state": "OPEN", "labels": []},
    ("app-a", 7): {"state": "OPEN", "labels": [{"name": "needs-owner"}]},
    ("app-a", 8): {"state": "OPEN", "labels": [{"name": "needs-validation"}]},
    ("app-a", 9): {"state": "OPEN", "labels": [{"name": "audit-meta"}]},
    ("app-a", 10): {"state": "CLOSED", "labels": []},
    ("app-a", 11): {"error": "gh error"},
}
fake, out, doc = _hand(plan, states, cards=[_busy_card])
reasons = dict(line.split(" reason=", 1) for line in out.splitlines() if line.startswith("DRAIN_SKIPPED="))
reasons = {key.split("=", 1)[1]: value for key, value in reasons.items()}
check(not fake.posted and "dispatched=0" in out, f"no ineligible hand row is dispatched (got {out!r})")
check(reasons.get("app-a#1") == "no-brief", f"no brief is skipped (got {reasons.get('app-a#1')!r})")
check(reasons.get("app-a#2", "").startswith("brief-unreadable"), f"a missing brief file is skipped (got {reasons.get('app-a#2')!r})")
check(reasons.get("app-a#3", "").startswith("brief-unreadable"), f"an empty brief file is skipped (got {reasons.get('app-a#3')!r})")
check(reasons.get("app-a#4") == "after-unmet (app-a#40 (not merged))", f"an open blocker is after-unmet (got {reasons.get('app-a#4')!r})")
check(reasons.get("app-a#5") == "after-unmet (no-lane:busy (lane live))", f"no-lane with a live lane is after-unmet (got {reasons.get('app-a#5')!r})")
check(reasons.get("busy#6") == "repo-busy", f"a busy repo is skipped (got {reasons.get('busy#6')!r})")
check(reasons.get("app-a#7") == "label-needs-owner", f"needs-owner is skipped (got {reasons.get('app-a#7')!r})")
check(reasons.get("app-a#8") == "label-needs-validation", f"needs-validation is skipped (got {reasons.get('app-a#8')!r})")
check(reasons.get("app-a#9") == "label-audit-meta", f"audit-meta is skipped (got {reasons.get('app-a#9')!r})")
check(reasons.get("app-a#10") == "issue-closed", f"a closed issue is skipped (got {reasons.get('app-a#10')!r})")
check(reasons.get("app-a#11") == "state-unknown", f"an unreadable issue is its own state, never a pass (got {reasons.get('app-a#11')!r})")
check(not any(f"app-a#{n}" in reasons for n in (12, 13, 14, 15)),
      "parked, merged, waiting and in-flight rows are never considered or reported")
check(doc["lanes"] == [], "a run that dispatches nothing records no lane")

# The top eligible hand row goes out with its own brief and model, and its lane is recorded.
plan = _hand_plan(
    ("app-a#1", {}),
    ("app-a#2", {"brief": _brief, "model": "opus"}),
    ("app-a#3", {"brief": _brief}),
    ("app-b#4", {"brief": _brief, "after": "app-a#2"}),
    ("app-c#5", {"brief": _brief, "after": "no-lane:app-a no-lane:app-d"}),
)
fake, out, doc = _hand(plan, cards=[_busy_card])
posted = [(b["repo"], b["number"], b.get("model")) for b in fake.posted]
check(posted[:1] == [("app-a", 2, "opus")],
      f"plan order decides: the top eligible hand row goes first, with its model (got {posted})")
check(fake.posted[0]["brief"].startswith(_BRIEF.read_text(encoding="utf-8")) and "design-drift" not in fake.posted[0]["brief"],
      "the lane is briefed with the row's own brief file, not the generic audit brief")
check("DRAIN_SKIPPED=app-a#1 reason=no-brief" in out and "DRAIN_SKIPPED=app-a#3 reason=repo-busy" in out,
      f"a row behind the dispatched one in the same repo is repo-busy this turn (got {out!r})")
check("DRAIN_SKIPPED=app-b#4 reason=after-unmet (app-a#2 (not merged))" in out,
      f"an after ref that was only just dispatched is not merged (got {out!r})")
check("DRAIN_SKIPPED=app-c#5 reason=after-unmet (no-lane:app-a (lane live))" in out,
      f"no-lane sees the lane dispatched earlier in the same run (got {out!r})")
check(len(posted) == 1, f"nothing else dispatched (got {posted})")
lanes = {lane["repo"]: lane for lane in doc["lanes"]}
status = {f"{r['repo']}{r['ref']}": r["status"] for r in doc["queue"]}
check(lanes.get("app-a", {}).get("session") == "lane1" and lanes["app-a"].get("item") == "#2"
      and lanes["app-a"].get("model") == "opus" and status["app-a#2"] == "building",
      f"the hand lane is recorded as `plan lane` would (got {doc['lanes']}, {status})")
check(status["app-a#3"] == "queued", "a skipped hand row stays queued")

# `after` met by a merged plan row, a closed issue, or a repo with no lane; the pick still follows plan order.
plan = _hand_plan(
    ("app-b#1", {"brief": _brief, "after": "app-x#5"}),                  # x#5 closed on GitHub
    ("app-c#2", {"brief": _brief, "after": "app-y#6, no-lane:busy2"}),   # y#6 merged in the plan
    ("app-a#3", {"brief": _brief}),
    extra=[lambda d: chief_plan.add_item(d, "app-y#6", "done", status="merged")],
)
fake, out, doc = _hand(plan, {("app-x", 5): {"state": "CLOSED", "labels": []}}, settings={"worker_cap": 2})
posted = [(b["repo"], b["number"]) for b in fake.posted]
check(posted == [("app-b", 1), ("app-c", 2)],
      f"met after conditions release rows, filling the cap in plan order (got {posted})")
check(len(posted) == 2 and "app-a#3" not in out and "DRAIN=done added=0 dispatched=2" in out,
      f"the pass ends once its free slots are filled (got {out!r})")

# A dispatch refusal on a hand row stops the drain, same as for drain's own rows: here a session
# starts after drain's own board read, so dispatch's fresh count hits the cap.
plan = _hand_plan(("app-a#1", {"brief": _brief}), ("app-b#2", {"brief": _brief}))
_reset()
fake = FakeLauncher({"auto_drain": True, "worker_cap": 1}, late_cards=[_busy_card])
rc, out, plan_path, _ = _run(fake, [], plan=plan)
check(not fake.posted and "DRAIN_STOPPED=app-a#1 reason=refused" in out and "DRAIN_SKIPPED=app-b#2" not in out,
      f"a refused hand row stops the drain (got {out!r})")

# Dry run previews hand rows, honours the free slots and writes nothing.
plan = _hand_plan(
    ("app-a#1", {}),
    ("app-b#2", {"brief": _brief, "model": "sonnet"}),
    ("app-c#3", {"brief": _brief}),
)
before = json.dumps(plan, sort_keys=True)
fake, out, doc = _hand(plan, dry_run=True, settings={"worker_cap": 1})
check("DRAIN_WOULD_DISPATCH=app-b#2 model=sonnet" in out and "DRAIN_SKIPPED=app-a#1 reason=no-brief" in out
      and "app-c#3" not in out and "free_slots=1" in out,
      f"dry-run previews the top eligible hand row within the free slots (got {out!r})")
check(not fake.posted and not _ledger.exists() and not _briefs.exists()
      and json.dumps({k: v for k, v in doc.items() if k != "updated_at"}, sort_keys=True)
      == json.dumps({k: v for k, v in json.loads(before).items() if k != "updated_at"}, sort_keys=True),
      "dry-run dispatches nothing and writes no plan, ledger or brief")

# A plan file written before the new fields still loads and drains.
legacy = {"version": 1, "updated_at": "2026-11-06T00:00:00Z", "lanes": [],
          "queue": [{"repo": "app-a", "ref": "#1", "title": "old row", "status": "queued", "note": "x"}],
          "waiting_on_roberto": []}
_reset()
fake = FakeLauncher({"auto_drain": True})
rc, out, plan_path, _ = _run(fake, [], plan=legacy)
check(rc == 0 and "DRAIN_SKIPPED=app-a#1 reason=no-brief" in out, f"a row without the new fields loads (got {out!r})")

# ---- a fresh spawn that is not on the board yet (fleet-config#1962) --------------------------

# One free slot, two eligible rows in different repos, and a board that lags the first spawn:
# the second dispatch would read the same live count, so the pass must stop at its measured slots.
plan = _hand_plan(("app-a#1", {"brief": _brief}), ("app-b#2", {"brief": _brief}))
_reset()
fake = FakeLauncher({"auto_drain": True}, cards=[_busy_card], cap=2, lag=True)
rc, out, plan_path, _ = _run(fake, [], plan=plan)
check([(b["repo"], b["number"]) for b in fake.posted] == [("app-a", 1)] and "dispatched=1" in out,
      f"a lagging board does not let a pass dispatch past its free slots (got {out!r})")
check("DRAIN_DISPATCHED=app-a#1" in out and "app-b#2" not in out and "SLOTS_IDLE=" not in out,
      f"the row past the free slot is left alone and no idle slot is claimed (got {out!r})")

# ---- idle slots (fleet-config#1941) -------------------------------------------------------

_last = _TMP / "state" / drain.LAST_FILENAME


def _idle_lines(out):
    return [line for line in out.splitlines() if line.startswith("SLOTS_IDLE=")]


# Free slots and nothing eligible: the line names the count and why, and comes after the summary.
fake, out, doc = _hand(chief_plan.empty_plan(), cards=[_busy_card])
check(_idle_lines(out) == ["SLOTS_IDLE=2 reason=no-eligible-rows"] and out.splitlines()[-1] == _idle_lines(out)[0],
      f"free slots with an empty queue print SLOTS_IDLE=2 reason=no-eligible-rows, last (got {out!r})")
check(json.loads(_last.read_text(encoding="utf-8"))["line"] == "SLOTS_IDLE=2 reason=no-eligible-rows",
      "a real drain records its idle-slot line for the Stop hook")

# Rows blocked only by a live lane in another repo: all-after-unmet, with the repos listed.
plan = _hand_plan(
    ("app-a#5", {"brief": _brief, "after": "no-lane:busy"}),
    ("app-b#6", {"brief": _brief, "after": "no-lane:busy app-x#40"}),   # also waits on an open issue
    ("app-c#7", {"brief": _brief, "after": "no-lane:busy2"}),
)
fake, out, doc = _hand(plan, cards=[_busy_card, _session_card(project="busy2", session_id="busy2000")],
                       settings={"worker_cap": 5})
check(_idle_lines(out) == ["SLOTS_IDLE=3 reason=all-after-unmet no_lane_blocked=busy,busy2"],
      f"rows blocked by no-lane alone are listed; a row that also waits on an issue is not (got {_idle_lines(out)})")

# A row that is not after-unmet makes the reason the general one.
plan = _hand_plan(("app-a#5", {"brief": _brief, "after": "no-lane:busy"}), ("busy#6", {"brief": _brief}))
fake, out, doc = _hand(plan, cards=[_busy_card])
check(_idle_lines(out) == ["SLOTS_IDLE=2 reason=no-eligible-rows no_lane_blocked=busy"],
      f"a repo-busy row is not all-after-unmet (got {_idle_lines(out)})")

# Cap unreadable: its own state, never silence.
fake, out, doc = _hand(chief_plan.empty_plan(), settings={"worker_cap_scope": "bogus"})
check(_idle_lines(out) == ["SLOTS_IDLE=unknown reason=cap-unreadable"],
      f"an unreadable cap prints SLOTS_IDLE=unknown (got {_idle_lines(out)})")

# Cap full, or every slot filled by this drain: no line, and the recorded result says 0.
fake, out, doc = _hand(chief_plan.empty_plan(), cards=[_busy_card], settings={"worker_cap": 1})
check(not _idle_lines(out) and json.loads(_last.read_text(encoding="utf-8"))["line"] == "SLOTS_IDLE=0",
      f"a full cap prints no SLOTS_IDLE line (got {out!r})")
fake, out, doc = _hand(_hand_plan(("app-a#1", {"brief": _brief})), settings={"worker_cap": 1})
check(len(fake.posted) == 1 and not _idle_lines(out), f"a drain that fills the last slot prints none (got {out!r})")

# A stopped dispatch leaves the slots idle and says so.
_reset()
fake = FakeLauncher({"auto_drain": True}, start_exc=urllib.error.HTTPError("u", 503, "unavailable", {}, None))
rc, out, plan_path, _ = _run(fake, [], plan=_hand_plan(("app-a#1", {"brief": _brief})))
check(_idle_lines(out) == ["SLOTS_IDLE=3 reason=dispatch-stopped"], f"a stopped dispatch is its own reason (got {out!r})")

# Dry run prints the line too, but records nothing.
_reset()
fake = FakeLauncher({"auto_drain": True}, cards=[_busy_card])
rc, out, plan_path, _ = _run(fake, [], dry_run=True)
check(_idle_lines(out) == ["SLOTS_IDLE=2 reason=no-eligible-rows"] and not _last.exists(),
      f"dry-run reports idle slots and writes no result (got {out!r})")

# Switch off: drain does nothing, so there is nothing to report.
fake, out, doc = _hand(chief_plan.empty_plan(), settings={"auto_drain": False})
check(not _idle_lines(out), "a drain that is switched off reports no idle slots")


# ---- the admission queue (fleet-config#2587) --------------------------------------------
# With the heavy slots full a heavy row waits and drain goes on to the light row behind it; held slots
# are not idle. `_run` stubs the lane mark, so the lane just started counts as heavy by its unknown repo.

_live3 = [_session_card(project=f"live-{i}", session_id=f"live-{i}") for i in range(3)]
_prior_load = admission.read_load
admission.read_load = lambda: admission.Load(cpu_pct=20.0, free_gb=16.0)
try:
    plan = _hand_plan(("app-a#1", {"brief": _brief, "weight": "heavy"}),
                      ("app-b#2", {"brief": _brief, "weight": "light"}),
                      ("app-c#3", {"brief": _brief, "weight": "heavy"}))
    fake, out, doc = _hand(plan, cards=_live3, settings={"worker_cap": 6})
finally:
    admission.read_load = _prior_load
check([body["repo"] for body in fake.posted] == ["app-b"],
      f"admission: only the light row starts beside three heavy lanes (got {fake.posted})")
check("DRAIN_SKIPPED=app-a#1 reason=admission (heavy slots full (3 heavy lanes live" in out
      and "DRAIN_SKIPPED=app-c#3 reason=admission (heavy slots full (4 heavy lanes live" in out,
      f"admission: each held heavy row prints why it waits (got {out!r})")
check(_idle_lines(out) == ["SLOTS_IDLE=0 reason=admission-wait held=2"],
      f"admission: held slots are not reported idle (got {_idle_lines(out)})")
check([row.get("weight") for row in doc["queue"]] == ["heavy", "light", "heavy"],
      "admission: the plan shows each row's weight")


# ---- slots-idle: the Stop hook's read ------------------------------------------------

class _BoardDown(FakeLauncher):
    def request(self, base_url, path, method="GET", body=None, timeout=10.0):
        if path == "/api/board":
            raise urllib.error.URLError("refused")
        return super().request(base_url, path, method, body, timeout)


class _NoLauncher(FakeLauncher):
    def request(self, base_url, path, method="GET", body=None, timeout=10.0):
        if path == "/api/board/chief/settings":
            return super().request(base_url, path, method, body, timeout)
        raise AssertionError(f"slots-idle read the launcher ({path}) although a fresh result exists")


def _slots(fake, plan=None, last=None, states=None):
    """Run `slots-idle` against `fake`; `last` is a recorded drain result as `(age_seconds, line)`."""
    _reset()
    plan_path = _TMP / "plan.json"
    if plan is not None:
        plan_path.write_text(json.dumps({**plan, "updated_at": "2026-11-06T00:00:00Z"}), encoding="utf-8")
    if last is not None:
        _last.parent.mkdir(parents=True, exist_ok=True)
        _last.write_text(json.dumps({"at": time.time() - last[0], "line": last[1]}), encoding="utf-8")
    prior = (co.launcher._request, co.launcher.fetch_issue_state, co.chief_managed.mark)
    co.launcher._request = fake.request
    co.launcher.fetch_issue_state = lambda repo, number, owner=None: (
        (states or {}).get((repo, number)) or {"state": "OPEN", "labels": [{"name": "enhancement"}]})
    co.chief_managed.mark = lambda *a, **k: {}
    try:
        args = argparse.Namespace(plan_file=str(plan_path), base_url=co.DEFAULT_BASE_URL)
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            rc = drain.cmd_slots_idle(args)
    finally:
        co.launcher._request, co.launcher.fetch_issue_state, co.chief_managed.mark = prior
    return rc, buf.getvalue().splitlines(), plan_path


def _ask_plan(ask_id):
    plan = chief_plan.empty_plan()
    chief_plan.add_question(plan, "Which items fill the slots?", item_id=ask_id)
    return plan


rc, lines, _ = _slots(_NoLauncher({}), last=(30, "SLOTS_IDLE=2 reason=no-eligible-rows"))
check(rc == 0 and lines == ["SLOTS_IDLE=2 reason=no-eligible-rows"],
      f"a drain result under two minutes old is read back without reading the board (got {lines})")
rc, lines, _ = _slots(FakeLauncher({"auto_drain": True}, cards=[_busy_card]), last=(300, "SLOTS_IDLE=0"))
check(lines == ["SLOTS_IDLE=2 reason=no-eligible-rows"], f"a stale result is re-checked live (got {lines})")
rc, lines, _ = _slots(FakeLauncher({"auto_drain": True}, cards=[_busy_card]))
check(lines == ["SLOTS_IDLE=2 reason=no-eligible-rows"], f"no recorded result is checked live (got {lines})")

fake = FakeLauncher({"auto_drain": True})
rc, lines, plan_path = _slots(fake, plan=_hand_plan(("app-a#1", {"brief": _brief})))
check(lines == ["SLOTS_IDLE=3 reason=dispatchable-rows"] and not fake.posted
      and not _ledger.exists() and chief_plan.load(plan_path)["lanes"] == [],
      f"a row drain has not started counts as idle, and the check dispatches nothing (got {lines})")

rc, lines, _ = _slots(FakeLauncher({"auto_drain": True}, cards=[_busy_card], cap=1))
check(lines == ["SLOTS_IDLE=0"], f"a full cap is SLOTS_IDLE=0 (got {lines})")
rc, lines, _ = _slots(FakeLauncher({"auto_drain": True, "worker_cap_scope": "bogus"}))
check(lines == ["SLOTS_IDLE=unknown reason=cap-unreadable"], f"an unreadable cap is unknown (got {lines})")
rc, lines, _ = _slots(FakeLauncher(urllib.error.URLError("refused")))
check(lines == ["SLOTS_IDLE=unknown reason=settings-unreadable"], f"an unreachable launcher is unknown (got {lines})")
rc, lines, _ = _slots(FakeLauncher({"auto_drain": False}))
check(lines == ["SLOTS_IDLE=off reason=switch-off"], f"auto_drain off is not a hold (got {lines})")

# An open ask named slots-idle covers the idle slots; any other ask does not.
rc, lines, _ = _slots(FakeLauncher({"auto_drain": True}, cards=[_busy_card]), plan=_ask_plan("slots-idle"))
check(lines == ["SLOTS_IDLE=2 reason=no-eligible-rows", "SLOTS_COVERED=slots-idle"],
      f"an open slots-idle ask covers the idle slots (got {lines})")
rc, lines, _ = _slots(FakeLauncher({"auto_drain": True}, cards=[_busy_card]), plan=_ask_plan("q1"))
check(lines == ["SLOTS_IDLE=2 reason=no-eligible-rows"], f"another open ask does not cover them (got {lines})")
rc, lines, _ = _slots(FakeLauncher({"auto_drain": True}, cards=[_busy_card], cap=1), plan=_ask_plan("slots-idle"))
check(lines == ["SLOTS_IDLE=0"], "a full cap prints no cover line")

# A row the admission queue would hold back is not idle work: the live count asks what dispatch asks
# (fleet-config#2609). Three heavy lanes live under a cap of 4 leave one slot no heavy row can take.
_heavy_row = ("app-a#1", {"brief": _brief, "weight": "heavy"})
_light_row = ("app-b#2", {"brief": _brief, "weight": "light"})


def _admission_slots(*rows, load=None, **settings):
    """`slots-idle`, counted live, beside three heavy lanes."""
    admission.read_load = lambda: load or admission.Load(cpu_pct=20.0, free_gb=16.0)
    fake = FakeLauncher({"auto_drain": True, **settings}, cards=_live3, cap=4)
    try:
        _, lines, _ = _slots(fake, plan=_hand_plan(*rows))
    finally:
        admission.read_load = _prior_load
    return fake, lines


fake, lines = _admission_slots(_heavy_row, ("app-c#3", {"brief": _brief, "weight": "heavy"}))
check(lines == ["SLOTS_IDLE=0 reason=admission-wait held=1"] and not fake.posted and not _ledger.exists(),
      f"slots-idle: heavy rows behind full heavy slots read as waiting (got {lines})")
fake, lines = _admission_slots(_heavy_row, _light_row)
check(lines == ["SLOTS_IDLE=1 reason=dispatchable-rows"] and not fake.posted,
      f"slots-idle: a light row beside full heavy slots is still dispatchable (got {lines})")
fake, lines = _admission_slots(_light_row, load=admission.Load(cpu_pct=99.0, free_gb=16.0))
check(lines == ["SLOTS_IDLE=0 reason=admission-wait held=1"],
      f"slots-idle: a busy machine holds a fourth lane of either weight (got {lines})")

_UNREADABLE = "SLOTS_IDLE=unknown reason=admission-unreadable"
for _what, _rows, _kwargs in (
        ("heavy limit", (_heavy_row,), {"admission_heavy_max": "3"}),
        ("threshold", (_light_row,), {"admission_cpu_max_pct": "high"}),
        ("load reading", (_light_row,), {"load": admission.Load(error="cpu unreadable (x)")})):
    fake, lines = _admission_slots(*_rows, **_kwargs)
    check(lines == [_UNREADABLE], f"slots-idle: an unreadable {_what} is unknown, never 0 (got {lines})")

# The line drain records says the same, so the two-minute cache cannot turn unknown into 0.
_reset()
fake = FakeLauncher({"auto_drain": True, "admission_heavy_max": "3"}, cards=_live3, cap=4)
rc, out, _plan_path, _ = _run(fake, [], plan=_hand_plan(_heavy_row))
check(not fake.posted and _idle_lines(out) == [_UNREADABLE]
      and json.loads(_last.read_text(encoding="utf-8"))["line"] == _UNREADABLE,
      f"drain: an unreadable admission limit is recorded as unknown (got {_idle_lines(out)})")

# ---- worker cap 0: ad-hoc mode -------------------------------------------------------

# Drain neither queues nor dispatches, and says so with its own line instead of a SLOTS_IDLE one.
_reset()
fake = FakeLauncher({"auto_drain": True}, cap=0)
rc, out, plan_path, fetched = _run(fake, _four, plan=_hand_plan(("app-a#9", {"brief": _brief})))
check(rc == 0 and out.splitlines()[-1] == "DRAIN=cap-zero" and "SLOTS_IDLE" not in out,
      f"cap 0 prints DRAIN=cap-zero and never SLOTS_IDLE (got {out!r})")
check(not fetched and not fake.posted and not _ledger.exists() and not _last.exists()
      and [r["ref"] for r in chief_plan.load(plan_path)["queue"]] == ["#9"],
      "cap 0 fetches, queues, records and dispatches nothing")
fake, out, doc = _hand(_hand_plan(extra=[lambda d: chief_plan.set_lane(d, "app-b", "building", item="#2",
                                                                       session="gone0000")]),
                       settings={"worker_cap": 0})
check("PLAN_LANE_STALE=app-b session=gone0000" in out and "DRAIN=cap-zero" in out,
      f"cap 0 still reports a stale lane (got {out!r})")
for _bad_cap in ("many", False):
    fake, out, doc = _hand(chief_plan.empty_plan(), settings={"worker_cap": _bad_cap})
    check("cap-zero" not in out and _idle_lines(out) == ["SLOTS_IDLE=unknown reason=cap-unreadable"],
          f"worker_cap {_bad_cap!r} is unknown, never read as 0 (got {out!r})")

# The Stop hook's read: no idle slots at cap 0, whatever else cannot be read, and a line recorded
# before the cap was saved as 0 is not replayed.
rc, lines, _ = _slots(FakeLauncher({"auto_drain": True, "worker_cap_scope": "bogus"}, cap=0))
check(lines == ["SLOTS_IDLE=0"], f"cap 0 with an unreadable scope holds nothing (got {lines})")
rc, lines, _ = _slots(_BoardDown({"auto_drain": True}, cap=0))
check(lines == ["SLOTS_IDLE=0"], f"cap 0 with an unreadable board holds nothing (got {lines})")
rc, lines, _ = _slots(FakeLauncher({"auto_drain": True}, cap=0), last=(30, "SLOTS_IDLE=2 reason=no-eligible-rows"))
check(lines == ["SLOTS_IDLE=0"], f"a fresh pre-cap-0 result does not hold the turn (got {lines})")

# ---- an owned (auto-drained) row's own brief --------------------------------------------


def _owned(fields):
    """One plan row drain owns (its ref is in the ledger), with `fields` set on the row."""
    _reset()
    plan = _hand_plan(("app-a#1", fields))
    _ledger.parent.mkdir(parents=True, exist_ok=True)
    _ledger.write_text(json.dumps({"version": 1, "refs": {"app-a#1": {"kind": "design-drift", "added_at": "x"}}}),
                       encoding="utf-8")
    fake = FakeLauncher({"auto_drain": True})
    rc, out, plan_path, _ = _run(fake, [], plan=plan)
    return fake, out


fake, out = _owned({"brief": _brief})
check(len(fake.posted) == 1 and fake.posted[0]["brief"].startswith(_BRIEF.read_text(encoding="utf-8")),
      f"an owned row with its own brief is dispatched with it, not the generic one (got {fake.posted})")
check(f"DRAIN_BRIEF={_brief} source=row" in out, f"the dispatch line names the row brief (got {out!r})")

fake, out = _owned({})
check(len(fake.posted) == 1 and "design-drift" in fake.posted[0]["brief"],
      "an owned row without a brief still gets the generic per-kind brief")
check(f"DRAIN_BRIEF={_briefs / 'app-a-1.md'} source=generic" in out,
      f"the dispatch line names the generic brief (got {out!r})")

fake, out = _owned({"brief": str(_TMP / "gone.md")})
check(not fake.posted and "DRAIN_SKIPPED=app-a#1 reason=brief-unreadable" in out,
      f"an owned row whose own brief cannot be read is skipped, never briefed generically (got {out!r})")

# A managed lane whose folder has moved off its repo still holds the repo it was dispatched for: the
# card's `project` is the new folder, the managed row names the dispatched repo.
_moved = _session_card(project="out", session_id="moved000")
_moved_row = {"moved000": {"repo": "busy", "number": 1, "dispatched_at": "2026-11-20T00:00:00Z"}}
plan = _hand_plan(("busy#6", {"brief": _brief}), ("app-a#5", {"brief": _brief, "after": "no-lane:busy"}))
fake, out, doc = _hand(plan, cards=[_moved], managed=_moved_row)
check(not fake.posted and "DRAIN_SKIPPED=busy#6 reason=repo-busy" in out
      and "DRAIN_SKIPPED=app-a#5 reason=after-unmet (no-lane:busy (lane live))" in out,
      f"drain: a managed lane that left its repo's folder still holds the repo (got {out!r})")
fake, out, doc = _hand(plan, cards=[_moved])
check([p["repo"] for p in fake.posted] == ["busy"] and "reason=repo-busy" not in out,
      f"drain: an unmanaged session in another folder holds only that folder (got {out!r})")

# Stale plan lanes: a lane no live session backs is named, a live one is not.
_live_lane = _session_card(project="app-a", session_id="live0000")
plan = _hand_plan(extra=[
    lambda d: chief_plan.set_lane(d, "app-a", "building", item="#1", session="live0000"),
    lambda d: chief_plan.set_lane(d, "app-b", "building", item="#2", session="gone0000"),
])
fake, out, doc = _hand(plan, cards=[_live_lane])
check("PLAN_LANE_STALE=app-b session=gone0000" in out and "PLAN_LANE_STALE=app-a" not in out
      and [lane["repo"] for lane in doc["lanes"]] == ["app-a", "app-b"],
      f"drain: reports the stale lane, leaves the live one, and does not edit the plan (got {out!r})")


_reset()
rc, out, _plan_path, _ = _run(_BoardDown({"auto_drain": True}), [], plan=plan)
check(rc == 1 and "PLAN_LANE_STALE=unknown reason=board-unreadable" in out and "DRAIN=unknown" in out
      and "PLAN_LANE_STALE=app" not in out,
      f"drain: an unreadable board is unknown, never a clean lane list (got {out!r})")

# An unread session list is not an empty fleet: no view prints a slot count or calls a lane stale.
_UNREAD = "unknown reason=sessions-unread (session-host unreachable)"


def _unread_fake(**kwargs):
    fake = FakeLauncher({"auto_drain": True}, **kwargs)
    fake.unread = True
    return fake


rc, lines, _ = _slots(_unread_fake())
check(lines == [f"SLOTS_IDLE={_UNREAD}"], f"slots-idle: an unread session list is unknown (got {lines})")
rc, lines, _ = _slots(_unread_fake(), plan=_ask_plan("slots-idle"))
check(lines == [f"SLOTS_IDLE={_UNREAD}", "SLOTS_COVERED=slots-idle"],
      f"slots-idle: an open ask covers an unknown count too (got {lines})")

_reset()
fake = _unread_fake()
rc, out, plan_path, _ = _run(fake, _four, plan=plan)
check(rc == 1 and not fake.posted and "DRAIN=unknown reason=sessions-unread" in out
      and _idle_lines(out) == [f"SLOTS_IDLE={_UNREAD}"],
      f"drain: an unread session list starts nothing and counts no slot (got {out!r})")
check("PLAN_LANE_STALE=unknown reason=sessions-unread" in out and "PLAN_LANE_STALE=app" not in out,
      f"drain: an unread session list never calls a lane stale (got {out!r})")
check(_last.exists() and json.loads(_last.read_text(encoding="utf-8"))["line"] == f"SLOTS_IDLE={_UNREAD}",
      "drain: the Stop hook's recorded line is the unknown one")

_reset()
rc, out, _plan_path, _ = _run(_unread_fake(), _four, dry_run=True)
check("dispatched=unknown free_slots=unknown" in out and "DRAIN_WOULD_DISPATCH" not in out and not _last.exists(),
      f"drain --dry-run: an unread session list previews nothing and records nothing (got {out!r})")

_reset()
rc, out, _plan_path, _ = _run(_unread_fake(cap=0), [], plan=plan)
check("PLAN_LANE_STALE=unknown reason=sessions-unread" in out and "PLAN_LANE_STALE=app" not in out
      and "DRAIN=cap-zero" in out, f"drain at cap 0: an unread list never calls a lane stale (got {out!r})")

# A drained lane's brief is built from the standard dispatch brief, never a second copy (fleet-config#2266).
_standard = brief_rules.DISPATCH_BRIEF.read_text(encoding="utf-8")
_rules = brief_rules.worker_rules(_standard)
_built = drain.write_brief("app-a#1", "design-drift").read_text(encoding="utf-8")
check(len(_rules) == 7 and not any("occupancy" in r or "For the chief" in r for r in _rules),
      f"the standard brief yields its seven worker rules, the chief-only ones left out (got {_rules!r})")
check(all(f"\n{n}. {rule}\n" in _built for n, rule in enumerate(_rules, start=1))
      and brief_rules.channel_declaration(_standard) in _built and "__" not in _built.split("## This run")[0],
      "the drain brief carries every standard rule and the channel declaration verbatim")


def _copied(template, standard):
    """Standard-rule openings a template holds as its own text."""
    flat = " ".join(template.split())
    return [r[:40] for r in brief_rules.worker_rules(standard) if r.strip("*")[:30] in flat]


check(_copied(drain.BRIEF_TEMPLATE.read_text(encoding="utf-8"), _standard) == [],
      "drain_brief.md holds no copy of its own of any standard rule")

# Every audit bucket's lane works its one issue, with no plan gate and one stop (fleet-config#2436).
_ONE_ISSUE = ("Work only this one issue: do not continue to the repo's other open audit issues, "
              "drain dispatches each with its own brief.")
_NO_GATE = ("There is no plan gate for any audit bucket: build straight away, and stop and report only before "
            "deleting a feature, a dataset or user data; list every other judgment call in the PR body instead.")
_missing = [kind for kind in [*drain.KIND_MODELS, "bug"]
            if not all(s in drain.write_brief("app-a#1", kind).read_text(encoding="utf-8")
                       for s in (_ONE_ISSUE, _NO_GATE))]
check(_missing == [], f"the audit brief scopes one issue and waives the plan gate for every bucket (missing: {_missing})")

# The subcommands are wired into chief_ops.
check(co.cli.build_parser("x").parse_args(["drain", "--dry-run"]).func is drain.cmd_drain,
      "`chief_ops.py drain` reaches cmd_drain")
check(co.cli.build_parser("x").parse_args(["slots-idle"]).func is drain.cmd_slots_idle,
      "`chief_ops.py slots-idle` reaches cmd_slots_idle")

shutil.rmtree(_TMP, ignore_errors=True)
_h.report_and_exit("test_drain")
