"""`chief_ops.py drain`: queue unattended audit issues, then fill free worker slots.

The chief runs this at the end of every turn, beside `wake`. It does the
mechanical half of "drain the backlog that can run unattended" and leaves the
judgment (verifying each merge, closing each lane) with the chief:

1. **Switch.** `auto_drain` from `/api/board/chief/settings`. Only a literal
   `true` is on. Off, missing or unreadable prints `DRAIN=off reason=...`
   and nothing else happens.
2. **Intake.** An open issue joins the plan queue in one of two ways. An audit
   issue: its body starts with an `<!-- audit-managed: kind=<kind> -->` marker
   (not `cleanup-deferred`) and it still lists an unchecked `- [ ]` finding. A
   red-main issue: it carries the `ci-red-main` label (kind `ci-red`, opened by
   the nightly Mac results job when a repo's nightly gate is red; no marker, no
   findings list needed). Both need no owner, validation or ledger label, not
   already in the plan, never added by drain before, and a repo that is not
   `auto_ship = false` in `hooks/projects.toml`. Red-main rows are queued ahead
   of the audit rows drain queued earlier (a red `main` outranks a cleanup
   finding) and get their own brief (`drain_run_ci_red.md`): read the failing
   run, fix the cause in the repo, stop and comment when it is in
   project-scaffolding's workflow, never re-run a workflow.
   Then the queue triggers (`triggers.py`: a label, a red default-branch workflow,
   a schedule), each behind its own switch. They only add rows, which carry
   `trigger`, and they record each event in the ledger's `events` mapping.
   Last, a row parked `blocked-by <ref>` whose blocker is merged in the plan or closed
   goes back to `queued` (`DRAIN_UNBLOCKED=`, one journal line); unreadable stays parked.
3. **Dispatch.** Queued rows are dispatched top-down through `cmd_dispatch`, with
   every one of its refusals, skipping a busy repo. A row that carries its own
   `brief` file is briefed with it, whoever queued the row; a row drain added
   with none gets the generic per-kind brief. Each dispatch prints
   `DRAIN_BRIEF=<path> source=row|generic`. A hand-queued row is dispatched
   only when it carries its own `brief` file, every `after` condition holds,
   its repo has no live session and its issue is open without an owner,
   validation or ledger label; each hand row left out prints why. A pass
   dispatches at most the free slots it measured at its start (a fresh spawn is
   not on the board for a while, so dispatch's own live count would read one
   lane too few). A repo another dispatch path is starting a lane in is skipped
   (`reason=repo-dispatch-in-flight`, `repo_hold.py`) and the rows behind it still
   dispatch; any other refusal or an unconfirmed dispatch ends the drain for
   this turn. A Claude row whose repo folder Claude Code has not trusted, or a Neon row whose folder
   Antigravity has not, is left out before that, as `reason=folder-not-trusted`
   (`folder-trust-unknown` when the config cannot say), so the rows behind it still
   dispatch (`folder_trust.py`).
   A row the admission queue holds back (`admission.py`: heavy work past the heavy limit, or any
   lane past three live ones on a busy machine) prints `DRAIN_SKIPPED=<ref> reason=admission
   (<why>)` and the rows behind it still dispatch. Each row carries its `weight` to dispatch.

Drain's ledger (`chief-drain.json` in the hooks state dir) lists every ref it
ever queued. That is how it tells its own rows from hand-queued ones (which
only get the extra checks above), and how a row the chief removed stays
removed: the ref is in the ledger but no longer in the plan.

Every action prints one line (`DRAIN_ADDED=`, `DRAIN_OPENED=`, `DRAIN_DISPATCHED=`,
`DRAIN_BRIEF=`, `DRAIN_SKIPPED=<ref> reason=`, `DRAIN_STOPPED=<ref> reason=`), then the
summary `DRAIN=done added=N dispatched=M`. `--dry-run` prints `DRAIN_WOULD_*`
lines and writes nothing: no plan, no ledger, no brief, no dispatch.

**Stale lanes.** After the board read, each plan lane no live session backs prints
`PLAN_LANE_STALE=<repo> session=<sid|none>` (`lane_rows.stale_lines`); an unreadable board
prints `PLAN_LANE_STALE=unknown reason=board-unreadable` and ends the drain with
`DRAIN=unknown`, never a clean list.

**Worker cap 0** (ad-hoc mode) queues and dispatches nothing: only the stale-lane lines
print, then `DRAIN=cap-zero`, never a `SLOTS_IDLE=` line, and `slots-idle` answers
`SLOTS_IDLE=0` before it reads a recorded result or the Board. A `worker_cap` that is not
a whole number is `unknown`, never 0.

**Idle slots.** When worker slots are still free after the last dispatch, the
summary is followed by `SLOTS_IDLE=<n> reason=<no-eligible-rows|all-after-unmet|
dispatch-stopped>` (plus `no_lane_blocked=<repos>` for rows only a live lane holds
back); an unreadable cap prints `SLOTS_IDLE=unknown`, and a full cap prints
nothing. A real run records the line, and `slots-idle` (the chief's Stop hook)
reads it back while it is under two minutes old, else counts the slots itself,
asking the admission queue what `dispatch` would.

**Unread session list.** A Board that answers without reading the session-host shows no live card.
That is `unknown`, never a count: drain starts nothing and prints `DRAIN=unknown
reason=sessions-unread (<why>)` with `SLOTS_IDLE=unknown` (a dry run: `free_slots=unknown`),
`slots-idle` prints the same unknown line, and no lane is called stale
(`PLAN_LANE_STALE=unknown reason=sessions-unread`).

**Stale Board copy.** Past its poll deadline the launcher answers with its last good board, which can
miss a lane just started. Drain reads a stale copy once more asking for a fresh build
(`launcher.read_board_for_start`, the same read `dispatch` makes); a copy still stale is `unknown`
like an unread list: `DRAIN=unknown reason=sessions-stale (copy <n>s old)` with the same
`SLOTS_IDLE=unknown` line, never a slot count. `slots-idle` makes one plain read within the Stop
hook's budget and prints that unknown line for a stale copy, never `SLOTS_IDLE=<n>`.

**Ask when a lane is free.** The launcher's `chief_ask_when_lane_free` setting (default off) says
whether the chief may ask the owner what to fill idle slots with. Unless it is a literal `true`
(off or missing), idle slots with nothing queued that could start (`no-eligible-rows`,
`all-after-unmet`) read `SLOTS_IDLE=off reason=ask-off` in `drain` and `slots-idle`, so the Stop hook
lets the turn end. Idle slots a queued row could still fill (`dispatchable-rows`, `dispatch-stopped`),
`unknown` and `0` are unchanged: agreed work keeps draining, and an unreadable settings reply changes
nothing.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import logging
import re
import time
import urllib.error
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

import chief_managed
import chief_plan
import gh_issue_fetch
from audit_ledger.records import marker_kind
from fleet_core import fleet_repo_scan
from fleet_core.hooks_state import state_dir
from fleet_core.state_rows import iso_z, state_lock, utc_now, write_rows

from . import (
    admission,
    brief_rules,
    digest,
    dispatch,
    folder_trust,
    journal,
    lane_rows,
    launcher,
    rails,
    repo_hold,
    slots_dismiss,
    switches,
    triggers,
)
from .timings import SETTINGS_PATH

logger = logging.getLogger(__name__)

LEDGER_FILENAME = "chief-drain.json"
# The last real drain's idle-slot line; the Stop hook reads it through `slots-idle` while it is this fresh.
LAST_FILENAME = "chief-drain-last.json"
LAST_FRESH_SECONDS = 120
IDLE_ASK_ID = slots_dismiss.ASK_ID
# Idle-slot reasons with no queued row left to start: the only step left is asking the owner.
NOTHING_TO_START = frozenset({"no-eligible-rows", "all-after-unmet"})
_IDLE_COUNT = re.compile(r"^SLOTS_IDLE=(\d+) reason=(\S+)")
BRIEF_DIRNAME = "chief-drain-briefs"
BRIEF_TEMPLATE = Path(__file__).with_name("drain_brief.md")
# What a lane is told to do, per kind: the shared preamble above wraps one of these.
RUN_TEMPLATES = {
    "ci-red": Path(__file__).with_name("drain_run_ci_red.md"),
    triggers.CI_RUN_KIND: Path(__file__).with_name("drain_run_ci_run.md"),
    triggers.ISSUE_KIND: Path(__file__).with_name("drain_run_issue.md"),
}
RUN_TEMPLATE_DEFAULT = Path(__file__).with_name("drain_run_audit.md")

# A repo's red nightly gate: the Mac results job opens or comments this issue, which has no audit marker.
CI_RED_LABEL = "ci-red-main"
CI_RED_KIND = "ci-red"
# A red `main` outranks a cleanup finding: these kinds are queued ahead of drain's audit rows.
RED_KINDS = frozenset({CI_RED_KIND, triggers.CI_RUN_KIND})

# Lane model per audit kind, by docs/model-tiers.md difficulty; unlisted kinds are easy tier.
KIND_MODELS = {
    "design-drift": "sonnet",
    "design-review": "sonnet",
    "stale": "sonnet",
    "documentation": "sonnet",
    "perf-review": "opus",
    "prompt-drift": "opus",
}
DEFAULT_MODEL = "sonnet"

SWITCH_KEY = "auto_drain"
# Skip reasons of a row held back while the rows behind it still dispatch.
ADMISSION_REASON = "admission"
IN_FLIGHT_REASON = "repo-dispatch-in-flight"

# A deferral record, not a findings list: nothing in it is for a lane to fix.
EXCLUDED_KINDS = frozenset({"cleanup-deferred"})
# Owner-gated work, and the /codebase-audit ledger, which is not actionable.
EXCLUDED_LABELS = frozenset({"needs-owner", "needs-validation", "audit-meta"})

_DISPATCHED = re.compile(r"^DISPATCHED session=(\S+)", re.MULTILINE)
# An open finding is an unchecked task-list item. A standing ledger with none (a perf-review
# issue whose Fixes section reads "_Nothing over budget._") has no work for a lane.
_OPEN_FINDING = re.compile(r"^[ \t]*[-*][ \t]+\[ \][ \t]", re.MULTILINE)


# ---- pure decisions -----------------------------------------------------------

def no_ship_repos(tables: Dict[str, dict]) -> Set[str]:
    """Repos whose merge publishes (`auto_ship = false`), lowercased."""
    return {name.lower() for name, table in tables.items() if table.get("auto_ship") is False}


def plan_refs(doc: Dict[str, Any]) -> Set[str]:
    """Every `<repo>#<N>` the plan names, in its queue or as a lane's item."""
    refs = {f"{row['repo']}{row['ref']}" for row in doc["queue"]}
    refs.update(f"{lane['repo']}{lane['item']}" for lane in doc["lanes"] if lane.get("item"))
    return {ref.lower() for ref in refs}


