"""The drain's queue triggers: a label, a red default-branch workflow and a schedule.

Each trigger adds rows to the chief's plan queue and nothing else. Dispatch keeps
every rail it has (worker cap, one lane per repo, owner-check labels, the issue's live
state). Each trigger runs only behind `auto_drain` and its own switch in
`/api/board/chief/settings`, and only when that switch is a literal `true`:

- **label** (`trigger_label`): an open issue carrying `trigger_label_name`.
- **ci** (`trigger_ci`): a workflow on a repo's default branch whose latest finished run is
  red and the workflow is still active, when the repo has no open `ci-red-main` issue and no red row in the plan. The
  drain opens one such issue per red streak (public-safe text: workflow name and run
  link only) and queues it. CI is read at most every `CI_READ_EVERY`; the time sits in
  the ledger.
- **schedule** (`trigger_schedule`): each `{every, at, ref, brief}` entry in
  `trigger_schedules` whose local time fell after the previous schedule pass. Each due
  time is one event. The first pass after the switch turns on only records the time,
  so nothing is backfilled.

An issue queued by a label or a schedule must be authored by the owner, because these
repos are public and a stranger's text must never become a lane's instructions. It must
also carry no owner-check label. Every event gets an id in the drain ledger's `events`
mapping, so a row the chief or owner removed is never re-added by the same event. An
unreadable switch, setting or source prints its reason and queues nothing.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

import chief_plan
import gh_issue_fetch
import git_run
from fleet_core import fleet_repo_scan
from fleet_core.state_rows import iso_z

from . import switches

OWNER = gh_issue_fetch.OWNER
# The run kind a label or schedule row is briefed with (drain_run_issue.md).
ISSUE_KIND = "issue"
# A workflow that turned red on a default branch (drain_run_ci_run.md); queued ahead of audit rows.
CI_RUN_KIND = "ci-run"
CI_RED_LABEL = "ci-red-main"
SWITCHES = (("label", "trigger_label"), ("ci", "trigger_ci"), ("schedule", "trigger_schedule"))
# The CI read costs one `gh run list` per fleet repo, and the drain runs every chief turn.
CI_READ_EVERY = timedelta(minutes=15)
# Runs read per repo: enough to find the last green run behind a short red streak.
CI_RUN_LIMIT = 30
RED_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})
GREEN_CONCLUSIONS = frozenset({"success"})
# GitHub keeps a retired workflow's runs, so its last red one would stay the latest for good.
DEAD_WORKFLOW_STATES = frozenset({"deleted", "disabled_fork", "disabled_inactivity", "disabled_manually"})
# A drain that was off for a month queues each entry once, not once per missed day.
SCHEDULE_LOOKBACK_DAYS = 8
# A schedule event can never come round again once the pass time is past it.
EVENT_KEEP = timedelta(days=30)
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
EXCLUDED_LABELS = frozenset({"needs-owner", "needs-validation", "audit-meta"})
GH_TIMEOUT_SECONDS = 60

MARK_SCHEDULE = "schedule_pass"
MARK_CI = "ci_read"

_HHMM = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_REF = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)#([1-9][0-9]*)")


@dataclass
class Picked:
    """What the triggers decided this pass: rows to add, refs left out, and ledger changes."""
    adds: List[Dict[str, Any]] = field(default_factory=list)
    skips: List[Tuple[str, str]] = field(default_factory=list)
    lines: List[str] = field(default_factory=list)
    events: Dict[str, Dict[str, str]] = field(default_factory=dict)
    marks: Dict[str, str] = field(default_factory=dict)


# ---- pure decisions -------------------------------------------------------------

def _labels(issue: Dict[str, Any]) -> Set[str]:
    return {(label.get("name") or "").lower() for label in issue.get("labels") or []}


def _ref(issue: Dict[str, Any]) -> str:
    return f"{(issue.get('repository') or {}).get('name') or ''}#{issue.get('number')}"


def eligibility(issue: Dict[str, Any]) -> Optional[str]:
    """Why a label or schedule issue may not be queued (the `reason=` text); None when it may."""
    login = ((issue.get("author") or {}).get("login") or "").lower()
    if not login:
        return "author-unknown"
    if login != OWNER.lower():
        return "not-owner-authored"
    excluded = _labels(issue) & EXCLUDED_LABELS
    if excluded:
        return "label-" + sorted(excluded)[0]
    return None


def clean_title(title: str, fallback: str) -> str:
    """An issue title as one plan line: whitespace flattened, `fallback` when empty, plan-length capped."""
    return (re.sub(r"\s+", " ", title or "").strip() or fallback)[: chief_plan.MAX_TEXT]


def _add(issue: Dict[str, Any], trigger: str, kind: str, brief: str = "") -> Dict[str, Any]:
    add: Dict[str, Any] = {"ref": _ref(issue), "kind": kind, "model": None, "trigger": trigger,
                           "title": clean_title(issue.get("title") or "", trigger)}
    if brief:
        add["brief"] = brief
    return add


def _gate(issue: Dict[str, Any], event: str, taken: Set[str], seen: Set[str],
          no_ship: Set[str]) -> Optional[str]:
    """The shared checks of a label or schedule issue, cheapest first; None means queue it."""
    ref = _ref(issue)
    reason = eligibility(issue)
    if reason:
        return reason
    if ref.lower() in taken:
        return "in-plan"
    if event in seen:
        return "removed-from-plan"
    if ref.split("#")[0].lower() in no_ship:
        return "auto-ship-off"
    return None


def select_label(issues: Iterable[Dict[str, Any]], name: str, taken: Set[str], seen: Set[str],
                 no_ship: Set[str], picked: Picked, stamp: str) -> None:
    """Queue each open issue carrying the trigger label; event `label:<ref>`."""
    wanted = name.lower()
    for issue in issues:
        if wanted not in _labels(issue):
            continue
        ref = _ref(issue)
        event = f"label:{ref.lower()}"
        reason = _gate(issue, event, taken, seen, no_ship)
        if reason:
            picked.skips.append((ref, f"{reason} trigger=label"))
            continue
        picked.adds.append(_add(issue, "label", ISSUE_KIND))
        picked.events[event] = {"ref": ref, "at": stamp}
        taken.add(ref.lower())


def due_times(entry: Dict[str, str], since: datetime, now: datetime) -> List[datetime]:
    """Each local time `entry` fell due in `(since, now]`, oldest first, within the lookback."""
    match = _HHMM.fullmatch(entry.get("at") or "")
    every = (entry.get("every") or "").lower()
    if not match or (every != "daily" and every not in WEEKDAYS):
        raise ValueError(f"schedule entry {entry!r} needs every daily|mon..sun and at HH:MM")
    local_now = now.astimezone()
    start = max(since.astimezone().date(), local_now.date() - timedelta(days=SCHEDULE_LOOKBACK_DAYS))
    found = []
    day: date = start
    while day <= local_now.date():
        if every == "daily" or WEEKDAYS[day.weekday()] == every:
            moment = datetime(day.year, day.month, day.day, int(match.group(1)), int(match.group(2))).astimezone()
            if since < moment <= now:
                found.append(moment)
        day += timedelta(days=1)
    return found


def select_schedule(entries: Any, open_issues: Dict[str, Dict[str, Any]], unread_repos: Set[str],
                    since: Optional[datetime], now: datetime, taken: Set[str], seen: Set[str],
                    no_ship: Set[str], picked: Picked) -> None:
    """Queue each entry that fell due since the last schedule pass; event `schedule:<ref>:<local time>`.

    `since` None is the first pass with the switch on: it only records the time.
    """
    picked.marks[MARK_SCHEDULE] = iso_z(now)
    if since is None:
        picked.lines.append("DRAIN_TRIGGER_SCHEDULE=armed reason=first-pass")
        return
    if not isinstance(entries, list):
        picked.lines.append("DRAIN_TRIGGER_SCHEDULE=off reason=schedules-unreadable")
        return
    for entry in entries:
        ref = entry.get("ref") if isinstance(entry, dict) else None
        match = _REF.fullmatch(ref) if isinstance(ref, str) else None
        try:
            moments = due_times(entry, since, now) if match else None
        except ValueError:
            moments = None
        if moments is None:
            picked.skips.append((str(ref or "schedule"), "entry-unreadable trigger=schedule"))
            continue
        if not moments:
            continue
        events = [f"schedule:{ref.lower()}:{moment.strftime('%Y-%m-%dT%H:%M')}" for moment in moments]
        issue = open_issues.get(ref.lower())
        if issue is None:
            reason = "fetch-error" if match.group(1).lower() in unread_repos else "issue-not-open"
            picked.skips.append((ref, f"{reason} trigger=schedule"))
            continue
        fresh = [event for event in events if event not in seen]
        reason = _gate(issue, fresh[-1] if fresh else events[-1], taken, seen, no_ship)
        if reason:
            picked.skips.append((ref, f"{reason} trigger=schedule"))
            continue
        brief = entry.get("brief") if isinstance(entry.get("brief"), str) else ""
        picked.adds.append(_add(issue, "schedule", ISSUE_KIND, brief.strip()))
        for event in fresh:
            picked.events[event] = {"ref": _ref(issue), "at": picked.marks[MARK_SCHEDULE]}
        taken.add(ref.lower())


def red_streaks(runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per workflow whose latest finished run is red, the streak's first red run (newest-first input).

    A cancelled or skipped run neither ends nor starts a streak. A streak older than the
    runs read starts at the oldest red run read.
    """
    # Keyed by id too: a replacement workflow may reuse a retired one's name.
    by_workflow: Dict[Tuple[str, Optional[int]], List[Dict[str, Any]]] = {}
    for run in runs:
        if run.get("status") == "completed" and run.get("workflowName"):  # state-literal-exempt: GitHub's own run status
            by_workflow.setdefault((run["workflowName"], run.get("workflowDatabaseId")), []).append(run)
    streaks = []
    for (workflow, workflow_id), rows in by_workflow.items():
        first: Optional[Dict[str, Any]] = None
        for run in rows:
            conclusion = run.get("conclusion")
            if conclusion in GREEN_CONCLUSIONS:
                break
            if conclusion in RED_CONCLUSIONS:
                first = run
        if first is not None and rows and _latest_decided(rows) in RED_CONCLUSIONS:
            streaks.append({"workflow": workflow, "workflow_id": workflow_id, "run_id": first.get("databaseId"),
                            "url": first.get("url") or ""})
    return streaks


