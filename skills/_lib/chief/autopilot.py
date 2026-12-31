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
   "Nothing missing" means an excerpt exists and carries a finish line
   (`OWNER_CHECK=`, `ACCEPTANCE=done`, `PRIMARY=live`, a merged PR...), no
   `VISUAL_PROOF=`, `OWNER_CHECK=` or `MAC_PREMERGE=` line reads missing,
   refused, skipped or unknown, and the lane hands no check or question to
   the owner. The event's `busy` flag is not read: it says a child process
   was running at the turn's end, not whether the lane finished. A fact that
   cannot be read is `unknown`, never a pass.
   One open issue is finished too: the lane shipped and left it open only for
   the owner to try (`needs-validation`, and no `needs-owner`). GitHub links no
   closing PR to it, so the proof is a PR from the issue's own branch
   (`<type>/<N>-...`) merged since this dispatch, with none still open. Its
   report may hand over that test, but not a restart or a decision.
3. **Close it out.** Only then is that one event claimed, by id
   (`mailbox.claim_one`), and the existing verbs run in order: `stop` (when
   the session is still live), `plan set --status merged` (when the plan has
   the row), `sweep --apply`, `ack`. A step that fails puts the event back
   unclaimed (`mailbox.release_claim`) for the chief. The sweep covers the whole
   fleet, so it fails a close-out only when this lane's own `<repo>-wt-<N>` is
   still there; other worktrees it keeps are printed as `AUTOPILOT_SWEEP=info`.
4. **Drain once.** `drain` then fills the freed slots with every rail it has.
   Its one retry is an unconfirmed dispatch: the Board is polled for the lane
   for up to `UNCONFIRMED_POLL_SECONDS`, a lane that appears is marked
   chief-managed and recorded in the plan, and nothing is ever dispatched
   again.

The chief's `inbox` runs steps 1-3 first (`cmd_inbox`) when the switch reads
`dry-run` or `on`, so every worker event is judged before the chief claims it,
whichever of the two readers wakes first.

Every close-out, every event left for a reason and every unknown writes one
journal entry with `"actor": "autopilot"` (docs/chief-journal.md). An event
that is simply not finished (its issue still open and no finish line in the
report, a human-started session) is printed only. Each event is reserved by id in `chief-autopilot.json`
(state dir, pruned after a day) before it is judged, so the launcher's pass
and the chief's `inbox` never both judge it, and no later pass re-reads GitHub
or re-journals it; a dry-run verdict is kept under its own key. An `unknown`
drops its row, and is judged again.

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
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import chief_managed
import chief_plan
import dirty_tree_check
import git_run
from fleet_core import state_rows

from . import chief_sweep, commands, digest, journal, launcher, mailbox, plan_cli, rails
from .drain import drain
from .plan_groups import history

ACTOR = "autopilot"
LEDGER_FILENAME = "chief-autopilot.json"
WORKER_KINDS = ("turn-end", "session-end")
VALIDATION_LABEL = "needs-validation"
OWNER_LABELS = frozenset({"needs-owner", VALIDATION_LABEL})
# A lane that just ended merged its PR minutes ago, so it is among the repo's newest.
BRANCH_PR_LIMIT = 50
GH_TIMEOUT_SECONDS = 30.0
# A spawn the launcher did not confirm can take this long to reach the Board.
UNCONFIRMED_POLL_SECONDS = 60.0
UNCONFIRMED_POLL_INTERVAL = 5.0
# Longer than the launcher's 300 s pass timeout: a `judging` row this old belongs to a dead reader.
RESERVE_STALE_SECONDS = 600.0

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
# In a report held for validation, a hand-off sentence that asks for more than trying the change.
_MORE_THAN_A_TRY = re.compile(r"\b(?:restart|needs-owner|your call|your decision)\b", re.IGNORECASE)
_QUESTION_LINE = re.compile(r"\?[\s*_`)\]]*$")
# "The owner check printed OWNER_CHECK=none": a line that names the owner check and reads
# none or clean reports that there is no owner step, so its "owner check" is no hand-off.
_OWNER_CHECK_CLEAR = re.compile(r"\b(?:none|clean)\b", re.IGNORECASE)
_OWNER_CHECK_WORDS = re.compile(r"owner check", re.IGNORECASE)
# A hand-off phrase the sentence itself denies ("nothing for you to verify"). Only this closed set
# of words may sit between the denial and the phrase, so "No restart ran, so you'll need to" and
# "a yes/no for you to settle" stay hand-offs.
_NEGATED_HANDOFF = re.compile(
    r"(?<![\w/-])(?:nothing|no)\b(?:[\s*_`]+(?:else|more|left|further|new|here|is|remains|step|action|need))*"
    r"[\s*_`]+(?:for you to|waiting (?:on|for) you|you(?:'ll| will)? need to"
    r"|needs-(?:owner|validation)(?:[\s*_`]*(?:/|\b(?:or|and|nor)\b)[\s*_`]*needs-(?:owner|validation))?)\b",
    re.IGNORECASE)