def select_intake(
    issues: List[Dict[str, Any]],
    doc: Dict[str, Any],
    ledger_refs: Set[str],
    no_ship: Set[str],
) -> Tuple[List[Dict[str, str]], List[Tuple[str, str]]]:
    """`(adds, skips)`: the issues to queue, and each one left out with why.

    An issue is drain's business when its body starts with an audit marker or it carries the
    `ci-red-main` label (kind `ci-red`, which has no findings list to check). Any other issue is
    never reported. Adds come out red-main first: a red `main` outranks a cleanup finding.
    """
    in_plan = plan_refs(doc)
    known = {ref.lower() for ref in ledger_refs}
    adds: List[Dict[str, str]] = []
    skips: List[Tuple[str, str]] = []
    for issue in issues:
        labels = {(label.get("name") or "").lower() for label in issue.get("labels") or []}
        kind = CI_RED_KIND if CI_RED_LABEL in labels else marker_kind(issue.get("body") or "")
        if kind is None:
            continue
        repo = (issue.get("repository") or {}).get("name") or ""
        ref = f"{repo}#{issue.get('number')}"
        if kind in EXCLUDED_KINDS:
            reason = f"kind-{kind}"
        elif labels & EXCLUDED_LABELS:
            reason = "label-" + sorted(labels & EXCLUDED_LABELS)[0]
        elif kind != CI_RED_KIND and not _OPEN_FINDING.search(issue.get("body") or ""):
            reason = "no-open-findings"
        elif ref.lower() in in_plan:
            reason = "in-plan"
        elif ref.lower() in known:
            reason = "removed-from-plan"
        elif repo.lower() in no_ship:
            reason = "auto-ship-off"
        else:
            adds.append({"ref": ref, "kind": kind, "model": KIND_MODELS.get(kind, DEFAULT_MODEL),
                         "title": triggers.clean_title(issue.get("title") or "", kind)})
            continue
        skips.append((ref, reason))
    adds.sort(key=lambda add: add["kind"] != CI_RED_KIND)  # stable: each group keeps fetch order
    return adds, skips