def _latest_decided(rows: List[Dict[str, Any]]) -> Optional[str]:
    for run in rows:
        if run.get("conclusion") in RED_CONCLUSIONS | GREEN_CONCLUSIONS:
            return run["conclusion"]
    return None


def red_issue_text(branch: str, streak: Dict[str, Any]) -> Tuple[str, str]:
    """`(title, body)` for the issue drain opens; public-safe: the workflow and GitHub's own run link."""
    title = f"{branch} is red: {streak['workflow']}"[:200]
    body = (f"The `{streak['workflow']}` workflow is red on `{branch}`.\n\n"
            f"First failing run of this streak: {streak['url'] or streak['run_id']}\n\n"
            "Opened by the chief's drain (red-CI trigger) so a lane can fix it. "
            "Close it once the workflow's next run on this branch passes.\n")
    return title, body


# ---- `gh` readers (tests replace them) ---------------------------------------------

def list_repo_branches() -> Dict[str, str]:
    """`{repo: default branch}` for the owner's live, non-dormant repos; raises on a failed read."""
    proc = git_run.run_gh(["repo", "list", OWNER, "--json", "name,defaultBranchRef", "--limit", "300",
                           "--no-archived"], timeout=GH_TIMEOUT_SECONDS)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "gh repo list failed").strip().splitlines()[0])
    dormant = set(fleet_repo_scan.ignored_repos())
    return {row["name"]: (row.get("defaultBranchRef") or {}).get("name") or ""
            for row in json.loads(proc.stdout) if row["name"] not in dormant}