# A line with one of these may deny one step and still name another.
_EXCEPTION = re.compile(r"\b(?:except|but|besides|beyond|unless|until|other than|apart from|aside from)\b",
                        re.IGNORECASE)
# A sentence that reports the Mac pre-merge check as passed: "on the Mac" there is the check's
# own host, not a step for the owner. Cleared only when the machine line reads MAC_PREMERGE=pass.
_MAC_CHECK_WORDS = re.compile(r"\b(?:pre-?merge|check)\b", re.IGNORECASE)
_MAC_PASSED = re.compile(r"\b(?:passed|passes|green)\b", re.IGNORECASE)
_ON_THE_MAC = re.compile(r"\bon (?:the|your) mac\b", re.IGNORECASE)
# The standing session-host restart note: the host is `stale-relevant` after merges and the owner may
# restart it when convenient. Never part of a lane's own work, so it is information, not a hand-off.
# A sentence that names the host and a restart is exempt only with one of these markers; "must restart"
# alone stays a hand-off.
_HOST_NOTE = re.compile(r"\b(?:session[- ]host|restart-session-host|:846[66])", re.IGNORECASE)
_HOST_NOTE_MARKER = re.compile(
    r"stale-relevant|stale relevant|restart-session-host|\boptional(?:ly)?\b|when convenient"
    r"|\bmay restart\b|\bcan restart\b", re.IGNORECASE)
# A sentence that only comments on the note before it ("That is your decision."), not a new step.
_HOST_NOTE_ASIDE = re.compile(r"\s*(?:that|this|it)(?: is|'s| was)\b", re.IGNORECASE)
# Clause boundaries: a blank line, a list item, a `;`, a joining ", and"/", but", or the end of a
# sentence. A wrapped line and a bare comma are not one: "stale, so the owner may restart" is one clause.
_SENTENCE_BREAK = re.compile(
    r"(\n\s*\n|\n(?=\s*(?:[-*+]|\d+[.)])\s)|;\s*|,\s+(?:and|but)\s+|(?<=[.!?])\s+)", re.IGNORECASE)
# The closing lines /issue-finish prints; the excerpt is only the report's tail, so any one
# counts. A report with none of them is a mid-run note ("waiting for the gate"). The event's
# `busy` flag cannot tell the two apart: a lane can pause with no child process running.
_FINISHED = re.compile(
    r"OWNER_CHECK=|PARITY=|ACCEPTANCE=done|PRIMARY=live|GATE-RESULT: PASS|branch[- ]residue"
    r"|worktree (?:is |was )?removed|(?<!not )\b(?:squash-)?merged\b",
    re.IGNORECASE)
# Drain names the row it stopped on for every unconfirmed form, including one with no session id.
_UNCONFIRMED = re.compile(r"^DRAIN_STOPPED=([^#\s]+)#(\d+) reason=unconfirmed\b", re.MULTILINE)


@dataclass
class Verdict:
    """What the pass decided about one event. `journal` False means print only."""
    action: str  # close | left | unknown | not-finished
    reason: str
    journal: bool = True
    held: bool = False  # close, and the issue stays open for the owner's validation