def _first_audit_row(doc: Dict[str, Any], ledger: Dict[str, Any]) -> Optional[int]:
    """1-based queue position of the first queued row drain added for an audit kind; None when there is none."""
    for index, row in enumerate(doc["queue"], start=1):
        kind = (ledger.get(f"{row['repo']}{row['ref']}") or {}).get("kind")
        if row["status"] == chief_plan.QueueStatus.QUEUED and kind and kind not in RED_KINDS:
            return index
    return None


def apply_adds(doc: Dict[str, Any], adds: List[Dict[str, Any]], ledger: Optional[Dict[str, Any]] = None) -> None:
    """Queue each add. A red row (red-main or red CI) goes ahead of the audit rows drain queued
    earlier, after any red row already there; every other add goes to the end. `ledger` is drain's
    own refs. A ref already in the plan is skipped: the plan may have changed since intake read it."""
    for add in adds:
        if add["ref"].lower() in plan_refs(doc):
            continue
        at = _first_audit_row(doc, ledger or {}) if add["kind"] in RED_KINDS else None
        weight = admission.default_weight(chief_plan.split_ref(add["ref"])[0], None, (add["kind"],))
        chief_plan.add_item(doc, add["ref"], add["title"], model=add["model"], note=f"auto-drain {add['kind']}",
                            at=at, brief=add.get("brief"), trigger=add.get("trigger"), weight=weight)