def fetch_runs(repo: str, branch: str) -> List[Dict[str, Any]]:
    """The newest runs on `branch`, newest first; raises on a failed read."""
    proc = git_run.run_gh(["run", "list", "--repo", f"{OWNER}/{repo}", "--branch", branch, "--limit",
                           str(CI_RUN_LIMIT), "--json", "databaseId,workflowName,workflowDatabaseId,status,conclusion,url"],
                          timeout=GH_TIMEOUT_SECONDS)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "gh run list failed").strip().splitlines()[0])
    return json.loads(proc.stdout)


def fetch_workflow_state(repo: str, workflow_id: int) -> str:
    """GitHub's state for one workflow (`deleted` included); raises on a failed read.

    Read by id: `gh workflow list` leaves deleted workflows out, so absence there proves nothing.
    """
    proc = git_run.run_gh(["api", f"repos/{OWNER}/{repo}/actions/workflows/{workflow_id}"],
                          timeout=GH_TIMEOUT_SECONDS)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "gh api failed").strip().splitlines()[0])
    state = json.loads(proc.stdout).get("state")
    if not isinstance(state, str) or not state:
        raise RuntimeError("workflow reply has no state")
    return state


def open_red_issue(repo: str, branch: str, streak: Dict[str, Any]) -> Dict[str, Any]:
    """Open the red-CI issue under the drain's own `gh` login; returns it shaped as the issue fetch does.

    The label is created first when missing: `gh issue create --label` refuses an unknown one.
    """
    title, body = red_issue_text(branch, streak)
    git_run.run_gh(["label", "create", CI_RED_LABEL, "--repo", f"{OWNER}/{repo}", "--color", "B60205",
                    "--description", "A workflow on the default branch is red"], timeout=GH_TIMEOUT_SECONDS)
    proc = git_run.run_gh(["issue", "create", "--repo", f"{OWNER}/{repo}", "--title", title, "--body", body,
                           "--label", CI_RED_LABEL], timeout=GH_TIMEOUT_SECONDS)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "gh issue create failed").strip().splitlines()[0])
    url = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    number = url.rstrip("/").rsplit("/", 1)[-1]
    if not number.isdigit():
        raise RuntimeError(f"gh issue create gave no issue url ({url or 'empty'})")
    return {"number": int(number), "title": title, "repository": {"name": repo}}


