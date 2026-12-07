"""`chief_ops.py autopilot`: close out finished chief lanes without the chief model.

App-launcher runs this on the chief tick behind its own Settings switch; the
chief can run it by hand too. It is one deterministic pass over the mailbox
(contract: docs/chief-mailbox.md) that takes only the events it can finish and
leaves every other event exactly where the chief's `inbox` finds it.

1. **Read without claiming.** Every unclaimed root event is read in place
   (`mailbox.peek_events`). Kinds other than `turn-end` and `session-end` are
   never touched.
2. **Judge each worker event.** It is a *finished lane* only when every fact
   holds: the session is chief-managed for that same repo#N (and `dispatch_id`),
   the issue is closed as completed, the lane's report shows nothing missing,
   the issue carries no owner-check label, a PR that closed it is merged, and
   `dirty_tree_check` reads the repo's checkout clean on its default branch.
   "Nothing missing" means an excerpt exists, the turn did not end busy, no
   `VISUAL_PROOF=`, `OWNER_CHECK=` or `MAC_PREMERGE=` line reads missing,
   refused, skipped or unknown, and the lane hands no check or question to
   the owner. A fact that cannot be read is `unknown`, never a pass.
3. **Close it out.** Only then is that one event claimed, by id
   (`mailbox.claim_one`), and the existing verbs run in order: `stop` (when
   the session is still live), `plan set --status merged` (when the plan has
   the row), `sweep --apply`, `ack`. A step that fails puts the event back
   unclaimed (`mailbox.release_claim`) for the chief.
4. **Drain once.** `drain` then fills the freed slots with every rail it has.
   Its one retry is an unconfirmed dispatch: the Board is polled for the lane
   for up to `UNCONFIRMED_POLL_SECONDS`, a lane that appears is marked
   chief-managed and recorded in the plan, and nothing is ever dispatched
   again.

Every close-out, every event left for a reason and every unknown writes one
journal entry with `"actor": "autopilot"` (docs/chief-journal.md). An event
that is simply not finished (its issue still open, a human-started session)
is printed only. Judged events are remembered by id in `chief-autopilot.json`
(state dir, pruned after a day) so the next pass neither re-reads GitHub nor
re-journals them; an `unknown` is not remembered, and is judged again.

`--dry-run` claims nothing, changes nothing (drain runs as a dry run too) and
journals `note` entries that start with `would:`.

Output: one `AUTOPILOT_EVENT id=<id> ref=<repo#N> action=<a> reason=<r>` line
per worker event, where `<a>` is `closed`, `would-close`, `left`, `unknown` or
`taken` (another reader claimed it first). Then drain's own lines and the summary
`AUTOPILOT=done|dry-run closed=<n> left=<n> unknown=<n>`. Exit 0, or 1 when
any event or the drain read as unknown.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import subprocess
import time
import urllib.error
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import chief_managed
import chief_plan
import dirty_tree_check
import git_run
from fleet_core import state_rows

from . import commands, digest, drain, journal, launcher, mailbox, plan_cli, rails

ACTOR = "autopilot"
LEDGER_FILENAME = "chief-autopilot.json"
WORKER_KINDS = ("turn-end", "session-end")
OWNER_LABELS = frozenset({"needs-owner", "needs-validation"})
GH_TIMEOUT_SECONDS = 30.0
# A spawn the launcher did not confirm can take this long to reach the Board.
UNCONFIRMED_POLL_SECONDS = 60.0
UNCONFIRMED_POLL_INTERVAL = 5.0

# A report line whose value is any of these means a check did not pass.
_MARKER_OK = {
    "VISUAL_PROOF": frozenset({"fresh", "n/a"}),
    "OWNER_CHECK": frozenset({"none"}),
    "MAC_PREMERGE": frozenset({"pass", "not-applicable"}),
}
_MARKER = re.compile(r"\b(VISUAL_PROOF|OWNER_CHECK|MAC_PREMERGE)=([A-Za-z/_-]+)")
# The lane hands a step to the owner. Over-matching only wakes the chief, as today.
_HANDOFF = re.compile(
    # term-name-exempt: lanes hand the owner a step by name, so the detector must match it
    r"\b(roberto|for you to|you(?:'ll| will)? need to|please (?:check|confirm|verify|validate|test|run|restart)"
    r"|needs-owner|needs-validation|owner check|real device|on (?:the|your) (?:iphone|phone|mac)"
    r"|not yet live|your call|your decision|waiting (?:on|for) you)\b",
    re.IGNORECASE,
)
_QUESTION_LINE = re.compile(r"\?[\s*_`)\]]*$")
# Drain names the row it stopped on for every unconfirmed form, including one with no session id.
_UNCONFIRMED = re.compile(r"^DRAIN_STOPPED=([^#\s]+)#(\d+) reason=unconfirmed\b", re.MULTILINE)


@dataclass
class Verdict:
    """What the pass decided about one event. `journal` False means print only."""
    action: str  # close | left | unknown | not-finished
    reason: str
    journal: bool = True


@dataclass
class Facts:
    """The outside reads, replaceable in tests: GitHub, the checkout and the launcher."""
    issue: Callable[[str, int], Dict[str, Any]] = field(default_factory=lambda: fetch_issue)
    pr_merged: Callable[[str, int], Optional[bool]] = field(default_factory=lambda: fetch_pr_merged)
    verify: Callable[[str], Tuple[str, str]] = field(default_factory=lambda: verify_merged)
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


# ---- outside reads -------------------------------------------------------------

def fetch_issue(repo: str, number: int) -> Dict[str, Any]:
    """`state`, `stateReason`, label names and closing PRs `(repo, n)`; `error` when unread."""
    try:
        res = git_run.run_gh(
            ["issue", "view", str(number), "--repo", f"{launcher.DEFAULT_OWNER}/{repo}",
             "--json", "state,stateReason,labels,closedByPullRequestsReferences"],
            timeout=GH_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"error": f"gh did not answer ({type(exc).__name__})"}
    if res.returncode != 0:
        return {"error": "gh issue view failed"}
    try:
        data = json.loads(res.stdout)
    except ValueError:
        return {"error": "unparseable gh output"}
    prs = []
    for ref in data.get("closedByPullRequestsReferences") or []:
        pr_repo = ((ref or {}).get("repository") or {}).get("name") or repo
        if isinstance((ref or {}).get("number"), int):
            prs.append((str(pr_repo), ref["number"]))
    return {"state": data.get("state"), "stateReason": data.get("stateReason"),
            "labels": [str((label or {}).get("name") or "") for label in data.get("labels") or []],
            "prs": prs}


def fetch_pr_merged(repo: str, number: int) -> Optional[bool]:
    """Whether the PR is merged; None when it could not be read."""
    try:
        res = git_run.run_gh(
            ["pr", "view", str(number), "--repo", f"{launcher.DEFAULT_OWNER}/{repo}", "--json", "state"],
            timeout=GH_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    try:
        return json.loads(res.stdout).get("state") == "MERGED"
    except (ValueError, AttributeError):
        return None


def verify_merged(repo: str) -> Tuple[str, str]:
    """`verify --expect merged` on the repo's checkout: `(CLEAN|DIRTY|UNKNOWN, reason)`."""
    try:
        path = rails.resolve_repo_path(repo)
        default = dirty_tree_check.detect_default_branch(path)
        branch, empty, ahead = dirty_tree_check.gather(path, default)
    except (dirty_tree_check.Unreadable, ValueError) as exc:
        return "UNKNOWN", str(exc)
    result = dirty_tree_check.evaluate("merged", branch, default, None, empty, ahead)
    return result.status, result.reason or ""