def queued_rows(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every `queued` row in plan order; parked, merged, waiting and in-flight rows are never drain's."""
    return [row for row in doc["queue"] if row["status"] == chief_plan.QueueStatus.QUEUED]


def _issue_closed(doc: Dict[str, Any], repo: str, local: str) -> Tuple[bool, str]:
    """`(closed, detail)`: the plan says merged, else GitHub says closed; unreadable is not closed."""
    for row in doc["queue"]:
        if (row["repo"].lower() == repo.lower() and row["ref"] == local
                and row["status"] == chief_plan.QueueStatus.MERGED):
            return True, ""
    state = launcher.fetch_issue_state(repo, int(local[1:]))
    if state.get("error"):
        return False, "unreadable"
    return str(state.get("state") or "").upper() == "CLOSED", ""


def unblocked_rows(doc: Dict[str, Any]) -> List[Tuple[str, str]]:
    """`(ref, blocker)` for each parked `blocked-by` row whose blocker is merged or closed; an unreadable
    blocker is not closed. One `gh` read per row, so callers run it before taking the plan lock."""
    return [pair for pair in chief_plan.blocked_rows(doc)
            if _issue_closed(doc, *chief_plan.split_ref(pair[1]))[0]]


def _unblock(args: argparse.Namespace, plan_path: Path, doc: Dict[str, Any]) -> Dict[str, Any]:
    """Re-queue each row `unblocked_rows` names, journalling each one; the plan as it now stands."""
    ready = unblocked_rows(doc)
    if args.dry_run or not ready:
        for ref, blocker in chief_plan.requeue_unblocked(doc, ready):  # in memory: the preview sees them
            print(f"DRAIN_WOULD_UNBLOCK={ref} blocker={blocker}")
        return doc
    done: List[Tuple[str, str]] = []
    doc = chief_plan.update(plan_path, lambda d: done.extend(chief_plan.requeue_unblocked(d, ready)))
    for ref, blocker in done:
        print(f"DRAIN_UNBLOCKED={ref} blocker={blocker}")
        journal.log_transition(journal.journal_for_plan(plan_path), "note",
                               f"unblocked: {ref} (blocker {blocker} closed)", ref, actor=getattr(args, "actor", None))
    return doc


def _unmet_iter(after: str, doc: Dict[str, Any], busy: Set[str]) -> Iterator[str]:
    """Each `after` condition that does not hold, as `<token> (<why>)`, in order and lazily."""
    for token in after.split():
        if token.startswith("no-lane:"):
            if token[len("no-lane:"):].lower() in busy:
                yield f"{token} (lane live)"
            continue
        repo, local = chief_plan.split_ref(token)
        closed, detail = _issue_closed(doc, repo, local)
        if not closed:
            yield f"{token} ({detail or 'not merged'})"


def unmet_after(after: str, doc: Dict[str, Any], busy: Set[str]) -> Optional[str]:
    """The first `after` condition that does not hold, as `<token> (<why>)`; None when all do."""
    return next(_unmet_iter(after, doc, busy), None)


def no_lane_blockers(after: str, doc: Dict[str, Any], busy: Set[str]) -> Set[str]:
    """The repos whose live lane holds a row back, when that is all holding it back; else empty."""
    unmet = list(_unmet_iter(after, doc, busy))
    if not unmet or not all(item.startswith("no-lane:") for item in unmet):
        return set()
    return {item.split(" ", 1)[0][len("no-lane:"):].lower() for item in unmet}


def _brief_unreadable(path: str) -> Optional[str]:
    """The `reason=` text when the brief file cannot be loaded for dispatch; None when it can."""
    try:
        dispatch.load_dispatch_brief(path)
    except ValueError as exc:
        return f"brief-unreadable ({exc})"
    return None


def hand_row_skip(row: Dict[str, Any], doc: Dict[str, Any], busy: Set[str]) -> Optional[str]:
    """Why a hand-queued row is not dispatched this turn (the `reason=` text); None means eligible.

    Cheapest checks first: a row with no brief never costs a `gh` read. A read that
    cannot say is its own reason, never a pass.
    """
    if not row.get("brief"):
        return "no-brief"
    unreadable = _brief_unreadable(row["brief"])
    if unreadable:
        return unreadable
    unmet = unmet_after(row["after"], doc, busy) if row.get("after") else None
    if unmet is not None:
        return f"after-unmet ({unmet})"
    if row["repo"].lower() in busy:
        return "repo-busy"
    return live_state_skip(row)


def live_state_skip(row: Dict[str, Any]) -> Optional[str]:
    """Why the issue's live GitHub state rules the row out (the `reason=` text); None means open and eligible.

    One `gh` read, so callers run it after the cheap checks. A read that cannot say is
    `state-unknown`, never a pass.
    """
    state = launcher.fetch_issue_state(row["repo"], int(row["ref"][1:]))
    if state.get("error"):
        return "state-unknown"
    if str(state.get("state") or "").upper() == "CLOSED":
        return "issue-closed"
    labels = {(label.get("name") or "").lower() for label in state.get("labels") or []}
    if labels & EXCLUDED_LABELS:
        return "label-" + sorted(labels & EXCLUDED_LABELS)[0]
    return None


def row_skip(row: Dict[str, Any], doc: Dict[str, Any], known: Set[str], busy: Set[str]) -> Optional[str]:
    """Why a queued row is not dispatched this turn; None means eligible.

    `known` is drain's own refs (lowercased): those need a free repo, a readable brief and an open issue,
    hand rows all of `hand_row_skip`. A drain row's issue can close after intake (the overnight cleanup
    run closes audit issues), so its live state is re-read before dispatch. A brief the chief set on a
    drain-owned row must be readable too: dispatch uses it in place of the generic one, and falling back
    to the generic brief would reverse the chief's scope.
    """
    untrusted = folder_trust.drain_skip_reason(row["repo"], row.get("model"))
    if untrusted is not None:
        return untrusted
    if f"{row['repo']}{row['ref']}".lower() in known:
        if row["repo"].lower() in busy:
            return "repo-busy"
        unreadable = _brief_unreadable(row["brief"]) if row.get("brief") else None
        return unreadable or live_state_skip(row)
    return hand_row_skip(row, doc, busy)


def note_skip(reason: str, row: Dict[str, Any], doc: Dict[str, Any], busy: Set[str],
              reasons: List[str], blockers: Set[str]) -> None:
    """Collect a skipped row's reason, and the repos whose live lane alone holds it back."""
    reasons.append(reason)
    if reason.startswith("after-unmet (no-lane:"):
        blockers.update(no_lane_blockers(row["after"], doc, busy))


def idle_line(free: Optional[int], reasons: List[str], blockers: Set[str],
              stopped: bool = False, dispatchable: bool = False) -> Optional[str]:
    """The `SLOTS_IDLE=` line for `free` slots nothing filled; None when no slot is idle.

    `free` None is an unreadable cap or occupancy: its own state, never silence. `reasons` holds
    every skipped row's `reason=` text. Slots the admission queue held a row back from are not
    idle: the queue is working, so they read `SLOTS_IDLE=0 reason=admission-wait held=<n>`, unless a
    hold rests on a reading that failed, which is `unknown`. A `dispatchable` row outranks any hold.
    """
    if free is None:
        return "SLOTS_IDLE=unknown reason=cap-unreadable"
    if free <= 0:
        return None
    held = [] if stopped or dispatchable else [item for item in reasons if item.startswith(ADMISSION_REASON)]
    if any(admission.is_unreadable(item) for item in held):
        return "SLOTS_IDLE=unknown reason=admission-unreadable"
    if held:
        return f"SLOTS_IDLE=0 reason=admission-wait held={free}"
    if stopped:
        reason = "dispatch-stopped"
    elif dispatchable:
        reason = "dispatchable-rows"
    elif reasons and all(item.startswith("after-unmet") for item in reasons):
        reason = "all-after-unmet"
    else:
        reason = "no-eligible-rows"
    suffix = f" no_lane_blocked={','.join(sorted(blockers))}" if blockers else ""
    return f"SLOTS_IDLE={free} reason={reason}{suffix}"


def ask_gate(line: Optional[str], reply: Any) -> Optional[str]:
    """`line` with idle slots nothing could fill read as `SLOTS_IDLE=off reason=ask-off` unless the
    owner switched on asking; any other line, and a settings reply that cannot say, pass through."""
    match = _IDLE_COUNT.match(line or "")
    if (match is None or int(match.group(1)) == 0 or match.group(2) not in NOTHING_TO_START
            or switches.ask_when_lane_free(reply) is not False):
        return line
    return "SLOTS_IDLE=off reason=ask-off"


def record_lane(doc: Dict[str, Any], repo: str, local_ref: str, sid: str, model: Optional[str]) -> None:
    """The lane exactly as `plan lane <repo> building --item #N --session <sid>` writes it."""
    chief_plan.set_lane(doc, repo, "building", item=local_ref, session=sid, model=model)
    chief_plan.set_item(doc, f"{repo}{local_ref}", status=chief_plan.QueueStatus.BUILDING)


def _start_lane(args: argparse.Namespace, plan_path: Path, row: Dict[str, Any], sid: str) -> Dict[str, Any]:
    """Record a dispatched lane in the plan and journal it; the updated plan."""
    doc = chief_plan.update(plan_path, lambda d: record_lane(d, row["repo"], row["ref"], sid, row.get("model")))
    ref = f"{row['repo']}{row['ref']}"
    # The Board's journal card is where a person sees a lane that started without them.
    journal.log_transition(journal.journal_for_plan(plan_path), "dispatched", f"lane started on {ref}",
                           ref, actor=getattr(args, "actor", None))
    return doc


# ---- state ----------------------------------------------------------------------

def ledger_file() -> Path:
    return state_dir() / LEDGER_FILENAME


def load_ledger_doc(path: Path) -> Dict[str, Any]:
    """The whole ledger: `refs` (`{ref: {kind, added_at}}`), plus the triggers' `events`
    (`{event id: {ref, at}}`) and `marks` (`{name: iso time}`). A missing file is empty; an
    unparseable one, or one whose mappings are not mappings, raises ValueError."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "refs": {}, "events": {}, "marks": {}}
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path.name} unreadable: {exc}") from exc
    refs = doc.get("refs") if isinstance(doc, dict) else None
    if not isinstance(refs, dict):
        raise ValueError(f"{path.name} has no refs mapping")
    for key in ("events", "marks"):
        if not isinstance(doc.setdefault(key, {}), dict):
            raise ValueError(f"{path.name} has a {key} entry that is not a mapping")
    return doc


def load_ledger(path: Path) -> Dict[str, Any]:
    """`{ref: {kind, added_at}}`; a missing file is empty, an unparseable one raises ValueError."""
    return load_ledger_doc(path)["refs"]


def last_file() -> Path:
    return state_dir() / LAST_FILENAME


def record_last(line: str) -> None:
    """Keep the last real drain's idle-slot line for the Stop hook; a failed write only costs a re-check."""
    path = last_file()
    try:
        with state_lock(path):
            write_rows(path, {"at": time.time(), "line": line})
    except OSError as exc:
        logger.warning("⚠️ chief drain: could not record %s (%s); the Stop hook re-checks live", LAST_FILENAME, exc)


def read_last(now: float) -> Optional[str]:
    """The recorded idle-slot line when it is under `LAST_FRESH_SECONDS` old; else None."""
    try:
        doc = json.loads(last_file().read_text(encoding="utf-8"))
        age = now - float(doc["at"])
        line = doc["line"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return line if isinstance(line, str) and line.startswith("SLOTS_IDLE=") and 0 <= age < LAST_FRESH_SECONDS else None


def remember(path: Path, adds: List[Dict[str, Any]], events: Optional[Dict[str, Dict[str, str]]] = None,
             marks: Optional[Dict[str, str]] = None) -> None:
    """Record the refs drain queued, the trigger events it consumed and the triggers' pass times."""
    now = utc_now()
    with state_lock(path):
        doc = load_ledger_doc(path)
        stamp = iso_z(now)
        for add in adds:
            doc["refs"][add["ref"]] = {"kind": add["kind"], "added_at": stamp}
        write_rows(path, {"version": 1, "refs": doc["refs"],
                          "events": triggers.merge_events(doc["events"], events or {}, now),
                          "marks": {**doc["marks"], **(marks or {})}})


def write_brief(ref: str, kind: str) -> Path:
    run = RUN_TEMPLATES.get(kind, RUN_TEMPLATE_DEFAULT).read_text(encoding="utf-8")
    template = brief_rules.render(BRIEF_TEMPLATE.read_text(encoding="utf-8"))
    text = template.replace("__RUN__", run).replace("__REF__", ref).replace("__KIND__", kind)
    path = state_dir() / BRIEF_DIRNAME / (ref.replace("#", "-") + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def fetch_open_issues() -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]]]:
    """Open issues fleet-wide minus dormant repos, as `gh_issue_fetch fetch` reads them. Tests replace it."""
    repos, _ = gh_issue_fetch.split_dormant(gh_issue_fetch.list_owner_repos(), fleet_repo_scan.ignored_repos())
    return gh_issue_fetch.aggregate(repos, lambda repo: gh_issue_fetch.fetch_repo_issues(repo, None))