# ---- the CI pass ----------------------------------------------------------------

def _inactive_reason(repo: str, streak: Dict[str, Any]) -> Optional[str]:
    """Why this streak's workflow may not open an issue; None only when GitHub says it is active."""
    if streak["workflow_id"] is None:
        return "workflow-state-unknown (run has no workflow id)"
    try:
        state = fetch_workflow_state(repo, streak["workflow_id"])
    except (RuntimeError, ValueError, OSError) as exc:
        return f"workflow-state-unknown ({exc})"
    if state == "active":  # state-literal-exempt: GitHub's own workflow state
        return None
    if state in DEAD_WORKFLOW_STATES:
        return f"workflow-{state}"
    return f"workflow-state-unknown (state {state})"


def _red_repos(open_issues: Dict[str, Dict[str, Any]], taken_kinds: Dict[str, str]) -> Set[str]:
    """Repos that already have an open `ci-red-main` issue or a red row in the plan, lowercased."""
    repos = {ref.split("#")[0] for ref, issue in open_issues.items() if CI_RED_LABEL in _labels(issue)}
    repos.update(ref.split("#")[0] for ref, kind in taken_kinds.items() if kind in ("ci-red", CI_RUN_KIND))
    return repos


def select_ci(open_issues: Dict[str, Dict[str, Any]], taken_kinds: Dict[str, str], seen: Set[str],
              no_ship: Set[str], last_read: Optional[datetime], now: datetime, dry_run: bool,
              picked: Picked, list_repos: Optional[Callable[[], Dict[str, str]]] = None,
              runs_of: Optional[Callable[[str, str], List[Dict[str, Any]]]] = None,
              open_issue: Optional[Callable[[str, str, Dict[str, Any]], Dict[str, Any]]] = None) -> None:
    """Open and queue one red-CI issue per new red streak, reading CI at most every `CI_READ_EVERY`.

    A repo whose runs cannot be read queues nothing and says so; it is never green.
    """
    if last_read is not None and now - last_read < CI_READ_EVERY:
        wait = int((CI_READ_EVERY - (now - last_read)).total_seconds())
        picked.lines.append(f"DRAIN_TRIGGER_CI=waiting reason=read-recently next_read_in={wait}s")
        return
    try:
        branches = (list_repos or list_repo_branches)()
    except (RuntimeError, ValueError, OSError, fleet_repo_scan.ProjectsTomlMissing) as exc:
        picked.lines.append(f"DRAIN_TRIGGER_CI=unknown reason=repos-unreadable ({exc})")
        return
    if not dry_run:
        picked.marks[MARK_CI] = iso_z(now)
    red = _red_repos(open_issues, taken_kinds)
    for repo, branch in sorted(branches.items()):
        if not branch:
            picked.skips.append((repo, "ci-unreadable (no default branch) trigger=ci"))
            continue
        try:
            streaks = red_streaks((runs_of or fetch_runs)(repo, branch))
        except (RuntimeError, ValueError, OSError) as exc:
            picked.skips.append((repo, f"ci-unreadable ({exc}) trigger=ci"))
            continue
        for streak in streaks:
            event = f"ci:{repo.lower()}:{streak['workflow']}:{streak['run_id']}"
            if event in seen:
                reason = "removed-from-plan"
            elif repo.lower() in red:
                reason = "red-main-open"
            elif repo.lower() in no_ship:
                reason = "auto-ship-off"
            else:
                reason = _inactive_reason(repo, streak)
            if reason:
                picked.skips.append((f"{repo}:{streak['workflow']}", f"{reason} trigger=ci"))
                continue
            if dry_run:
                picked.lines.append(f"DRAIN_WOULD_OPEN={repo} workflow={json.dumps(streak['workflow'])} "
                                    f"run={streak['run_id']}")
                red.add(repo.lower())
                continue
            try:
                issue = (open_issue or open_red_issue)(repo, branch, streak)
            except (RuntimeError, ValueError, OSError) as exc:
                picked.skips.append((repo, f"ci-issue-open-failed ({exc}) trigger=ci"))
                continue
            picked.lines.append(f"DRAIN_OPENED={_ref(issue)} workflow={json.dumps(streak['workflow'])} "
                                f"run={streak['run_id']}")
            picked.adds.append(_add(issue, "ci", CI_RUN_KIND))
            picked.events[event] = {"ref": _ref(issue), "at": iso_z(now)}
            red.add(repo.lower())