# ---- judging one event -----------------------------------------------------------

def report_gap(event: Dict[str, Any]) -> Optional[str]:
    """Why the lane's report does not show everything done; None when it does."""
    excerpt = event.get("excerpt")
    if not isinstance(excerpt, str) or not excerpt.strip():
        return "no report excerpt"
    if event.get("busy") is True:
        return "turn ended busy"
    for name, value in _MARKER.findall(excerpt):
        if value.lower() not in _MARKER_OK[name]:
            return f"{name}={value}"
    match = _HANDOFF.search(excerpt)
    if match:
        return f"hands a step to the owner ({match.group(0).lower()})"
    if any(_QUESTION_LINE.search(line.rstrip()) for line in excerpt.splitlines()):
        return "asks a question"
    return None


def managed_gap(event: Dict[str, Any], managed: Optional[Dict[str, Any]]) -> Optional[Verdict]:
    """A verdict when the event is not from a chief-managed lane for its own repo#N."""
    if managed is None:
        return Verdict("unknown", "chief-managed registry unreadable")
    row = managed.get(str(event.get("launcher_sid") or ""))
    if not isinstance(row, dict):
        return Verdict("not-finished", "not chief-managed", journal=False)
    same = (str(row.get("repo") or "").lower() == str(event.get("repo") or "").lower()
            and str(row.get("number")) == str(event.get("number")))
    event_dispatch, row_dispatch = event.get("dispatch_id"), row.get("dispatch_id")
    if not same or (event_dispatch and row_dispatch and event_dispatch != row_dispatch):
        return Verdict("not-finished", "another dispatch of this session", journal=False)
    return None