# ---- the command -------------------------------------------------------------

def _dispatch_one(args: argparse.Namespace, row: Dict[str, Any], brief_file: str) -> Tuple[Optional[str], str]:
    """`(sid, output)` from one guard-railed `cmd_dispatch`; `sid` None means it did not dispatch."""
    ns = argparse.Namespace(
        repo=row["repo"], number=int(row["ref"][1:]), mode="start", model=row.get("model"),
        effort=None, brief_file=brief_file, yolo_confirmed=False, owner_asked=False,
        allow_during_fleet_job=False, base_url=args.base_url, weight=row.get("weight"),
    )
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = dispatch.cmd_dispatch(ns)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return None, buf.getvalue() + f"DISPATCH=failed reason={exc}\n"
    match = _DISPATCHED.search(buf.getvalue())
    # rc 0 with no session id means the launcher spawned something this call cannot name.
    sid = match.group(1) if rc == 0 and match and match.group(1) != "None" else None
    if rc == 0 and sid is None:
        return None, buf.getvalue() + "DISPATCH=unconfirmed reason=no-session-id\n"
    return sid, buf.getvalue()


def _held_back(output: str) -> Optional[str]:
    """The skip reason of a dispatch that held its row back but leaves the rows behind it free to
    start; None for a refusal that ends the drain. Another dispatch path starting a lane in the repo
    skips only that repo; an admission wait skips only that row, so a lighter one may still start."""
    if repo_hold.SKIP_LINE in output:
        return IN_FLIGHT_REASON
    wait = admission.wait_reason(output)
    return None if wait is None else f"{ADMISSION_REASON} ({wait})"


