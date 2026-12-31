"""chief_ops autopilot: a finished lane closed out in order, every other event left for the chief.

A synthetic mailbox, chief-managed registry, plan and journal in a throwaway state dir; GitHub,
the checkout, the Board, `stop`, `sweep` and `drain` are all replaced, so nothing reaches a live
launcher or `gh`.

Run: `.venv/Scripts/python.exe tests/unit/chief_ops/test_chief_autopilot.py` from the repo root  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import tempfile
from datetime import timedelta
from pathlib import Path

from _suite import _h, _session_card, check, co  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

# isort: split
import chief_managed  # noqa: E402
import chief_plan  # noqa: E402
from chief import autopilot, commands, journal, launcher, mailbox  # noqa: E402
from chief.drain import drain  # noqa: E402
from chief.plan_groups import history  # noqa: E402

_TMP = Path(tempfile.mkdtemp(prefix="chief_autopilot_"))
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(_TMP / "state")
os.environ.pop(co.LAUNCHER_SESSION_ID_ENV_VAR, None)

_SID = "aaaaaaaa11112222333344445555666f"
_DONE = "Merged PR #12, gate PASS. VISUAL_PROOF=fresh\nOWNER_CHECK=none\nMAC_PREMERGE=pass\nBranch deleted."


class World:
    """One scenario: a fresh state dir, mailbox, plan, registry and fakes that log every call."""

    def __init__(self, *, issue=None, prs_merged=True, verify=("CLEAN", ""), live=True,
                 stop_rc=0, sweep_rc=0, sweep_out="", own_worktree=False,
                 drain_out="DRAIN=done added=0 dispatched=0\n", boards=None,
                 mode="on", branch_prs=()):
        self.root = Path(tempfile.mkdtemp(dir=_TMP))
        os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(self.root / "state")
        self.inbox = self.root / "inbox"
        self.plan = self.root / "state" / "chief-plan.json"
        self.calls = []
        self.issue = issue or {"state": "CLOSED", "stateReason": "COMPLETED", "labels": [], "prs": [("app-a", 12)]}
        self.prs_merged, self.verify_result = prs_merged, verify
        self.live, self.stop_rc, self.sweep_rc, self.drain_out = live, stop_rc, sweep_rc, drain_out
        self.boards = list(boards or [])
        self.mode, self.branch_prs = mode, branch_prs
        self.sweep_out, self.fleet = sweep_out, self.root / "fleet"
        self.fleet.mkdir()
        if own_worktree:
            (self.fleet / "app-a-wt-7").mkdir()
        self.now = 0.0
        chief_managed.mark(_SID, "app-a", 7, dispatch_id="d1")

        def seed(doc):
            chief_plan.add_item(doc, "app-a#7", "the lane's issue", status="building")
            chief_plan.add_item(doc, "app-a#9", "the next queued issue")
        chief_plan.update(self.plan, seed, reset=True)

    def event(self, eid="e1", kind="turn-end", excerpt=_DONE, sid=_SID, number=7, ms=1000, **extra):
        body = {"v": 2, "id": eid, "kind": kind, "launcher_sid": sid, "repo": "app-a", "number": number,
                "dispatch_id": "d1", "excerpt": excerpt, **extra}
        self.inbox.mkdir(parents=True, exist_ok=True)
        path = self.inbox / f"{ms}-{eid}.json"
        path.write_text(json.dumps(body), encoding="utf-8")
        return path

    def facts(self):
        def issue(repo, number):
            self.calls.append(("issue", f"{repo}#{number}"))
            return self.issue

        def pr_merged(repo, number):
            self.calls.append(("pr", f"{repo}#{number}"))
            return self.prs_merged

        def branch_prs(repo, number):
            self.calls.append(("branch-prs", f"{repo}#{number}"))
            return self.branch_prs

        def verify(repo):
            self.calls.append(("verify", repo))
            return self.verify_result

        def sleep(seconds):
            self.now += seconds
        return autopilot.Facts(issue=issue, pr_merged=pr_merged, branch_prs=branch_prs, verify=verify,
                                sleep=sleep, clock=lambda: self.now)

    def board(self):
        if self.boards:
            return self.boards.pop(0) if len(self.boards) > 1 else self.boards[0]
        cards = [_session_card(session_id=_SID, project="app-a")] if self.live else []
        return {"live_sessions": {"available": True}, "columns": {"claude_turn": cards}}

    def run(self, dry_run=False):
        return self._patched(lambda: autopilot.cmd_autopilot(argparse.Namespace(
            dry_run=dry_run, plan_file=str(self.plan), inbox=str(self.inbox), base_url="http://x"),
            facts=self.facts()))

    def inbox_run(self):
        """The chief's `chief_ops.py inbox`, with the launcher's switch at `self.mode`."""
        prior_dir = mailbox.chief_inbox_dir
        mailbox.chief_inbox_dir = lambda: self.inbox
        try:
            return self._patched(lambda: autopilot.cmd_judged_inbox(argparse.Namespace(
                count=False, stale_after=900.0, older_than=0.0, base_url="http://x"), facts=self.facts()))
        finally:
            mailbox.chief_inbox_dir = prior_dir

    def _patched(self, call):
        prior = (launcher._request, commands.cmd_stop, commands.cmd_sweep, drain.cmd_drain)

        def request(base_url, path, **_kw):
            self.calls.append(("board", path))
            if path == "/api/config":
                if isinstance(self.mode, Exception):
                    raise self.mode
                return {"chief_autopilot": self.mode}
            return self.board()

        def stop(ns):
            self.calls.append(("stop", ns.sid))
            print("STOPPED" if self.stop_rc == 0 else "UNCONFIRMED=timeout")
            return self.stop_rc

        def sweep(ns):
            self.calls.append(("sweep", ns.apply))
            print(self.sweep_out, end="")
            return self.sweep_rc

        def fake_drain(ns):
            self.calls.append(("drain", ns.dry_run))
            print(self.drain_out, end="")
            return 0
        launcher._request, commands.cmd_stop, commands.cmd_sweep, drain.cmd_drain = request, stop, sweep, fake_drain
        out = io.StringIO()
        prior_root = commands.chief_sweep.default_root
        commands.chief_sweep.default_root = lambda: self.fleet
        try:
            with contextlib.redirect_stdout(out):
                rc = call()
        finally:
            launcher._request, commands.cmd_stop, commands.cmd_sweep, drain.cmd_drain = prior
            commands.chief_sweep.default_root = prior_root
        return rc, out.getvalue()

    def journal(self):
        return journal.read_entries(journal.journal_for_plan(self.plan))

    def files(self):
        root = sorted(p.name for p in self.inbox.glob("*.json"))
        claimed = sorted(p.name for p in (self.inbox / ".claimed").glob("*.json"))
        return root, claimed

    def status(self, ref="app-a#7"):
        doc = chief_plan.load(self.plan)
        return next(r["status"] for r in history.all_rows(doc) if f"{r['repo']}{r['ref']}" == ref)

    def kinds(self):
        return [c[0] for c in self.calls if c[0] in ("stop", "sweep", "drain")]


# ---- dry run: nothing claimed, nothing changed ---------------------------------------

w = World()
w.event("e1")
w.event("e2", sid="bbbbbbbb", number=8, ms=1001)  # not chief-managed
w.event("e3", kind="needs-input", ms=1002)
w.event("e4", kind="job-failed", ms=1003)
before = w.files()
rc, out = w.run(dry_run=True)
check(w.files() == before, f"dry-run claims and removes no file (got {w.files()})")
check(w.status() == "building", "dry-run leaves the plan row untouched")
check(out.count("AUTOPILOT_EVENT") == 2, f"one AUTOPILOT_EVENT line per worker event only (got {out!r})")
check("id=e1 ref=app-a#7 action=would-close" in out, "the finished lane reads would-close")
check("id=e2 ref=app-a#8 action=left reason=not chief-managed" in out, "a human-started session is left")
check(w.kinds() == ["drain"] and ("drain", True) in w.calls, "dry-run never stops or sweeps, and drains as a dry run")
check(any(e["text"].startswith("would: close out app-a#7") and e.get("actor") == "autopilot" for e in w.journal()),
      "dry-run journals a would: note with actor autopilot")
check(out.rstrip().endswith("AUTOPILOT=dry-run closed=1 left=1 unknown=0") and rc == 0, f"the dry-run summary (got {out!r})")

# ---- a finished lane: stop, plan merged, sweep, ack, in that order -----------------------

w = World()
w.event("e1")
w.event("e9", kind="needs-input", ms=1005)
rc, out = w.run()
check(w.kinds() == ["stop", "sweep", "drain"], f"stop, then sweep, then one drain (got {w.kinds()})")
check(w.status() == "merged", "the plan row is merged")
check(w.files() == (["1005-e9.json"], []), f"only that event's file is gone; the needs-input stays (got {w.files()})")
entries = w.journal()
check(any(e["kind"] == "merged" and e.get("actor") == "autopilot" for e in entries),
      "the plan's merged entry is journalled as the autopilot's")
check(any(e["kind"] == "note" and e["text"].startswith("closed out app-a#7") and e.get("actor") == "autopilot"
          for e in entries), "a closed-out note is journalled with actor autopilot")
check("action=closed" in out and rc == 0, f"the event reads closed (got {out!r})")

# A session already gone is not stopped; the rest still runs.
w = World(live=False)
w.event("e1")
w.run()
check(w.kinds() == ["sweep", "drain"] and w.status() == "merged", f"a gone session is not stopped (got {w.kinds()})")

# ---- a step that fails puts the event back, unclaimed -------------------------------------

for label, kwargs in (("stop", {"stop_rc": 1}), ("sweep", {"sweep_rc": 1, "own_worktree": True})):
    w = World(**kwargs)
    w.event("e1")
    rc, out = w.run()
    check(w.files() == (["1000-e1.json"], []), f"a failed {label} returns the event under its own name (got {w.files()})")
    check(any(e["kind"] == "failed" and e.get("actor") == "autopilot" and label in e["text"] for e in w.journal()),
          f"a failed {label} journals failed with its reason")
    check("action=unknown" in out and rc == 1, f"a failed {label} reads unknown and exits 1")

# ---- the sweep is judged by the finished lane's own worktree only ------------------------

_OTHERS = ("in-use       app-b-wt-3  live active-issue marker app-b#3\n"
           "orphan-empty app-c-wt-4  empty folder, not a git worktree  -> STAYS (busy: locked)\n")
w = World(sweep_rc=1, sweep_out=_OTHERS)
w.event("e1")
rc, out = w.run()
check("action=closed" in out and rc == 0 and w.files() == ([], []),
      f"another lane's in-use worktree and a busy empty folder do not fail this close-out (got {out!r})")
check(out.count("AUTOPILOT_SWEEP=info") == 2, f"each is reported as information (got {out!r})")

w = World(sweep_rc=1, own_worktree=True,
          sweep_out=_OTHERS + "finished     app-a-wt-7  branch=x  -> STAYS (remove-worktree exit 1)\n")
w.event("e1")
rc, out = w.run()
check("action=unknown" in out and rc == 1 and w.files() == (["1000-e1.json"], []),
      f"this lane's own worktree that cannot be removed is unknown (got {out!r})")

# Kept without a removal attempt (exit 0) is still not gone.
w = World(own_worktree=True, sweep_out="has-work     app-a-wt-7  branch=x dirty=1\n")
w.event("e1")
rc, out = w.run()
check("action=unknown" in out and "has-work app-a-wt-7" in out and w.files()[0] == ["1000-e1.json"],
      f"this lane's own worktree the sweep keeps is unknown, with its row as the reason (got {out!r})")

# ---- the owner's condition: a report that shows something missing ---------------------------

_GAPS = {
    "VISUAL_PROOF=stale": "Merged. VISUAL_PROOF=stale",
    "VISUAL_PROOF=missing": "Merged. VISUAL_PROOF=missing",
    "OWNER_CHECK=refused": "Merged. OWNER_CHECK=refused APPLIED=no reason=x",
    "OWNER_CHECK=unknown": "Merged. OWNER_CHECK=unknown reason=x",
    "OWNER_CHECK=required": "Merged. OWNER_CHECK=required APPLIED=yes label=needs-validation",
    "MAC_PREMERGE=unknown": "Merged. MAC_PREMERGE=unknown reason=host down",
    "MAC_PREMERGE=fail": "Merged. MAC_PREMERGE=fail",
    # term-name-exempt: the owner named in a lane's report is the hand-off under test
    "hands a step to the owner (roberto)": "Merged. Roberto can check the new card.",
    "hands a step to the owner (on the iphone)": "Merged; the swipe needs a look on the iPhone.",
    "asks a question": "Merged. Should the old row go too?",
    "no report excerpt": None,
}
for reason, excerpt in _GAPS.items():
    w = World()
    w.event("e1", excerpt=excerpt)
    rc, out = w.run()
    check(w.files() == (["1000-e1.json"], []) and "stop" not in w.kinds(),
          f"{reason}: the event stays unclaimed and nothing is stopped")
    check(f"action=left reason={reason}" in out, f"{reason}: printed as left (got {out!r})")
    check(any(e["kind"] == "failed" and reason in e["text"] and e.get("actor") == "autopilot" for e in w.journal()),
          f"{reason}: journalled with its reason")

# ---- busy is not a gap: every lane turn-end carries it --------------------------------------

w = World()
w.event("e1", busy=True)
check("action=closed" in w.run()[1], "a finished report from a turn that ended busy is closed out")
w = World()
w.event("e1", busy=True, excerpt="The gate is running; I'm waiting on the monitor for its exit= line.")
rc, out = w.run()
check("action=left reason=report names no finish line" in out and "stop" not in w.kinds(),
      f"a mid-run note is left, busy or not (got {out!r})")

# A replay of real lane reports from 2026-12-07/08, cut to their tails, with local paths removed.
# Every one carried busy: true, and GitHub and the checkout read finished for each.
_REPLAY = {
    "close": [
        # A Lite dictation fix: its finish lines and nothing for the owner.
        "- **Gate:** `GATE-RESULT: PASS`, re-run through the evidence helper and `FRESH` at merge time.\n"
        "- **Checks that did not run:** `LOAD_RUN=skipped` because another lane was gating, and "
        "`MAC_PREMERGE=not-applicable` because e2e routed skip. `MAC_NIGHTLY=none`.\n"
        "- **Cleanup:** the branch is deleted locally and on `origin`, and the worktree is removed.\n"
        "- **Other helper lines:** `PARITY=none`, `OWNER_CHECK=none`, `ACCEPTANCE=done` (3 of 3 criteria).\n\n"
        "The change is 3 files, +147 -16.",
        # An app-launcher feature: the Lite counterpart is still open, which is no step for the owner.
        "- `GATE-RESULT: PASS` through the evidence helper, FRESH at merge.\n- `MAC_PREMERGE=pass`.\n"
        "- The branch and worktree are deleted. Branch residue is `VERDICT=complete`.\n\n"
        "**Still open:** The same change for app-launcher-lite is `app-launcher-lite#1114` (`PARITY=open`). "
        "`OWNER_CHECK=none`.",
        # A fleet-config fix whose last acceptance box waits on the next dispatch.
        "## Open items\n- **Acceptance:** `ACCEPTANCE=unverifiable`. The Usage-tab criterion is an unticked box.\n"
        "## Landed\n- **Primary checkout:** `PRIMARY=live behind=0`.\n"
        "- **Other checks:** `PARITY=none`, `OWNER_CHECK=none` (`SCHEDULED_READ=chief`).\n"
        "- **Pings:** I sent no Telegram messages, per the brief.",
        # The owner check named on a line that reads none is no hand-off.
        "- **Skipped:** no Telegram pings, per the brief. The owner check printed `OWNER_CHECK=none` and "
        "the parity check `PARITY=none`.\n\nI did not restart :8446, :8466 or the hub.",
        # Only a residue line and the work-summary table survive the tail cut.
        "- Owner check, parity and branch residue are all clean.\n- The worktree is removed.\n\n"
        "| | File | + | - |\n|---|---|--:|--:|\n| new | `scripts/tray_lifecycle.ps1` | +649 | -0 |",
        # A hand-off phrase the sentence denies, beside `OWNER_CHECK=none`.
        "Merged, and there is nothing for you to verify.\n\n`OWNER_CHECK=none`.",
        "Merged and live; nothing is waiting on you.\n\n`OWNER_CHECK=none`.",
        "`OWNER_CHECK=none`. The issue has no `needs-owner` or `needs-validation` label; merged.",
        # A passed Mac check reported in words, with the machine line agreeing.
        "Merged. The Mac pre-merge check passed on the Mac (`MAC_PREMERGE=pass`).\n`OWNER_CHECK=none`.",
        "- Mac pre-merge check ran on the mac and passed.\n- `MAC_PREMERGE=pass`, `OWNER_CHECK=none`. Merged.",
        # The standing optional session-host restart note, in its two usual shapes.
        # term-name-exempt: the owner named in a lane's report is the hand-off under test
        "Merged; `OWNER_CHECK=none`.\n\nThe session host reports `stale-relevant` from earlier merges, so Roberto "
        "may restart it when convenient. That is your decision, not part of this lane.",
        "Merged; `OWNER_CHECK=none`.\n- The :8466 host is `stale-relevant`; restart is optional, your call:\n"
        "  `powershell -File scripts/restart-session-host.ps1 -Port 8466`",
    ],
    # The same denial with no machine line to back it, or beside an exception, is still a hand-off.
    "hands a step to the owner (for you to)": [
        "Merged. There is nothing for you to verify.",
        "`OWNER_CHECK=none`. Merged. There is nothing for you to verify except the new card.",
        "`OWNER_CHECK=none`. Merged. Apart from the hub restart, there is nothing for you to do.",
        "`OWNER_CHECK=none`. Merged. It is a yes/no for you to settle.",
    ],
    "hands a step to the owner (you'll need to)": [
        "`OWNER_CHECK=none`. Merged. No restart ran, so you'll need to do it.",
        # A genuine step beside the restart note stays a hand-off.
        "`OWNER_CHECK=none`. Merged.\nThe session host is `stale-relevant`; a restart is optional.\n"
        "You'll need to confirm the new card.",
        "`OWNER_CHECK=none`. Merged. The session host is `stale-relevant`, a restart is optional, "
        "and you'll need to confirm the new card.",
    ],
    "hands a step to the owner (on the mac)": [
        # No machine line agrees, so the words alone do not clear it.
        "Merged. `OWNER_CHECK=none`. The Mac pre-merge check passed on the Mac.",
        # The check passed, but a different step is still the owner's on the Mac.
        "Merged. `MAC_PREMERGE=pass`, `OWNER_CHECK=none`. The pre-merge check passed. Open the card on the mac.",
    ],
    "report names no finish line": [
        "The gate is running in the worktree and I'm waiting on the monitor for its `exit=` line. "
        "Once it ends I'll read `GATE-RESULT`, and only on PASS go on to `/issue-finish`.",
        "The final gate comes after the older run ends. I'm holding here for the monitor, with the "
        "commit done and the PR still a draft.",
    ],
    # term-name-exempt: the owner named in a lane's report is the hand-off under test
    "hands a step to the owner (roberto)": [
        # term-name-exempt: the owner named in a lane's report is the hand-off under test
        "`OWNER_CHECK=none`.\n**Left for Roberto**\n- **Restart the hub** now.",
        # term-name-exempt: a required session-host restart, with nothing marking it optional
        "`OWNER_CHECK=none`. Merged. Roberto must restart the session host before the fix is live.",
    ],
    "hands a step to the owner (owner check)": [
        "`OWNER_CHECK=none`.\n- **Not tested:** the real launch. The owner check carries the step for you.",
    ],
}
for want, excerpts in _REPLAY.items():
    for n, excerpt in enumerate(excerpts):
        w = World()
        w.event("e1", excerpt=excerpt, busy=True)
        rc, out = w.run(dry_run=True)
        line = "action=would-close" if want == "close" else f"action=left reason={want}"
        check(line in out, f"replay {want} #{n}: {line} (got {out.splitlines()[0]!r})")

# ---- exactly one journal line per event -------------------------------------------------


def autopilot_lines(world):
    return [e for e in world.journal() if e.get("actor") == "autopilot"]


w = World()
w.event("e1")
w.run(dry_run=True)
w.run(dry_run=True)
check(len(autopilot_lines(w)) == 1, f"an event two dry-run passes both see is journalled once (got {autopilot_lines(w)})")
w.run()
check(w.status() == "merged", "a dry-run verdict does not keep a later `on` pass from closing the lane")

# The chief's inbox judges first: the launcher's pass came too late for most finished lanes.
w = World(mode="dry-run")
w.event("e1")
rc, out = w.inbox_run()
check("AUTOPILOT_EVENT id=e1 ref=app-a#7 action=would-close" in out and "- app-a#7: turn ended" in out,
      f"dry-run: inbox judges the event, then hands it to the chief (got {out!r})")
check(w.files()[0] == [] and w.status() == "building", "dry-run: the chief claims it and nothing is closed")
w.run(dry_run=True)
check(len(autopilot_lines(w)) == 1, "the launcher's pass after inbox journals nothing more")

w = World(mode="dry-run")
w.event("e1")
w.run(dry_run=True)
rc, out = w.inbox_run()
check("AUTOPILOT_EVENT" not in out and len(autopilot_lines(w)) == 1, "inbox after the launcher's pass judges nothing again")

w = World(mode="on")
w.event("e1")
w.event("e9", kind="needs-input", ms=1005)
rc, out = w.inbox_run()
check("action=closed" in out and w.status() == "merged" and "stop" in w.kinds(),
      f"on: inbox closes the finished lane out (got {out!r})")
check("needs input" in out.lower() and "- app-a#7: turn ended" not in out,
      f"on: the chief's batch holds the rest, not the closed lane (got {out!r})")

w = World(mode="off")
w.event("e1")
rc, out = w.inbox_run()
check("AUTOPILOT" not in out and not [c for c in w.calls if c[0] == "issue"], "off: inbox judges nothing")
w = World(mode=OSError("refused"))
w.event("e1")
rc, out = w.inbox_run()
check("AUTOPILOT=unknown reason=launcher unreachable" in out and not [c for c in w.calls if c[0] == "issue"],
      f"an unread switch is unknown and judges nothing (got {out!r})")

# A reader's reservation holds; a dead reader's is taken over.
ledger = autopilot.ledger_file()
check(autopilot.reserve(ledger, "x1") and not autopilot.reserve(ledger, "x1"), "a fresh reservation blocks a second reader")
later = autopilot.state_rows.utc_now() + timedelta(seconds=autopilot.RESERVE_STALE_SECONDS + 1)
check(autopilot.reserve(ledger, "x1", now=later), "a reservation older than the stale age is taken over")

for label in ("needs-owner", "needs-validation"):
    w = World(issue={"state": "CLOSED", "stateReason": "COMPLETED", "labels": [label], "prs": [("app-a", 12)]})
    w.event("e1")
    rc, out = w.run()
    check(f"reason=issue labelled {label}" in out and w.files()[0] == ["1000-e1.json"], f"an issue labelled {label} is left")

# ---- not finished: left untouched and not journalled ---------------------------------------

w = World(issue={"state": "OPEN", "labels": [], "prs": []})
w.event("e1", excerpt="The gate is running; I'm waiting on the monitor.")
rc, out = w.run()
check("reason=issue open" in out and w.journal() == [] and w.files()[0] == ["1000-e1.json"],
      "a mid-run lane whose issue is open is left, unjournalled")
w = World(issue={"state": "OPEN", "labels": [], "prs": []})
w.event("e1")
rc, out = w.run()
check("action=left reason=issue open" in out and w.files()[0] == ["1000-e1.json"] and "stop" not in w.kinds()
      and [e["kind"] for e in w.journal()] == ["failed"],
      f"an open issue whose report carries a finish line is left, and journalled (got {out!r})")
w = World(prs_merged=False)
w.event("e1")
check("reason=closing PR not merged" in w.run()[1], "a closing PR that is not merged is left")
w = World(verify=("DIRTY", "on a feature branch"))
w.event("e1")
check("reason=verify dirty: on a feature branch" in w.run()[1], "a checkout that does not verify is left")
w = World(verify=("UNKNOWN", "not a git repo"))
w.event("e1")
rc, out = w.run()
check("action=unknown" in out and rc == 1 and w.files()[0] == ["1000-e1.json"], "an unreadable checkout is unknown")
w = World(issue={"error": "gh issue view failed"})
w.event("e1")
rc, out = w.run()
check("action=unknown reason=issue unread" in out and rc == 1, "an unread issue is unknown, never closed")

# ---- an open issue held only for the owner's validation -----------------------------------

_LATER, _EARLIER = "2999-01-01T00:00:00Z", "2020-01-01T00:00:00Z"
_MERGED_PR = {"state": "MERGED", "mergedAt": _LATER}
_HELD_REPORT = ("Merged PR #12, gate PASS. VISUAL_PROOF=fresh\nOWNER_CHECK=required APPLIED=yes label=needs-validation\n"
                "The issue stays open: the audio needs a listen on the iPhone.")


def held(excerpt=_HELD_REPORT, labels=("enhancement", "needs-validation"), prs=(_MERGED_PR,), dry_run=False, **world):
    lane = World(issue={"state": "OPEN", "labels": list(labels), "prs": []}, branch_prs=prs, **world)
    lane.event("e1", excerpt=excerpt)
    return (lane, *lane.run(dry_run=dry_run))


w, rc, out = held()
check("action=closed" in out and rc == 0 and w.kinds() == ["stop", "sweep", "drain"] and w.status() == "merged"
      and w.files() == ([], []), f"a merged lane held open for validation is closed out (got {out!r})")
check(any(e["kind"] == "note" and e["text"].startswith("closed out app-a#7")
          and "issue held open for validation" in e["text"] for e in w.journal()),
      "its close-out is journalled as an issue held open for validation")
w, rc, out = held(dry_run=True)
check("action=would-close" in out and "held open for validation" in out and w.kinds() == ["drain"], "dry-run says so too")

_HELD_LEFT = {
    "report names no finish line": {"excerpt": "The gate is running; needs-validation comes after."},
    "VISUAL_PROOF=missing": {"excerpt": _HELD_REPORT.replace("fresh", "missing")},
    "OWNER_CHECK=refused": {"excerpt": "Merged. OWNER_CHECK=refused APPLIED=no"},
    "asks a question": {"excerpt": _HELD_REPORT + "\nShould the old row go too?"},
    "hands a step to the owner (your call)": {"excerpt": _HELD_REPORT + "\nWhich codec to keep is your call."},
    # term-name-exempt: the owner named in a lane's report is the hand-off under test
    "hands a step to the owner (roberto)": {"excerpt": _HELD_REPORT + "\nRoberto must restart the hub first."},
    "issue open, labelled needs-owner": {"labels": ("needs-owner", "needs-validation")},
    "issue open, no PR merged since dispatch": {"prs": ()},
    "issue open, no PR merged since dispatch ": {"prs": ({"state": "MERGED", "mergedAt": _EARLIER},)},
    "issue open, a PR for it is still open": {"prs": (_MERGED_PR, {"state": "OPEN", "mergedAt": None})},
    "verify dirty: on a feature branch": {"verify": ("DIRTY", "on a feature branch")},
}
for reason, kwargs in _HELD_LEFT.items():
    w, rc, out = held(**kwargs)
    check(f"action=left reason={reason.strip()}" in out and "stop" not in w.kinds() and w.files()[0] == ["1000-e1.json"],
          f"held for validation, but {reason.strip()}: left for the chief (got {out!r})")
w, rc, out = held(prs=None)
check("action=unknown reason=issue open, its PRs unread" in out and "stop" not in w.kinds() and rc == 1,
      "an unread PR list is unknown, never closed")

_GH_PRS = [{"state": "MERGED", "mergedAt": _LATER, "headRefName": "feat/7-card"},
           {"state": "MERGED", "mergedAt": _LATER, "headRefName": "feat/70-other"},
           {"state": "OPEN", "mergedAt": None, "headRefName": "chore/bump-7-card"}]
prior_gh = autopilot.git_run.run_gh
try:
    for returncode, want in ((0, _GH_PRS[:1]), (1, None)):
        autopilot.git_run.run_gh = lambda *_a, rc=returncode, **_k: argparse.Namespace(
            returncode=rc, stdout=json.dumps(_GH_PRS))
        check(autopilot.fetch_branch_prs("app-a", 7) == want, f"only the issue's own branches count (gh exit {returncode})")
finally:
    autopilot.git_run.run_gh = prior_gh

# ---- the ledger: a judged event is not read again ----------------------------------------

w = World(prs_merged=False)
w.event("e1")
w.run()
first = [c for c in w.calls if c[0] == "issue"]
w.calls.clear()
rc, out = w.run()
check(len(first) == 1 and not [c for c in w.calls if c[0] == "issue"] and "AUTOPILOT_EVENT" not in out,
      "a left event is remembered and not judged again")
w = World(issue={"error": "x"})
w.event("e1")
w.run()
w.calls.clear()
w.run()
check([c for c in w.calls if c[0] == "issue"], "an unknown is judged again on the next pass")

# ---- the unconfirmed-dispatch retry --------------------------------------------------------

# The no-session-id form names no repo on its DISPATCH line; drain's stop line still does.
_UNCONF = "DISPATCH=unconfirmed reason=no-session-id\nDRAIN_STOPPED=app-a#9 reason=unconfirmed\n"
_EMPTY = {"live_sessions": {"available": True}, "columns": {"claude_turn": []}}
_NEW = {"live_sessions": {"available": True},
        "columns": {"claude_turn": [_session_card(session_id="cccccccc", project="app-a")]}}
w = World(drain_out=_UNCONF, boards=[_EMPTY, _NEW])
rc, out = w.run()
managed, _ = chief_managed.read_marks()
check("AUTOPILOT_RECOVERED=app-a#9 session=cccccccc plan=recorded" in out and managed.get("cccccccc", {}).get("number") == 9,
      f"a lane that surfaces is marked chief-managed (got {out!r})")
check(w.kinds().count("drain") == 1, "the drain runs once: nothing is dispatched again")
w = World(drain_out=_UNCONF, boards=[_EMPTY])
rc, out = w.run()
check("AUTOPILOT_RECOVERED=none ref=app-a#9 reason=not-on-board" in out and w.now >= autopilot.UNCONFIRMED_POLL_SECONDS,
      "a lane that never surfaces is reported after the poll")
check(any(e["kind"] == "failed" and "not dispatched again" in e["text"] for e in w.journal()),
      "the missing lane is journalled as failed")

# ---- the pieces ---------------------------------------------------------------------------

check(journal.make_entry("note", "x").get("actor") is None, "the chief's own entries carry no actor field")
try:
    journal.make_entry("note", "x", actor="someone")
    check(False, "an unknown actor is refused")
except ValueError:
    check(True, "an unknown actor is refused")
check(mailbox.claim_one(_TMP, _TMP / "missing-1.json") is None, "claiming a file that is gone returns None")
check(co.cli.build_parser("x").parse_args(["autopilot", "--dry-run"]).func is autopilot.cmd_autopilot,
      "`chief_ops.py autopilot` reaches cmd_autopilot")

remove_dir(_TMP)
_h.report_and_exit("test_chief_autopilot")