def judge(event: Dict[str, Any], managed: Optional[Dict[str, Any]], facts: Facts) -> Verdict:
    """Close only on every fact; cheap reads first, GitHub and the checkout last."""
    gap = managed_gap(event, managed)
    if gap is not None:
        return gap
    repo, number = str(event["repo"]), int(event["number"])
    issue = facts.issue(repo, number)
    if issue.get("error"):
        return Verdict("unknown", f"issue unread: {issue['error']}")
    if issue.get("state") != "CLOSED":
        return Verdict("not-finished", "issue open", journal=False)
    if issue.get("stateReason") not in (None, "", "COMPLETED"):
        return Verdict("left", f"issue closed as {str(issue['stateReason']).lower()}")
    report = report_gap(event)
    if report is not None:
        return Verdict("left", report)
    labels = OWNER_LABELS.intersection(issue.get("labels") or [])
    if labels:
        return Verdict("left", f"issue labelled {sorted(labels)[0]}")
    if not issue.get("prs"):
        return Verdict("left", "no PR closed the issue")
    merged = [facts.pr_merged(pr_repo, pr_number) for pr_repo, pr_number in issue["prs"]]
    if True not in merged:
        return Verdict("unknown" if None in merged else "left",
                       "closing PR unread" if None in merged else "closing PR not merged")
    status, why = facts.verify(repo)
    if status != "CLEAN":
        return Verdict("unknown" if status == "UNKNOWN" else "left", f"verify {status.lower()}: {why}")
    return Verdict("close", "merged and verified")


# ---- closing one lane ------------------------------------------------------------

def _run_quiet(func: Callable[[argparse.Namespace], int], ns: argparse.Namespace) -> Tuple[int, str]:
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = func(ns)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return 2, buf.getvalue() + f"ERROR={type(exc).__name__}: {exc}"
    return rc, buf.getvalue()


def _stop_if_live(args: argparse.Namespace, sid: str) -> Optional[str]:
    """Stop the lane when the Board shows it live; the failure reason, else None."""
    try:
        board = launcher._request(args.base_url, "/api/board")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return f"board unread ({type(exc).__name__})"
    if digest.source_unavailable(board, "live_sessions") is not None:
        return "session list unread"
    if not rails.session_holds_live_pty(board.get("columns") or {}, sid):
        return None
    rc, out = _run_quiet(commands.cmd_stop, argparse.Namespace(
        sid=sid, kill=False, plan_file=args.plan_file, base_url=args.base_url))
    return None if rc == 0 else f"stop not confirmed ({_first_line(out)})"


def _mark_plan_merged(plan_path: Path, ref: str) -> Optional[str]:
    """`plan set <ref> --status merged`, journalled as the autopilot's; None also when no row."""
    events: List[Tuple[str, str, Optional[str]]] = []
    ns = argparse.Namespace(ref=ref, status=chief_plan.QueueStatus.MERGED.value, note=None, title=None,
                            model=None, kind=None, brief=None, after=None)
    try:
        doc = chief_plan.load(plan_path)
        if not any(f"{row['repo']}{row['ref']}".lower() == ref.lower() for row in doc["queue"]):
            return None
        chief_plan.update(plan_path, plan_cli._set_mutation(ns, events, []))
    except (ValueError, OSError) as exc:
        return f"plan not updated ({type(exc).__name__}: {exc})"
    for kind, text, event_ref in events:
        journal.log_transition(journal.journal_for_plan(plan_path), kind, text, event_ref, actor=ACTOR)
    return None