def _busy_repos(columns: Dict[str, Any]) -> Set[str]:
    """Repos a live lane holds, counting a managed lane against its dispatched repo. An unreadable
    managed-state file degrades to folder-only here; `dispatch` refuses on it with its own reason."""
    managed, _ = chief_managed.read_marks()
    return set(rails.repo_occupancy(columns, exclude_sid=rails.caller_session_id(), managed=managed))


def _free_slots(args: argparse.Namespace, columns: Dict[str, Any], reply: Dict[str, Any]) -> Optional[int]:
    cap, managed, scope_error = dispatch._worker_cap_inputs(reply.get("settings") or {})
    if scope_error:
        return None
    alive = rails.alive_worker_count(columns, exclude_sid=rails.caller_session_id(), managed_sids=managed)
    return max(cap - alive, 0)


def _taken_kinds(doc: Dict[str, Any], ledger: Dict[str, Any], adds: List[Dict[str, Any]]) -> Dict[str, str]:
    """Each lowercased ref in the plan or added this pass, mapped to the kind drain queued it as ('' if hand-queued)."""
    kinds = {ref.lower(): str(row.get("kind") or "") for ref, row in ledger.items() if isinstance(row, dict)}
    taken = {ref: kinds.get(ref, "") for ref in plan_refs(doc)}
    taken.update({add["ref"].lower(): add["kind"] for add in adds})
    return taken


def _intake(args: argparse.Namespace, plan_path: Path, ledger_path: Path,
            fetch: Callable[[], Tuple[List[Dict[str, Any]], List[Tuple[str, str]]]],
            settings: Any = None) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """Queue the eligible audit issues, then whatever the switched-on triggers pick, then re-queue the
    parked rows whose blocker closed; returns `(plan, ledger, adds)` as they now stand."""
    no_ship = no_ship_repos(fleet_repo_scan.fleet_repo_tables())
    issues, errors = fetch()
    for repo, reason in errors:
        print(f"DRAIN_SKIPPED={repo} reason=fetch-error ({reason.splitlines()[0] if reason else '?'})")
    doc = chief_plan.load(plan_path)
    ledger_doc = load_ledger_doc(ledger_path)
    ledger = ledger_doc["refs"]
    adds, skips = select_intake(issues, doc, set(ledger), no_ship)
    # Slow work (the CI read, opening a red-CI issue) runs here, before any lock is taken.
    picked = triggers.collect(settings, issues, {repo.lower() for repo, _ in errors},
                              _taken_kinds(doc, ledger, adds), ledger_doc, no_ship, utc_now(), args.dry_run)
    adds += picked.adds
    for line in picked.lines:
        print(line)
    for ref, reason in skips + picked.skips:
        print(f"DRAIN_SKIPPED={ref} reason={reason}")
    verb = "DRAIN_WOULD_ADD" if args.dry_run else "DRAIN_ADDED"
    for add in adds:
        trigger = f" trigger={add['trigger']}" if add.get("trigger") else ""
        print(f"{verb}={add['ref']} kind={add['kind']} model={add['model'] or 'default'}{trigger}")
    if args.dry_run:
        apply_adds(doc, adds, ledger)  # in memory only, so the dispatch preview sees the new rows
    elif adds or picked.events or picked.marks:
        # Plan first: a ledger entry without its plan row would read as "removed" forever.
        if adds:
            doc = chief_plan.update(plan_path, lambda d: apply_adds(d, adds, ledger))
        remember(ledger_path, adds, picked.events, picked.marks)
    doc = _unblock(args, plan_path, doc)
    ledger = {**ledger, **{add["ref"]: {"kind": add["kind"]} for add in adds}}
    return doc, ledger, adds


def _cap_is_zero(reply: Dict[str, Any]) -> bool:
    return rails.read_worker_cap((reply.get("settings") or {}).get("worker_cap")) == 0


def _stale_lane_lines(doc: Dict[str, Any], board: Optional[Dict[str, Any]]) -> List[str]:
    """`lane_rows.stale_lines` for a Board answer; None is an unreadable Board. An unread session
    list is `unknown` too: its empty columns would call every lane stale."""
    if board is not None and digest.source_unavailable(board, "live_sessions") is not None:
        return ["PLAN_LANE_STALE=unknown reason=sessions-unread"]
    columns = None if board is None else board.get("columns") or {}
    managed = None if columns is None else chief_managed.read_marks()[0]
    return lane_rows.stale_lines(doc, columns, managed)