@dataclass
class Facts:
    """The outside reads, replaceable in tests: GitHub, the checkout and the launcher."""
    issue: Callable[[str, int], Dict[str, Any]] = field(default_factory=lambda: fetch_issue)
    pr_merged: Callable[[str, int], Optional[bool]] = field(default_factory=lambda: fetch_pr_merged)
    branch_prs: Callable[[str, int], Optional[List[Dict[str, Any]]]] = field(
        default_factory=lambda: fetch_branch_prs)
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


def fetch_branch_prs(repo: str, number: int) -> Optional[List[Dict[str, Any]]]:
    """The repo's recent PRs, any state, from a `<type>/<number>-...` branch; None when unread."""
    try:
        res = git_run.run_gh(
            ["pr", "list", "--repo", f"{launcher.DEFAULT_OWNER}/{repo}", "--state", "all",
             "--limit", str(BRANCH_PR_LIMIT), "--json", "state,mergedAt,headRefName"],
            timeout=GH_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    try:
        own = re.compile(rf"[^/]+/{number}-")
        return [pr for pr in json.loads(res.stdout) if own.match(str(pr.get("headRefName") or ""))]
    except (ValueError, AttributeError, TypeError):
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

def _without_clear_owner_check(excerpt: str) -> str:
    """The excerpt with "owner check" blanked on each line that reports it as none or clean."""
    return "\n".join(_OWNER_CHECK_WORDS.sub(" ", line) if _OWNER_CHECK_CLEAR.search(line) else line
                     for line in excerpt.splitlines())


def _without_negated_handoff(excerpt: str) -> str:
    """The excerpt with each denied hand-off phrase blanked, on lines that make no exception."""
    return "\n".join(line if _EXCEPTION.search(line) else _NEGATED_HANDOFF.sub(" ", line)
                     for line in excerpt.splitlines())


def _by_sentence(excerpt: str, rewrite: Callable[[str], str]) -> str:
    """The excerpt with `rewrite` applied to each sentence, the separators kept as they were."""
    parts = _SENTENCE_BREAK.split(excerpt)
    return "".join(part if _SENTENCE_BREAK.fullmatch(part) else rewrite(part) for part in parts)


def _without_passed_mac_check(excerpt: str) -> str:
    """The excerpt with "on the Mac" blanked in each sentence that reports the Mac check as passed."""
    return _by_sentence(excerpt, lambda sentence: _ON_THE_MAC.sub(" ", sentence)
                        if _MAC_CHECK_WORDS.search(sentence) and _MAC_PASSED.search(sentence) else sentence)


def _without_host_restart_note(excerpt: str) -> str:
    """The excerpt with each optional session-host restart clause, and an aside on it, blanked."""
    out: List[str] = []
    after_note = False
    for part in _SENTENCE_BREAK.split(excerpt):
        if _SENTENCE_BREAK.fullmatch(part) or not part.strip():
            out.append(part)
            continue
        is_note = bool(_HOST_NOTE.search(part) and _HOST_NOTE_MARKER.search(part))
        out.append(" " if is_note or (after_note and _HOST_NOTE_ASIDE.match(part)) else part)
        after_note = is_note
    return "".join(out)


def _names_finish_line(event: Dict[str, Any]) -> bool:
    excerpt = event.get("excerpt")
    return isinstance(excerpt, str) and bool(_FINISHED.search(excerpt))


def _handoff(prose: str, held: bool) -> Optional[str]:
    """The phrase that hands the owner a step. `held`: trying the change is expected, more is not."""
    for part in _SENTENCE_BREAK.split(prose) if held else [prose]:
        match = _HANDOFF.search(part)
        if match and (not held or _MORE_THAN_A_TRY.search(part)):
            return match.group(0).lower()
    return None


def report_gap(event: Dict[str, Any], held: bool = False) -> Optional[str]:
    """Why the lane's report does not show everything done; None when it does.

    `held`: the issue is open for the owner's validation, so the report may say so."""
    excerpt = event.get("excerpt")
    if not isinstance(excerpt, str) or not excerpt.strip():
        return "no report excerpt"
    if not _FINISHED.search(excerpt):
        return "report names no finish line"
    markers = _MARKER.findall(excerpt)
    for name, value in markers:
        if value.lower() not in _MARKER_OK[name] and not (held and f"{name}={value.lower()}" == "OWNER_CHECK=required"):
            return f"{name}={value}"
    prose = _without_host_restart_note(_without_clear_owner_check(excerpt))
    # The machine line beats prose here too: the words alone do not show the check passed.
    if any(name == "MAC_PREMERGE" and value.lower() == "pass" for name, value in markers):
        prose = _without_passed_mac_check(prose)
    # The machine line beats prose here as well.
    if any(name == "OWNER_CHECK" and value.lower() == "none" for name, value in markers):
        prose = _without_negated_handoff(prose)
    step = _handoff(prose, held)
    if step:
        return f"hands a step to the owner ({step})"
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


def judge_open(event: Dict[str, Any], issue: Dict[str, Any], dispatched_at: str, facts: Facts) -> Verdict:
    """An open issue: close the lane only when it shipped and the issue waits on the owner's validation."""
    finish_line = _names_finish_line(event)
    labels = OWNER_LABELS.intersection(issue.get("labels") or [])
    if VALIDATION_LABEL not in labels:
        return Verdict("not-finished", "issue open", journal=finish_line)
    if labels != {VALIDATION_LABEL}:
        return Verdict("not-finished", "issue open, labelled needs-owner", journal=finish_line)
    report = report_gap(event, held=True)
    if report is not None:
        return Verdict("not-finished", report, journal=finish_line)
    repo, number = str(event["repo"]), int(event["number"])
    prs = facts.branch_prs(repo, number)
    if prs is None:
        return Verdict("unknown", "issue open, its PRs unread")
    if any(pr.get("state") == "OPEN" for pr in prs):
        return Verdict("not-finished", "issue open, a PR for it is still open")
    # Both stamps are `YYYY-MM-DDTHH:MM:SSZ`, so they compare as text. An earlier round's PR is no proof.
    if not (dispatched_at and any(pr.get("state") == "MERGED" and str(pr.get("mergedAt") or "") >= dispatched_at
                                  for pr in prs)):
        return Verdict("not-finished", "issue open, no PR merged since dispatch")
    status, why = facts.verify(repo)
    if status != "CLEAN":
        return Verdict("unknown" if status == "UNKNOWN" else "left", f"verify {status.lower()}: {why}")
    return Verdict("close", "merged and verified; issue held open for validation", held=True)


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
        row = (managed or {}).get(str(event.get("launcher_sid") or "")) or {}
        return judge_open(event, issue, str(row.get(chief_managed.STAMP_FIELD) or ""), facts)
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
                            model=None, kind=None, brief=None, after=None, weight=None,
                            reason=None, clears=None, children=None)
    try:
        doc = chief_plan.load(plan_path)
        if not any(f"{row['repo']}{row['ref']}".lower() == ref.lower() for row in history.all_rows(doc)):
            return None
        doc = chief_plan.update(plan_path, plan_cli._set_mutation(ns, events, []), actor=ACTOR)
    except (ValueError, OSError) as exc:
        return f"plan not updated ({type(exc).__name__}: {exc})"
    for kind, text, event_ref in events:
        journal.log_transition(journal.journal_for_plan(plan_path), kind, text, event_ref, actor=ACTOR,
                               now=chief_plan.parse_stamp(doc["updated_at"]))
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
        lambda: _sweep(args, str(event["repo"]), int(event["number"])),
    ]
    for step in steps:
        failure = step()
        if failure is not None:
            mailbox.release_claim(inbox, held, path.name)
            return "unknown", failure
    mailbox.ack_events(inbox, [str(event["id"])])
    return "closed", "lane stopped, plan merged, own worktree gone"