# ---- the entry point -------------------------------------------------------------

def _mark(marks: Dict[str, Any], key: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(marks[key]).replace("Z", "+00:00"))
    except (KeyError, ValueError, TypeError):
        return None


def collect(settings: Any, issues: List[Dict[str, Any]], unread_repos: Set[str],
            taken_kinds: Dict[str, str], ledger_doc: Dict[str, Any], no_ship: Set[str],
            now: datetime, dry_run: bool) -> Picked:
    """Run every switched-on trigger once. `taken_kinds` maps each lowercased ref already in the
    plan or added this pass to its ledger kind (empty when drain never queued it)."""
    picked = Picked()
    reply = {"settings": settings} if isinstance(settings, dict) else None
    seen = set(ledger_doc.get("events") or {})
    marks = ledger_doc.get("marks") or {}
    taken = set(taken_kinds)
    open_issues = {_ref(issue).lower(): issue for issue in issues}
    stamp = iso_z(now)
    for name, key in SWITCHES:
        off = switches.settings_switch(reply, key, f"DRAIN_TRIGGER_{name.upper()}")
        if off is not None:
            if not off.endswith("reason=switch-off"):
                picked.lines.append(off)
            continue
        if name == "label":
            label = settings.get("trigger_label_name")
            if not isinstance(label, str) or not label.strip():
                picked.lines.append("DRAIN_TRIGGER_LABEL=off reason=label-name-unreadable")
                continue
            select_label(issues, label.strip(), taken, seen, no_ship, picked, stamp)
        elif name == "ci":
            select_ci(open_issues, taken_kinds, seen, no_ship, _mark(marks, MARK_CI), now, dry_run, picked)
        else:
            select_schedule(settings.get("trigger_schedules"), open_issues, unread_repos,
                            _mark(marks, MARK_SCHEDULE), now, taken, seen, no_ship, picked)
    return picked


def merge_events(events: Dict[str, Any], new: Dict[str, Dict[str, str]], now: datetime) -> Dict[str, Any]:
    """`events` plus `new`, without schedule events past `EVENT_KEEP` (their time can never recur)."""
    cutoff = now - EVENT_KEEP
    kept = {}
    for event, row in {**events, **new}.items():
        at = _mark(row if isinstance(row, dict) else {}, "at")
        if event.startswith("schedule:") and at is not None and at < cutoff:
            continue
        kept[event] = row
    return kept