def _board_unknown(board: Dict[str, Any]) -> Optional[str]:
    """`<reason> (<why>)` when this board cannot count lanes: its session list unread, or a copy not
    known to be fresh, which can miss a lane just started. None when it can."""
    unread = digest.source_unavailable(board, "live_sessions")
    if unread is not None:
        return f"sessions-unread ({unread})"
    if rails.stale_board_refusal(board) is None:
        return None
    age = board.get("age_seconds")
    if board.get("stale") is True and isinstance(age, (int, float)):
        return f"{rails.SESSIONS_STALE} (copy {age:g}s old)"
    return f"{rails.SESSIONS_STALE} (not marked fresh)"


def _drain_unknown(dry_run: bool, added: int, reason: str) -> int:
    """No row is previewed or started and no slot counted on a session list that was not read, or
    that is a stale copy."""
    line = f"SLOTS_IDLE=unknown reason={reason}"
    if dry_run:
        print(f"DRAIN=dry-run added={added} dispatched=unknown free_slots=unknown")
    else:
        print(f"DRAIN=unknown reason={reason} added={added}")
        record_last(line)
    print(line)
    return 1


def _drain_cap_zero(base_url: str, plan_path: Path) -> int:
    """Ad-hoc mode: no intake, no dispatch, no idle slots; the stale-lane report still runs."""
    try:
        doc = chief_plan.load(plan_path)
    except (ValueError, OSError) as exc:
        print(f"PLAN_LANE_STALE=unknown reason=plan-unreadable ({exc})")
    else:
        try:
            board = launcher._request(base_url, "/api/board")
        except (urllib.error.URLError, TimeoutError, ValueError):
            board = None
        for line in _stale_lane_lines(doc, board):
            print(line)
    print("DRAIN=cap-zero")
    return 0


def cmd_drain(args: argparse.Namespace, fetch: Optional[Callable] = None) -> int:
    reply, off = switches.read_switch(args.base_url, SWITCH_KEY, "DRAIN")
    if off is not None:
        print(off)
        return 0

    plan_path = Path(args.plan_file) if args.plan_file else chief_plan.plan_file()
    if _cap_is_zero(reply):
        return _drain_cap_zero(args.base_url, plan_path)
    ledger_path = ledger_file()
    try:
        doc, ledger, adds = _intake(args, plan_path, ledger_path, fetch or fetch_open_issues,
                                    reply.get("settings") if isinstance(reply, dict) else None)
    except (ValueError, OSError, fleet_repo_scan.ProjectsTomlMissing, RuntimeError) as exc:
        print(f"DRAIN=unknown reason=intake-failed ({exc})")
        return 1

    try:
        board = launcher.read_board_for_start(args.base_url)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        for line in _stale_lane_lines(doc, None):
            print(line)
        print(f"DRAIN=unknown reason=board-unreadable ({exc})")
        return 1
    for line in _stale_lane_lines(doc, board):
        print(line)
    unknown = _board_unknown(board)
    if unknown is not None:
        return _drain_unknown(args.dry_run, len(adds), unknown)
    columns = board.get("columns") or {}
    busy = _busy_repos(columns)
    known = {ref.lower() for ref in ledger}
    free = _free_slots(args, columns, reply)
    dispatched = 0
    reasons: List[str] = []
    blockers: Set[str] = set()
    stopped = False
    for row in queued_rows(doc):
        ref = f"{row['repo']}{row['ref']}"
        if free is not None and dispatched >= free:
            # A fresh spawn is not on the board for a while, so dispatch's own live count would
            # read one lane too few; the slots measured at the start are all this pass may fill.
            break
        reason = row_skip(row, doc, known, busy)
        if reason is not None:
            print(f"DRAIN_SKIPPED={ref} reason={reason}")
            note_skip(reason, row, doc, busy, reasons, blockers)
            continue
        model = row.get("model") or "default"
        if args.dry_run:
            busy.add(row["repo"].lower())
            dispatched += 1
            print(f"DRAIN_WOULD_DISPATCH={ref} model={model}")
            continue
        if row.get("brief"):
            brief_file, source = row["brief"], "row"
        else:
            brief_file, source = str(write_brief(ref, (ledger.get(ref) or {}).get("kind") or "audit")), "generic"
        print(f"DRAIN_BRIEF={brief_file} source={source}")
        sid, output = _dispatch_one(args, row, brief_file)
        print(output, end="" if output.endswith("\n") or not output else "\n")
        held = _held_back(output) if sid is None else None
        if held is not None:
            print(f"DRAIN_SKIPPED={ref} reason={held}")
            note_skip(held, row, doc, busy, reasons, blockers)
            if held == IN_FLIGHT_REASON:
                busy.add(row["repo"].lower())
            continue
        if sid is None:
            reason = "unconfirmed" if "DISPATCH=unconfirmed" in output else "refused"
            print(f"DRAIN_STOPPED={ref} reason={reason}")
            stopped = True
            break
        doc = _start_lane(args, plan_path, row, sid)
        busy.add(row["repo"].lower())
        dispatched += 1
        print(f"DRAIN_DISPATCHED={ref} session={sid} model={model}")
    if args.dry_run:
        print(f"DRAIN=dry-run added={len(adds)} dispatched={dispatched} "
              f"free_slots={'unknown' if free is None else free}")
    else:
        print(f"DRAIN=done added={len(adds)} dispatched={dispatched}")
    line = idle_line(None if free is None else free - dispatched, reasons, blockers, stopped=stopped)
    if line:
        print(ask_gate(line, reply))
    if not args.dry_run:
        # The raw line is recorded: `slots-idle` applies the setting as it stands when it reads.
        record_last(line or "SLOTS_IDLE=0")
    return 0