def close_lane(args: argparse.Namespace, inbox: Path, path: Path, event: Dict[str, Any],
               plan_path: Path) -> Tuple[str, str]:
    """`(action, reason)` after running the close-out on one claimed event."""
    held = mailbox.claim_one(inbox, path)
    if held is None:
        return "taken", "another reader claimed it first"
    ref = f"{event['repo']}#{event['number']}"
    steps: List[Callable[[], Optional[str]]] = [
        lambda: _stop_if_live(args, str(event.get("launcher_sid") or "")),
        lambda: _mark_plan_merged(plan_path, ref),
        lambda: _sweep(args),
    ]
    for step in steps:
        failure = step()
        if failure is not None:
            mailbox.release_claim(inbox, held, path.name)
            return "unknown", failure
    mailbox.ack_events(inbox, [str(event["id"])])
    return "closed", "lane stopped, plan merged, worktrees swept"


def _sweep(args: argparse.Namespace) -> Optional[str]:
    rc, out = _run_quiet(commands.cmd_sweep, argparse.Namespace(root=None, apply=True, base_url=args.base_url))
    return None if rc == 0 else f"sweep left a worktree it could not remove ({_first_line(out)})"


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "no output")


# ---- the ledger --------------------------------------------------------------------

def ledger_file() -> Path:
    return state_rows.state_file(LEDGER_FILENAME)


def remember(path: Path, judged: Dict[str, Dict[str, str]]) -> None:
    if not judged:
        return
    with state_rows.state_lock(path):
        rows = state_rows.prune_rows(state_rows.read_rows(path), stamp_field="at")
        rows.update(judged)
        state_rows.write_rows(path, rows)


# ---- the unconfirmed-dispatch retry ----------------------------------------------------

def recover_unconfirmed(args: argparse.Namespace, drain_out: str, plan_path: Path, facts: Facts) -> Optional[str]:
    """Poll for a lane drain could not confirm; the journal line, or None when there was none."""
    match = _UNCONFIRMED.search(drain_out)
    if match is None:
        return None
    repo, number = match.group(1), int(match.group(2))
    ref = f"{repo}#{number}"
    deadline = facts.clock() + UNCONFIRMED_POLL_SECONDS
    while True:
        sid = _new_lane_sid(args.base_url, repo)
        if sid is not None:
            chief_managed.mark(sid, repo, number, dispatch_id=uuid.uuid4().hex)
            plan = "recorded"
            try:
                chief_plan.update(plan_path, lambda d, lane=sid: drain.record_lane(d, repo, f"#{number}", lane, None))
            except (ValueError, OSError) as exc:
                plan = f"not-recorded ({type(exc).__name__})"
            _journal("dispatched", f"unconfirmed dispatch of {ref} surfaced as a lane; marked chief-managed",
                     ref, plan_path)
            return f"AUTOPILOT_RECOVERED={ref} session={sid} plan={plan}"
        if facts.clock() >= deadline:
            _journal("failed", f"unconfirmed dispatch of {ref} not on the Board after "
                               f"{UNCONFIRMED_POLL_SECONDS:g}s; not dispatched again", ref, plan_path)
            return f"AUTOPILOT_RECOVERED=none ref={ref} reason=not-on-board"
        facts.sleep(UNCONFIRMED_POLL_INTERVAL)


def _new_lane_sid(base_url: str, repo: str) -> Optional[str]:
    """A live session holding `repo` that is not chief-managed yet: the unconfirmed spawn."""
    try:
        board = launcher._request(base_url, "/api/board")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    if digest.source_unavailable(board, "live_sessions") is not None:
        return None
    managed, _ = chief_managed.read_marks()
    occupancy = rails.repo_occupancy(board.get("columns") or {}, exclude_sid=rails.caller_session_id(),
                                     managed=managed or {})
    info = occupancy.get(repo.lower())
    sid = str((info or {}).get("session_id") or "")
    return sid if sid and sid not in (managed or {}) else None