def _sweep(args: argparse.Namespace, repo: str, number: int) -> Optional[str]:
    """Run the fleet-wide sweep; the failure reason only when this lane's own worktree is still there.

    Its exit code counts every folder in the fleet that stays, and a busy fleet always has one."""
    _, out = _run_quiet(commands.cmd_sweep, argparse.Namespace(root=None, apply=True, base_url=args.base_url))
    name = f"{repo}{chief_sweep.WT_SEP}{number}"
    own = "no sweep row for it"
    for line in (raw.strip() for raw in out.splitlines()):
        parts = line.split()
        if len(parts) > 1 and parts[1].casefold() == name.casefold():
            own = " ".join(parts)
        elif line.startswith((chief_sweep.IN_USE + " ", "ERROR=")) or "-> STAYS" in line or "-> KEPT" in line:
            print(f"AUTOPILOT_SWEEP=info {line}")
    try:
        (chief_sweep.default_root() / name).lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"sweep: this lane's worktree {name} not checked ({type(exc).__name__})"
    return f"sweep left this lane's worktree {name} ({own})"


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "no output")


# ---- the ledger --------------------------------------------------------------------

def ledger_file() -> Path:
    return state_rows.state_file(LEDGER_FILENAME)


def ledger_key(event_id: str, dry_run: bool) -> str:
    """A dry-run verdict is kept apart, so switching to `on` still judges the event for real."""
    return f"dry-run:{event_id}" if dry_run else event_id