# ---- the Stop hook's read -----------------------------------------------------------

def covering_ask(doc: Dict[str, Any]) -> Optional[str]:
    """The id of the open `plan ask` that answers for idle slots (`--id slots-idle`), else None."""
    for row in doc["waiting_on_roberto"]:
        if row.get("question") and row.get("id") == IDLE_ASK_ID:
            return IDLE_ASK_ID
    return None


def _switch_off_line(off: str) -> str:
    """`DRAIN=off reason=..` as the idle-slot line: an unreadable switch is unknown, a set one is off."""
    reason = off.partition("reason=")[2].split()[0]
    if reason == "settings-unreadable":
        return "SLOTS_IDLE=unknown reason=settings-unreadable"
    return f"SLOTS_IDLE=off reason={reason}"


def _admission_hold(row: Dict[str, Any], doc: Dict[str, Any], columns: Dict[str, Any],
                    settings: Dict[str, Any], managed_rows: Dict[str, Any]) -> Optional[str]:
    """`admission (<why>)` when the admission queue would refuse to dispatch `row` now; else None."""
    managed_sids = dispatch._worker_cap_inputs(settings)[1]
    chief_lanes = rails.chief_lanes_in_flight(columns, managed_rows, rails.caller_session_id(), utc_now())
    ask = argparse.Namespace(repo=row["repo"], number=int(row["ref"][1:]), weight=row.get("weight"))
    refusal, _ = dispatch.admission_refusal(
        columns, chief_lanes, managed_rows, managed_sids, settings,
        lambda: dispatch._lane_weight(ask, admission.brief_text(row.get("brief"))), lambda: doc["queue"])
    return None if refusal is None else f"{ADMISSION_REASON} ({refusal[len(admission.WAIT_PREFIX):]})"


def live_idle_line(args: argparse.Namespace, plan_path: Path) -> str:
    """Count the idle slots now, dispatching and writing nothing. A row drain has not started yet
    counts as idle (`dispatchable-rows`): the chief ended its turn without draining. A row the
    admission queue would hold back does not."""
    reply, off = switches.read_switch(args.base_url, SWITCH_KEY, "DRAIN")
    if off is not None:
        return _switch_off_line(off)
    try:
        # One plain read: the Stop hook allows this check seconds, not a fresh build's wait; a stale
        # copy is unknown here, and `drain` makes the fresh read.
        board = launcher._request(args.base_url, "/api/board")
        doc = chief_plan.load(plan_path)
        known = {ref.lower() for ref in load_ledger(ledger_file())}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return "SLOTS_IDLE=unknown reason=state-unreadable"
    unknown = _board_unknown(board)
    if unknown is not None:
        return f"SLOTS_IDLE=unknown reason={unknown}"
    columns = board.get("columns") or {}
    free = _free_slots(args, columns, reply)
    if free is None or free <= 0:
        return idle_line(free, [], set()) or "SLOTS_IDLE=0"
    chief_plan.requeue_unblocked(doc, unblocked_rows(doc))  # in memory, as the next drain would
    busy = _busy_repos(columns)
    managed_rows, _ = chief_managed.read_marks()
    if managed_rows is None:
        return "SLOTS_IDLE=unknown reason=state-unreadable"
    reasons: List[str] = []
    blockers: Set[str] = set()
    dispatchable = False
    for row in queued_rows(doc):
        reason = row_skip(row, doc, known, busy)
        # One row that would start settles the answer, so admission is not asked again after it.
        if reason is None and not dispatchable:
            reason = _admission_hold(row, doc, columns, reply.get("settings") or {}, managed_rows)
        if reason is None:
            dispatchable = True
            busy.add(row["repo"].lower())
        else:
            note_skip(reason, row, doc, busy, reasons, blockers)
    return idle_line(free, reasons, blockers, dispatchable=dispatchable) or "SLOTS_IDLE=0"


def _launcher_settings(base_url: str) -> Optional[Dict[str, Any]]:
    """The chief settings reply as the launcher serves it now; None when it cannot be read."""
    try:
        return launcher._request(base_url, SETTINGS_PATH)
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None


def cmd_slots_idle(args: argparse.Namespace) -> int:
    """`chief_ops.py slots-idle`: the idle-slot line, from the last drain when it is under two
    minutes old, else counted now; plus `SLOTS_COVERED=<id>` when an open ask answers for it, or
    `SLOTS_COVERED=slots-idle source=dismissed` while the owner's dismissal of it still holds.
    The chief's Stop hook holds the turn end on it."""
    plan_path = Path(args.plan_file) if args.plan_file else chief_plan.plan_file()
    settings = _launcher_settings(args.base_url)
    # The cap is read first: a line recorded before a save of 0 must not hold the turn. Only a
    # confirmed saved 0 counts; an unreadable launcher is left to `live_idle_line`.
    if settings is not None and _cap_is_zero(settings):
        line = "SLOTS_IDLE=0"
    else:
        # The recorded line is raw, so a switch the owner flips in the two minutes it stays fresh counts.
        line = ask_gate(read_last(time.time()) or live_idle_line(args, plan_path), settings)
    print(line)
    value = line[len("SLOTS_IDLE="):].split()[0]
    if value not in ("0", "off"):
        try:
            covered = covering_ask(chief_plan.load(plan_path))
        except ValueError as exc:
            logger.warning("⚠️ chief slots-idle: plan unreadable (%s); treating the slots as uncovered", exc)
            covered = None
        if covered:
            print(f"SLOTS_COVERED={covered}")
        elif slots_dismiss.covers(plan_path, value):
            print(f"SLOTS_COVERED={IDLE_ASK_ID} source=dismissed")
    return 0
