"""`chief_ops.py plan`: the argv for the plan writer, and the journal line each transition leaves.

`chief_plan.py` owns the format, the validation and every mutation; this module
parses the command line, applies one mutation under the state lock and prints
the one-line result. After the plan is written, each transition it made is
journalled (`chief/journal.py`, `docs/chief-journal.md`); a journal failure is
logged and never changes the command's result.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from chief_plan import (
    LANE_STATUSES,
    MODELS,
    QUEUE_STATUSES,
    WEIGHTS,
    QueueStatus,
    add_item,
    add_question,
    add_reminder,
    add_waiting,
    clear_waiting,
    drop_lane,
    drop_reminder,
    load,
    move_item,
    parse_stamp,
    plan_file,
    prune_plan_file,
    refresh,
    remove_item,
    set_item,
    set_lane,
    split_ref,
    update,
)
from fleet_core.state_rows import utc_now

from chief import admission, journal, lane_rows, reminders, slots_dismiss
from chief.plan_groups import audit, conditions, facts, history
from chief.plan_groups.reconcile import RECORD_LABELS, Change

logger = logging.getLogger(__name__)


def _summary(doc: Dict[str, Any]) -> str:
    queued = sum(row["status"] == QueueStatus.QUEUED for row in doc["queue"])
    return (f"PLAN=written lanes={len(doc['lanes'])} rows={len(doc['queue'])} queued={queued} "
            f"history={len(doc[history.HISTORY])} waiting={len(doc['waiting_on_roberto'])} "
            f"updated_at={doc['updated_at']}")


def position_line(doc: Dict[str, Any], ref: str) -> str:
    """Where `ref` sits among the queued rows, the count under the Board's Queued heading. Read from
    the written plan, since settling it can move the row a command just placed."""
    repo, local = split_ref(ref)
    place, queued = history.queued_position(doc, repo, local)
    if place is not None:
        return f"POSITION={place} of {queued} queued"
    row = next((r for r in history.all_rows(doc) if (r["repo"], r["ref"]) == (repo, local)), None)
    return f"POSITION=none reason={row['status'] if row else 'not-on-the-plan'}"


def render(doc: Dict[str, Any]) -> str:
    """The plan as JSON with one row per line -- still parseable, but a question's
    options stay on its own line instead of spreading over a screen."""
    def dump(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    def tail(i: int, n: int) -> str:
        return "," if i < n - 1 else ""

    lines = ["{"]
    for i, (key, value) in enumerate(doc.items()):
        if isinstance(value, list) and value:
            lines.append(f"  {dump(key)}: [")
            lines += [f"    {dump(row)}{tail(j, len(value))}" for j, row in enumerate(value)]
            lines.append(f"  ]{tail(i, len(doc))}")
        else:
            lines.append(f"  {dump(key)}: {dump(value)}{tail(i, len(doc))}")
    lines.append("}")
    return "\n".join(lines)


def _ask(doc: Dict[str, Any], args: argparse.Namespace) -> str:
    return add_question(doc, args.question, repo=args.repo, ref=args.ref,
                        detail=args.detail, recommendation=args.recommend,
                        options=args.option, recommended=args.recommended,
                        multi=args.multi, item_id=args.id, text=args.text)


JournalEvent = Tuple[str, str, Optional[str]]  # (kind, text, ref) for chief/journal.py


def _row_ref(row: Dict[str, Any]) -> str:
    return f"{row['repo']}{row['ref']}"


def _lane_mutation(args: argparse.Namespace, events: List[JournalEvent]) -> Callable[[Dict[str, Any]], None]:
    def mutate(doc: Dict[str, Any]) -> None:
        prior = next((lane.get("item") for lane in doc["lanes"] if lane["repo"] == args.repo), None)
        set_lane(doc, args.repo, args.status, args.item, args.session, args.model)
        # A status change on a lane already on the item is not a new dispatch.
        if args.item and args.item != prior:
            if args.item.startswith("skill:"):  # no issue to link to
                events.append(("dispatched", f"lane started on {args.repo} {args.item}", None))
            else:
                ref = f"{args.repo}{args.item}"
                events.append(("dispatched", f"lane started on {ref}", ref))
    return mutate


def _require_briefs(doc: Dict[str, Any], refs: List[str]) -> None:
    """Refuse a `queued` row drain could never start. Raised inside the mutation, so nothing is written."""
    from chief.drain import (
        briefs,  # imported late: it loads dispatch, which other actions never need
    )

    try:
        own = briefs.own_refs()
    except (ValueError, OSError) as exc:
        logger.warning("⚠️ chief plan: drain ledger unreadable (%s); every queued row needs its own brief", exc)
        own = set()
    wanted = {"".join(split_ref(ref)) for ref in refs}
    rows = [row for row in history.all_rows(doc) if _row_ref(row) in wanted]
    bad = briefs.no_brief_refs({"queue": rows}, own)
    if bad:
        raise ValueError(f"{', '.join(bad)} cannot be queued without a readable brief, drain would never start it: "
                         "pass --brief <path> (a file that exists and is not empty), or --status parked")


def _set_mutation(args: argparse.Namespace, events: List[JournalEvent],
                  notes: List[str]) -> Callable[[Dict[str, Any]], None]:
    def mutate(doc: Dict[str, Any]) -> None:
        repo, local = split_ref(args.ref)
        row = next((r for r in history.all_rows(doc) if r["repo"] == repo and r["ref"] == local), None)
        prior = row["status"] if row else None
        set_item(doc, args.ref, args.status, args.note, args.title, args.model, args.kind,
                 args.brief, args.after, args.weight, args.reason, args.clears, args.children)  # raises for a ref that is not in the queue
        if args.status == QueueStatus.QUEUED or args.brief is not None:
            _require_briefs(doc, [args.ref])
        if args.status in (QueueStatus.MERGED, QueueStatus.PARKED):
            # A lane row says a worker is on the repo; the item it was on is done or shelved.
            dropped = lane_rows.drop_for_item(doc, repo, local)
            notes.append(f"PLAN_LANE=dropped repo={repo}" if dropped else "PLAN_LANE=none")
        if row is None or row["status"] == prior:
            return
        if row["status"] == QueueStatus.MERGED:
            detail = f" ({row['note']})" if row.get("note") else ""
            events.append(("merged", f"merged: {row['title']}{detail}", _row_ref(row)))
        elif row["status"] == QueueStatus.PARKED:
            why = row.get("blocked_by") or row.get("kind")
            events.append(("parked", f"parked: {row['title']}" + (f" ({why})" if why else ""), _row_ref(row)))
    return mutate


def _ask_mutation(add: Callable[[Dict[str, Any]], str], added: List[str],
                  events: List[JournalEvent]) -> Callable[[Dict[str, Any]], None]:
    def mutate(doc: Dict[str, Any]) -> None:
        item_id = add(doc)
        added.append(item_id)
        row = next(item for item in doc["waiting_on_roberto"] if item.get("id") == item_id)
        events.append(("asked", f"asked: {row['text']}", row.get("ref")))
    return mutate


def _unwait_mutation(args: argparse.Namespace, events: List[JournalEvent],
                     notes: List[str]) -> Callable[[Dict[str, Any]], None]:
    def mutate(doc: Dict[str, Any]) -> None:
        before = list(doc["waiting_on_roberto"])
        if not clear_waiting(doc, args.key):
            notes.append(f"UNWAIT=none id={args.key}")
            return
        events.extend(("answered", f"answered: {row['text']}", row.get("ref"))
                      for row in before if row not in doc["waiting_on_roberto"])
    return mutate


def _mutation(action: str, args: argparse.Namespace, added: List[str],
              events: List[JournalEvent], notes: List[str]) -> Callable[[Dict[str, Any]], None]:
    """The one document mutation for a writing `plan` action; the transitions it makes are
    appended to `events` for the journal, and extra result lines to `notes`."""
    def add(doc: Dict[str, Any]) -> None:
        repo, local = split_ref(args.ref)
        weight = args.weight or admission.default_weight(repo, admission.brief_text(args.brief))
        add_item(doc, args.ref, args.title, args.status, args.note, args.at, args.model, args.kind,
                 args.brief, args.after, args.children, weight=weight, reason=args.reason, clears=args.clears)
        _require_briefs(doc, [args.ref, *str(args.children or "").replace(",", " ").split()])
        events.append(("filed", f"filed: {args.title}", f"{repo}{local}"))

    simple: Dict[str, Callable[[Dict[str, Any]], None]] = {
        "drop-lane": lambda d: drop_lane(d, args.repo),
        "move": lambda d: move_item(d, args.ref, args.to),
        "remove": lambda d: remove_item(d, args.ref),
        "clear": lambda d: None,
    }
    if action in simple:
        return simple[action]
    return {
        "lane": lambda: _lane_mutation(args, events),
        "add": lambda: add,
        "set": lambda: _set_mutation(args, events, notes),
        "wait": lambda: _ask_mutation(lambda d: add_waiting(d, args.text, args.ref), added, events),
        "ask": lambda: _ask_mutation(lambda d: _ask(d, args), added, events),
        "unwait": lambda: _unwait_mutation(args, events, notes),
    }[action]()


class _Refused(Exception):
    """A dismiss that must write nothing; carries its one result line and exit code."""

    def __init__(self, line: str, code: int) -> None:
        super().__init__(line)
        self.line = line
        self.code = code


def _dismiss(path: Path, args: argparse.Namespace) -> int:
    """`plan dismiss <id>`: the owner removes a waiting question without answering it.

    Matches the id only -- an index or text could name a different row on a re-asked plan.
    `--updated-at` is the plan stamp the Board showed: a plan written since then refuses
    (`DISMISS=stale`, exit 1), so a stale sheet never removes a question asked after it was
    opened. An id not waiting prints `DISMISS=none` and exits 0. Neither writes anything.
    """
    removed: List[Dict[str, Any]] = []

    def mutate(doc: Dict[str, Any]) -> None:
        if args.updated_at is not None and args.updated_at != doc["updated_at"]:
            raise _Refused(f"DISMISS=stale id={args.id} updated_at={doc['updated_at']}", 1)
        rows = doc["waiting_on_roberto"]  # term-name-exempt: the plan file's schema key, not a person's data
        removed.extend(row for row in rows if row.get("id") == args.id)
        if not removed:
            raise _Refused(f"DISMISS=none id={args.id}", 0)
        rows[:] = [row for row in rows if row.get("id") != args.id]

    try:
        doc = update(path, mutate)
    except _Refused as refusal:
        print(refusal.line)
        return refusal.code
    if args.id == slots_dismiss.ASK_ID:
        # The plan is already written; a lost record only lets the Stop hook ask once more.
        try:
            slots_dismiss.record(path)
        except OSError as exc:
            logger.warning("⚠️ chief plan dismiss: could not record the slots-idle dismissal (%s)", exc)
    for row in removed:
        journal.log_transition(journal.journal_for_plan(path), "dismissed",
                               f"dismissed: {row['text']}", row.get("ref"))
    print(f"DISMISSED={args.id} updated_at={doc['updated_at']}")
    return 0


def _remind(path: Path, args: argparse.Namespace) -> int:
    """`plan remind`: add one, `--list` or `--drop`; the modes never mix."""
    adding = [args.ref, args.when, args.note]
    modes = [any(value is not None for value in adding), args.list, args.drop is not None]
    if sum(modes) != 1 or (modes[0] and None in adding):
        raise ValueError('plan remind needs <repo>#<N> --when ... --note "...", or --list, or --drop <id>')
    if args.list:
        print(reminders.render(load(path)))
        return 0
    changed: List[str] = []
    if args.drop is not None:
        doc = update(path, lambda d: changed.append(drop_reminder(d, args.drop)))
    else:
        doc = update(path, lambda d: changed.append(add_reminder(d, args.ref, args.when, args.note)))
    print(_summary(doc) + f" id={changed[0]}")
    return 0


def _fire(path: Path, args: argparse.Namespace) -> int:
    """`plan fire-reminders`: exit 1 when any reminder, or the whole plan, could not be evaluated."""
    moment = utc_now() if args.now is None else parse_stamp(args.now)
    try:
        result = reminders.fire(path, moment, reminders.read_runs(args.runs))
    except (ValueError, OSError) as exc:  # an unreadable plan, a busy lock or a failed write
        print(f"REMINDERS=unknown reason={exc}")
        return 1
    for row in result.fired:
        print(f"REMINDER_FIRED={row['id']} {row['ref']} when={row['when']}")
    for row, reason in result.unknown:
        print(f"REMINDER_UNKNOWN={row['id']} {row['ref']} when={row['when']} reason={reason}")
    print(f"REMINDERS=evaluated fired={len(result.fired)} pending={result.pending} unknown={len(result.unknown)}")
    return 1 if result.unknown else 0


def _written_refs(args: argparse.Namespace) -> List[str]:
    """Every issue an `add` or `set` command names, so its state is read with the rest of the plan."""
    gates = [str(args.kind or "").removeprefix("blocked-by").strip(), str(args.clears or "").strip()]
    named = [args.ref.strip(), *str(args.after or "").replace(",", " ").split(),
             *str(args.children or "").replace(",", " ").split(), *gates]
    return [ref for ref in named if conditions.is_ref(ref)]


def _refuse_untrue(args: argparse.Namespace, doc: Dict[str, Any], known: facts.Facts, notes: List[str]) -> None:
    """Refuse a record on the plan, and an umbrella with no child issue."""
    ref = args.ref.strip()
    issue = known.issue(ref)
    records = sorted(issue.labels & RECORD_LABELS) if issue else []
    if args.plan_action == "add" and records:
        raise ValueError(f"{ref} is labelled {records[0]}: a record is read, not built, so it never sits on the plan")
    if args.plan_action == "add" and issue is None:
        notes.append(f"PLAN_UNKNOWN={ref} reason=issue-unread (labels not checked; the next write checks them)")
    if "umbrella" not in (args.kind, conditions.kind_spec(str(args.clears or ""))):
        return
    row = next((r for r in history.all_rows(doc) if facts.row_ref(r) == ref), {})
    if args.children or row.get("children") or (issue and issue.children):
        return
    if issue is None:
        raise ValueError(f"could not confirm {ref} has a child issue (GitHub unreadable); pass --children or retry")
    raise ValueError(f"{ref} links no child issue, so it is not an umbrella: pass --children <repo>#<N>,... "
                     "or park it with another --kind")


def _guarded_facts(path: Path, args: argparse.Namespace, notes: List[str]) -> facts.Facts:
    """The plan's live state plus this command's own refs, after the checks that need it."""
    doc = load(path)
    named = _written_refs(args)
    wants_machine = conditions.MACHINE in f"{args.kind} {args.clears}"
    known = facts.gather(doc, named, parents=named[:1], machines=wants_machine)
    _refuse_untrue(args, doc, known, notes)
    return known


def _show(path: Path) -> int:
    """`plan show`: settle the plan, then print it. stdout is the plan alone, so it stays parseable."""
    try:
        doc, moved, known = refresh(path)
    except OSError as exc:  # a busy lock: what is stored can still be shown, said to be unsettled
        print(f"PLAN_SETTLED=unknown reason={exc}", file=sys.stderr)
        print(render(load(path)))
        return 0
    for change in moved:
        print(change.line("PLAN"), file=sys.stderr)
    unread = [ref for row in doc["queue"]
              if known.issue(ref := facts.row_ref(row)) is None]
    if unread:
        print(f"PLAN_UNKNOWN={','.join(unread)} reason=issue-unread", file=sys.stderr)
    print(render(doc))
    return 0


def _audit(path: Path, migrate: bool) -> int:
    """`plan audit`: exit 1 on any violation, 3 when none was found but a row could not be read."""
    if migrate:
        filled: List[str] = []
        moved: List[Change] = []
        entries = journal.read_entries(journal.journal_for_plan(path))
        stamped: List[str] = []

        def mutate(doc: Dict[str, Any]) -> None:
            filled.extend(audit.migrate(doc))
            stamped.extend(audit.backfill_closed_at(doc, entries))

        update(path, mutate, changes=moved)
        for change in moved:
            print(change.line("PLAN"))
        print(f"PLAN_MIGRATED={len(moved)} reasons_from_notes={len(filled)} closed_at={len(stamped)}")
    doc = load(path)
    known = facts.gather(doc)
    violations, unread = audit.audit(doc, known)
    from chief.drain import briefs  # same late import as `_require_briefs`

    try:
        violations += [f"rule=6 {ref} is queued with no readable brief, so drain never starts it: "
                       f"plan set {ref} --brief <path>, or park it" for ref in briefs.no_brief_refs(doc, briefs.own_refs())]
    except (ValueError, OSError) as exc:
        unread.append(f"drain-ledger ({exc})")
    for line in violations:
        print(f"PLAN_VIOLATION {line}")
    for ref in unread:
        print(f"PLAN_UNKNOWN={ref} reason=state-unread")
    for ref in audit.close_outs(doc, known):
        print(f"PLAN_CLOSE_OUT={ref} every child issue is closed")
    verdict = "violations" if violations else "unknown" if unread else "clean"
    print(f"PLAN_AUDIT={verdict} violations={len(violations)} unknown={len(unread)}")
    return {"violations": 1, "unknown": 3, "clean": 0}[verdict]


def _tail(path: Path, args: argparse.Namespace) -> int:
    """`plan tail`: show, set or clear the anchor `queue` and `file-queue` place `back` rows before."""
    from chief import file_queue  # it imports this module for `position_line`

    if args.clear or args.refs:
        refs = file_queue.write_tail(path, [] if args.clear else args.refs)
    else:
        refs = file_queue.read_tail(path)
    print(f"PLAN_TAIL={' '.join(refs) or 'none'}")
    return 0


def _run(args: argparse.Namespace) -> int:
    path = Path(args.plan_file) if args.plan_file else plan_file()
    action = args.plan_action
    if action == "tail":
        return _tail(path, args)
    if action == "remind":
        return _remind(path, args)
    if action == "fire-reminders":
        return _fire(path, args)
    if action == "dismiss":
        return _dismiss(path, args)
    if action == "show":
        return _show(path)
    if action == "audit":
        return _audit(path, args.migrate)
    if action == "prune":
        pruned = prune_plan_file(path, args.status or (QueueStatus.MERGED,))
        print(f"PRUNED={pruned} " + _summary(load(path)))
        return 0
    added: List[str] = []
    events: List[JournalEvent] = []
    notes: List[str] = []
    moved: List[Change] = []
    known = _guarded_facts(path, args, notes) if action in ("add", "set") else None
    doc = update(path, _mutation(action, args, added, events, notes), reset=action == "clear", known=known,
                 changes=moved)
    notes += [change.line("PLAN") for change in moved]
    # The plan is already written; a journal failure must not turn it into a failed command.
    for kind, text, ref in events:
        journal.log_transition(journal.journal_for_plan(path), kind, text, ref, now=parse_stamp(doc["updated_at"]))
    print(_summary(doc) + "".join(f" id={item}" for item in added))
    if action in ("add", "move"):
        print(position_line(doc, args.ref))
    for note in notes:
        print(note)
    return 0


_BRIEF_HELP = "path to the lane brief file `drain` hands the lane; \"\" clears it"
_AFTER_HELP = ("conditions `drain` waits for, space-separated: <repo>#<N> (merged or closed) "
               "and no-lane:<repo>; \"\" clears it")
_WEIGHT_HELP = ("heavy | light: heavy rows share the admission queue's heavy slots (chief/admission.py); "
                "add defaults it from the repo and brief")
_KIND_HELP = ("why it is parked (needed with --status parked unless --clears says it): owner | umbrella | "
              "'blocked-by <repo>#<N>'")
_REASON_HELP = "one line: why it is held (needed with --status parked)"
_CLEARS_HELP = ("what clears it: <repo>#<N> | machine:<name> (online) | date:<YYYY-MM-DD> | owner-check | children; "
                "implied by --kind owner, umbrella and 'blocked-by ...'")


def _add_hold_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--kind", default=None, help=_KIND_HELP)
    parser.add_argument("--reason", default=None, help=_REASON_HELP)
    parser.add_argument("--clears", default=None, help=_CLEARS_HELP)


def _add_tail_parser(acts: argparse._SubParsersAction) -> None:
    tail = acts.add_parser("tail", help="show or set the tail anchor: new back rows go before its first queued ref")
    tail.add_argument("refs", nargs="*", help="<repo>#<N> ... (replaces the anchor)")
    tail.add_argument("--clear", action="store_true")


def _add_remind_parsers(acts: argparse._SubParsersAction) -> None:
    rem = acts.add_parser("remind", help="store a follow-up reminder that fires as a mailbox event")
    rem.add_argument("ref", nargs="?", default=None, help="<repo>#<N>")
    rem.add_argument("--when", default=None, help="ISO time with Z or an offset, or after-job:<job id>")
    rem.add_argument("--note", default=None, help="one line: what to do when it fires")
    rem.add_argument("--list", action="store_true", help="print every reminder, fired ones included")
    rem.add_argument("--drop", default=None, metavar="ID", help="drop one by id (a unique prefix is enough)")

    fire = acts.add_parser("fire-reminders", help="publish one mailbox event per due reminder (the launcher's call)")
    fire.add_argument("--now", default=None, help="ISO time with Z or an offset (default: the clock)")
    fire.add_argument("--runs", default=None, metavar="PATH",
                      help="JSON of finished Job runs ('-' reads stdin); without it every after-job reminder is unknown")

    _add_tail_parser(acts)


def add_cli(parser: argparse.ArgumentParser) -> None:
    """Mount the plan actions on `chief_ops.py plan`."""
    parser.add_argument("--plan-file", default=None, help="override the plan path (tests); default hooks/state/chief-plan.json")
    acts = parser.add_subparsers(dest="plan_action", required=True)

    acts.add_parser("show", help="settle the plan against live issue state, then print it")

    audit_p = acts.add_parser("audit", help="list every row that breaks a plan rule; exit 1 on any, 3 when unread")
    audit_p.add_argument("--migrate", action="store_true",
                         help="first settle the plan, copy each held row's note into its missing reason and "
                              "backfill closed_at from the journal")

    lane = acts.add_parser("lane", help="set the lane for a repo (upsert)")
    lane.add_argument("repo")
    lane.add_argument("status", choices=LANE_STATUSES)
    lane.add_argument("--item", default=None, help="#N the lane is on, or skill:<name> for a skill run")
    lane.add_argument("--session", default=None)
    lane.add_argument("--model", default=None, help=f"{'|'.join(MODELS)}; omitted keeps it, \"\" clears it")

    drop = acts.add_parser("drop-lane", help="remove a repo's lane")
    drop.add_argument("repo")

    add = acts.add_parser("add", help="queue <repo>#<N>")
    add.add_argument("ref")
    add.add_argument("title")
    add.add_argument("--status", choices=QUEUE_STATUSES, default=QueueStatus.QUEUED.value)
    add.add_argument("--note", default=None)
    add.add_argument("--at", type=int, default=None, help="1-based position (default: end)")
    add.add_argument("--model", default=None, help="|".join(MODELS))
    _add_hold_args(add)
    add.add_argument("--brief", default=None, help=_BRIEF_HELP)
    add.add_argument("--after", default=None, help=_AFTER_HELP)
    add.add_argument("--weight", default=None, choices=WEIGHTS, help=_WEIGHT_HELP)
    add.add_argument("--children", default=None,
                     help="umbrella/wave expansion: <repo>#<N>,... each queued after no-lane:<its repo>, "
                          "with this row's --brief and --model")

    set_p = acts.add_parser("set", help="change a queued item's status, note, title, model, brief, after or weight")
    set_p.add_argument("ref")
    set_p.add_argument("--status", choices=QUEUE_STATUSES, default=None)
    set_p.add_argument("--note", default=None, help='"" clears it')
    set_p.add_argument("--title", default=None)
    set_p.add_argument("--model", default=None, help=f"{'|'.join(MODELS)}; \"\" clears it")
    _add_hold_args(set_p)
    set_p.add_argument("--children", default=None, help="record an umbrella's child issues, <repo>#<N>,...; queues none")
    set_p.add_argument("--brief", default=None, help=_BRIEF_HELP)
    set_p.add_argument("--after", default=None, help=_AFTER_HELP)
    set_p.add_argument("--weight", default=None, help=_WEIGHT_HELP + "; \"\" clears it")

    move = acts.add_parser("move", help="move an item to a 1-based position in the queue")
    move.add_argument("ref")
    move.add_argument("--to", type=int, required=True)

    rm = acts.add_parser("remove", help="drop an item from the queue")
    rm.add_argument("ref")

    prune = acts.add_parser("prune", help="drop every row with a status, from the history too (default merged)")
    prune.add_argument("--status", action="append", choices=QUEUE_STATUSES, default=None,
                       help="status to drop; repeat to widen (default: merged)")

    wait = acts.add_parser("wait", help="add a waiting-on-Roberto item")
    wait.add_argument("text", help="filed as a question (the short form of `ask`, #1102)")
    wait.add_argument("--ref", default=None, help="<repo>#<N>")

    ask = acts.add_parser("ask", help="add a structured question for the Board's answer sheet")
    ask.add_argument("question")
    ask.add_argument("--repo", default=None, help="fleet repo (default: from --ref)")
    ask.add_argument("--ref", default=None, help="<repo>#<N>")
    ask.add_argument("--detail", default=None, help="descriptive context")
    ask.add_argument("--recommend", default=None, help="your recommendation, free text")
    ask.add_argument("--option", action="append", default=None, help='"Label::description"; repeat, up to 4')
    ask.add_argument("--recommended", action="append", default=None,
                     help="an --option label to mark recommended (more than one needs --multi)")
    ask.add_argument("--multi", action="store_true", help="more than one option may be chosen")
    ask.add_argument("--id", default=None, help="stable id (default: the next q<N>)")
    ask.add_argument("--text", default=None,
                     help="the short card line (default: the question, trimmed)")

    unwait = acts.add_parser("unwait", help="clear a waiting item (index, id, repo#N or text); no match prints UNWAIT=none, exit 0")
    unwait.add_argument("key")

    dismiss = acts.add_parser("dismiss", help="remove a waiting question unanswered (the owner's Board action); "
                              "prints DISMISSED=<id>, DISMISS=none (exit 0) or DISMISS=stale (exit 1)")
    dismiss.add_argument("id")
    dismiss.add_argument("--updated-at", default=None,
                         help="the plan's updated_at the caller saw; a plan written since refuses")

    _add_remind_parsers(acts)

    acts.add_parser("clear", help="reset to an empty plan")
    parser.set_defaults(func=_run)