def reserve(path: Path, key: str, now: Optional[datetime] = None) -> bool:
    """Take `key` for judging; False when another reader judged it or is judging it now.

    The launcher's pass and the chief's `inbox` both judge, so the row is written before
    the judgment, under the ledger lock: one event, one verdict, one journal line. A
    `judging` row older than `RESERVE_STALE_SECONDS` is a reader that died, and is taken over."""
    now = now or state_rows.utc_now()
    with state_rows.state_lock(path):
        rows = state_rows.prune_rows(state_rows.read_rows(path), stamp_field="at", now=now)
        row = rows.get(key)
        if isinstance(row, dict) and not _stale_reservation(row, now):
            return False
        rows[key] = {"action": "judging", "reason": "", "at": state_rows.iso_z(now)}
        state_rows.write_rows(path, rows)
    return True


def _stale_reservation(row: Dict[str, Any], now: datetime) -> bool:
    if row.get("action") != "judging":
        return False
    try:
        taken = datetime.fromisoformat(str(row.get("at")).replace("Z", "+00:00"))
    except ValueError:
        return True
    return (now - taken).total_seconds() >= RESERVE_STALE_SECONDS


def settle(path: Path, key: str, action: str, reason: str) -> None:
    """Record the verdict; an `unknown` or `taken` event drops its row, so it is judged again."""
    with state_rows.state_lock(path):
        rows = state_rows.prune_rows(state_rows.read_rows(path), stamp_field="at")
        if action in ("unknown", "taken"):
            rows.pop(key, None)
        else:
            rows[key] = {"action": action, "reason": reason, "at": state_rows.iso_z(state_rows.utc_now())}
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
    elif verdict.action in ("left", "unknown", "not-finished"):
        _journal("failed", f"left {ref} for the chief: {verdict.reason}", ref, plan_path)


def judge_events(args: argparse.Namespace, inbox: Path, plan_path: Path, facts: Facts) -> Dict[str, int]:
    """Judge every worker event no reader has judged yet; one `AUTOPILOT_EVENT` line each."""
    ledger_path = ledger_file()
    managed, _ = chief_managed.read_marks()
    counts = {"closed": 0, "left": 0, "unknown": 0}
    for path, event in mailbox.peek_events(inbox):
        if event.get("kind") not in WORKER_KINDS:
            continue
        try:
            ref = f"{event['repo']}#{int(event['number'])}"
        except (KeyError, TypeError, ValueError):
            continue  # no repo#N: nothing this pass could close
        key = ledger_key(str(event["id"]), args.dry_run)
        if not reserve(ledger_path, key):
            continue
        action, reason = _act_on(args, inbox, path, event, ref, plan_path, managed, facts)
        settle(ledger_path, key, action, reason)
        print(f"AUTOPILOT_EVENT id={event['id']} ref={ref} action={action} reason={reason}")
        counts["closed" if action in ("closed", "would-close") else
               "unknown" if action == "unknown" else "left"] += 1
    return counts