def _journal(kind: str, text: str, ref: Optional[str], plan_path: Path) -> None:
    journal.log_transition(journal.journal_for_plan(plan_path), kind, text, ref, actor=ACTOR)


# ---- the command ---------------------------------------------------------------------

def _record_verdict(args: argparse.Namespace, verdict: Verdict, ref: str, plan_path: Path) -> None:
    if not verdict.journal:
        return
    if args.dry_run:
        what = "close out" if verdict.action == "close" else "leave for the chief"
        _journal("note", f"would: {what} {ref}: {verdict.reason}", ref, plan_path)
    elif verdict.action in ("left", "unknown"):
        _journal("failed", f"left {ref} for the chief: {verdict.reason}", ref, plan_path)


def cmd_autopilot(args: argparse.Namespace, facts: Optional[Facts] = None) -> int:
    facts = facts or Facts()
    inbox = Path(args.inbox) if getattr(args, "inbox", None) else mailbox.chief_inbox_dir()
    plan_path = Path(args.plan_file) if args.plan_file else chief_plan.plan_file()
    ledger_path = ledger_file()
    seen = state_rows.read_rows(ledger_path)
    managed, _ = chief_managed.read_marks()
    counts = {"closed": 0, "left": 0, "unknown": 0}
    judged: Dict[str, Dict[str, str]] = {}
    for path, event in mailbox.peek_events(inbox):
        if event.get("kind") not in WORKER_KINDS or event["id"] in seen:
            continue
        try:
            ref = f"{event['repo']}#{int(event['number'])}"
        except (KeyError, TypeError, ValueError):
            continue  # no repo#N: nothing this pass could close
        verdict = judge(event, managed, facts)
        action, reason = verdict.action, verdict.reason
        _record_verdict(args, verdict, ref, plan_path)
        if action == "close" and args.dry_run:
            action = "would-close"
        elif action == "close":
            action, reason = close_lane(args, inbox, path, event, plan_path)
            if action == "closed":
                _journal("note", f"closed out {ref}: {reason}", ref, plan_path)
            elif action == "unknown":
                _journal("failed", f"left {ref} for the chief: {reason}", ref, plan_path)
        if action == "not-finished":
            action = "left"
        print(f"AUTOPILOT_EVENT id={event['id']} ref={ref} action={action} reason={reason}")
        counts["closed" if action in ("closed", "would-close") else
               "unknown" if action == "unknown" else "left"] += 1
        if action not in ("unknown", "taken", "closed"):
            judged[event["id"]] = {"action": action, "reason": reason, "at": state_rows.iso_z(state_rows.utc_now())}
    if not args.dry_run:
        remember(ledger_path, judged)
    rc, drain_out = _run_quiet(drain.cmd_drain, argparse.Namespace(
        dry_run=args.dry_run, plan_file=args.plan_file, base_url=args.base_url))
    print(drain_out, end="" if drain_out.endswith("\n") or not drain_out else "\n")
    if not args.dry_run:
        line = recover_unconfirmed(args, drain_out, plan_path, facts)
        if line:
            print(line)
    drain_unknown = rc != 0 or "DRAIN=unknown" in drain_out
    print(f"AUTOPILOT={'dry-run' if args.dry_run else 'done'} closed={counts['closed']} "
          f"left={counts['left']} unknown={counts['unknown']}" + (" drain=unknown" if drain_unknown else ""))
    return 1 if counts["unknown"] or drain_unknown else 0


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Mount `autopilot` on the `chief_ops.py` parser."""
    ap = sub.add_parser("autopilot", help="close out finished chief lanes, then drain (app-launcher#2904)")
    ap.add_argument("--dry-run", action="store_true", help="claim nothing, change nothing; journal what it would do")
    ap.add_argument("--plan-file", default=None, help="plan to read and write (default: the live chief plan)")
    ap.add_argument("--inbox", default=None, help="mailbox directory (tests); default the chief's inbox")
    ap.add_argument("--base-url", default=launcher.DEFAULT_BASE_URL)
    ap.set_defaults(func=cmd_autopilot)