def _act_on(args: argparse.Namespace, inbox: Path, path: Path, event: Dict[str, Any], ref: str,
            plan_path: Path, managed: Optional[Dict[str, Any]], facts: Facts) -> Tuple[str, str]:
    """`(action, reason)` for one reserved event: judged, journalled and, when finished, closed."""
    verdict = judge(event, managed, facts)
    action, reason = verdict.action, verdict.reason
    _record_verdict(args, verdict, ref, plan_path)
    if action == "close" and args.dry_run:
        return "would-close", reason
    if action == "close":
        action, reason = close_lane(args, inbox, path, event, plan_path)
        if action == "closed":
            reason += "; issue held open for validation" if verdict.held else ""
            _journal("note", f"closed out {ref}: {reason}", ref, plan_path)
        elif action == "unknown":
            _journal("failed", f"left {ref} for the chief: {reason}", ref, plan_path)
    return ("left" if action == "not-finished" else action), reason


def cmd_autopilot(args: argparse.Namespace, facts: Optional[Facts] = None) -> int:
    facts = facts or Facts()
    inbox = Path(args.inbox) if getattr(args, "inbox", None) else mailbox.chief_inbox_dir()
    plan_path = Path(args.plan_file) if args.plan_file else chief_plan.plan_file()
    counts = judge_events(args, inbox, plan_path, facts)
    rc, drain_out = _run_quiet(drain.cmd_drain, argparse.Namespace(
        dry_run=args.dry_run, plan_file=args.plan_file, base_url=args.base_url, actor=ACTOR))
    print(drain_out, end="" if drain_out.endswith("\n") or not drain_out else "\n")
    if not args.dry_run:
        line = recover_unconfirmed(args, drain_out, plan_path, facts)
        if line:
            print(line)
    drain_unknown = rc != 0 or "DRAIN=unknown" in drain_out
    print(f"AUTOPILOT={'dry-run' if args.dry_run else 'done'} closed={counts['closed']} "
          f"left={counts['left']} unknown={counts['unknown']}" + (" drain=unknown" if drain_unknown else ""))
    return 1 if counts["unknown"] or drain_unknown else 0


def read_mode(base_url: str) -> Tuple[Optional[str], str]:
    """The launcher's `chief_autopilot` switch: `(off|dry-run|on, "")`, or `(None, why)` when unread."""
    try:
        config = launcher._request(base_url, "/api/config")
    except urllib.error.HTTPError as exc:
        return None, f"launcher config unreadable (HTTP {exc.code})"
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None, "launcher unreachable"
    value = config.get("chief_autopilot") if isinstance(config, dict) else None
    if value in mailbox.AUTOPILOT_MODES:
        return str(value), ""
    return None, "launcher config has no valid chief_autopilot"


def cmd_judged_inbox(args: argparse.Namespace, facts: Optional[Facts] = None) -> int:
    """`chief_ops.py inbox`: with the switch at `dry-run` or `on`, judge new worker events first.

    The launcher's pass runs on a 30 s tick, and the chief claims every root event whenever it
    wakes, so without this the chief takes most finished lanes before any pass sees them. The
    ledger reservation keeps one verdict per event between this and the launcher's pass. An
    unread switch judges nothing and leaves the batch as before, with `AUTOPILOT=unknown` after it."""
    unread: Optional[str] = None
    if not args.count:
        inbox = mailbox.chief_inbox_dir()
        if any(event.get("kind") in WORKER_KINDS for _, event in mailbox.peek_events(inbox)):
            mode, why = read_mode(args.base_url)
            if mode is None:
                unread = why
            elif mode != "off":
                judge_events(argparse.Namespace(dry_run=mode == "dry-run", plan_file=None, base_url=args.base_url),
                             inbox, chief_plan.plan_file(), facts or Facts())
    rc = commands.cmd_inbox(args)
    if unread is not None:
        print(f"AUTOPILOT=unknown reason={unread}")
    return rc


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Mount `autopilot` on the `chief_ops.py` parser."""
    ap = sub.add_parser("autopilot", help="close out finished chief lanes, then drain (app-launcher#2904)")
    ap.add_argument("--dry-run", action="store_true", help="claim nothing, change nothing; journal what it would do")
    ap.add_argument("--plan-file", default=None, help="plan to read and write (default: the live chief plan)")
    ap.add_argument("--inbox", default=None, help="mailbox directory (tests); default the chief's inbox")
    ap.add_argument("--base-url", default=launcher.DEFAULT_BASE_URL)
    ap.set_defaults(func=cmd_autopilot)
