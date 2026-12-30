"""`chief_ops.py queue` and `file-queue`: brief, queue and place issues in one command.

`queue <repo>#<N>...` handles the Board's "Queue from the Board (back|front)" message and re-queues an
issue already filed; `file-queue <repo>` creates the issue first. Each row gets the standard dispatch
brief (an existing one for that issue is kept), a model, a weight and `after no-lane:<repo>`.
`--where front` puts the refs at position 1 in the order given; `back` puts them before the first
queue row that is on the tail anchor (`plan tail`, machine-local beside the plan), else at the end.

A ref that is closed, unreadable, a record or already on the plan prints `QUEUE_REFUSED=` and is not
queued; an unreadable tail anchor refuses everything before anything is written or filed.
"""

from __future__ import annotations

import argparse
import logging
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import chief_plan
import git_run
from fleet_core import runtime_files
from fleet_core.hooks_state import atomic_write_text, state_dir
from fleet_core.state_rows import read_rows_checked, state_lock, write_rows

from . import admission, brief_rules, journal, launcher, plan_cli
from .plan_groups import facts, history
from .plan_groups.reconcile import RECORD_LABELS

logger = logging.getLogger(__name__)

BACK, FRONT, ONLY = "back", "front", "only"
BRIEF_DIRNAME = "chief-briefs"
TEMPLATE = Path(__file__).with_name("queue_brief.md")
TAIL_FILENAME = "chief-plan-tail.json"
DEFAULT_MODEL = "sonnet"
# The type labels `/issue-add` creates when a repo lacks one: colour and description.
TYPE_LABELS = {
    "bug": ("d73a4a", "Something isn't working"),
    "enhancement": ("a2eeef", "New feature or request"),
    "documentation": ("0075ca", "Documentation-only work"),
    "chore": ("c5def5", "Build, CI, dependencies, refactor, maintenance"),
}


# ---- the tail anchor -----------------------------------------------------------

def tail_path(plan_path: Path) -> Path:
    return plan_path.with_name(TAIL_FILENAME)


def read_tail(plan_path: Path) -> List[str]:
    """The anchor's refs; none set is empty. Raises ValueError for a file that cannot be read."""
    rows, error = read_rows_checked(tail_path(plan_path))
    if rows is None:
        raise ValueError(f"tail anchor unknown: {error}")
    refs = rows.get("refs", [])
    if not isinstance(refs, list) or not all(isinstance(ref, str) for ref in refs):
        raise ValueError(f"tail anchor unknown: {TAIL_FILENAME} holds no list of refs")
    return refs


def write_tail(plan_path: Path, refs: List[str]) -> List[str]:
    """Replace the anchor (`[]` clears it); returns the refs as stored."""
    stored = ["".join(chief_plan.split_ref(ref)) for ref in refs]
    path = tail_path(plan_path)
    with state_lock(path):
        write_rows(path, {"refs": stored})
    return stored


def back_index(queue: List[Dict[str, Any]], tail: List[str]) -> int:
    """Where `back` inserts: before the first row on the anchor, else after the last row."""
    anchor = {ref.lower() for ref in tail}
    return next((i for i, row in enumerate(queue) if facts.row_ref(row).lower() in anchor), len(queue))


# ---- the brief -----------------------------------------------------------------

def brief_path(repo: str, number: int) -> Path:
    return state_dir() / BRIEF_DIRNAME / f"{repo}-{number}.md"


def ensure_brief(repo: str, number: int, extra: str = "") -> Tuple[Path, str]:
    """`(path, source)`: the issue's brief, kept when it exists unless `extra` is given."""
    path = brief_path(repo, number)
    if path.is_file() and not extra:
        return path, "existing"
    text = brief_rules.render(TEMPLATE.read_text(encoding="utf-8"))
    text = text.replace("__REF__", f"{repo}#{number}").replace("__EXTRA__", extra.strip())
    runtime_files.make_dirs(path.parent, parents=True, exist_ok=True)
    atomic_write_text(path, text.rstrip() + "\n", newline="\n")
    return path, "new"


# ---- queueing ------------------------------------------------------------------

def _refusal(ref: str, doc: Dict[str, Any]) -> Tuple[Optional[str], str, List[str]]:
    """`(reason, title, labels)`; reason None means the ref may be queued."""
    try:
        repo, local = chief_plan.split_ref(ref)
    except ValueError:
        return "not-a-ref", "", []
    if any(facts.row_ref(row).lower() == f"{repo}{local}".lower() for row in history.all_rows(doc)):
        return "already-on-plan", "", []
    state = launcher.fetch_issue_state(repo, int(local[1:]))
    if state.get("error"):
        return f"issue-unread ({' '.join(str(state['error']).split())[:120]})", "", []
    if str(state.get("state") or "").upper() != "OPEN":
        return "issue-closed", "", []
    labels = [(label.get("name") or "").lower() for label in state.get("labels") or []]
    records = sorted(set(labels) & RECORD_LABELS)
    if records:
        return f"record ({records[0]})", "", []
    return None, chief_plan.short_text(str(state.get("title") or ref)), labels


def queue_refs(plan_path: Path, refs: List[str], where: str, *, model: str, weight: Optional[str] = None,
               after: Optional[str] = None, extra: str = "") -> int:
    """Brief and queue each ref in one plan write; 0 only when every ref was queued."""
    tail = read_tail(plan_path)
    doc = chief_plan.load(plan_path)
    rows: List[Dict[str, Any]] = []
    refused = 0
    for ref in dict.fromkeys(ref.strip() for ref in refs):
        reason, title, labels = _refusal(ref, doc)
        if reason is not None:
            print(f"QUEUE_REFUSED={ref} reason={reason}")
            refused += 1
            continue
        repo, local = chief_plan.split_ref(ref)
        path, source = ensure_brief(repo, int(local[1:]), extra)
        print(f"BRIEF={path} source={source}")
        conditions = f"no-lane:{repo}" + (f" {after}" if after else "")
        rows.append({"ref": ref, "title": title, "brief": str(path), "after": chief_plan.parse_after(conditions),
                     "weight": weight or admission.default_weight(repo, path.read_text(encoding="utf-8"), labels)})
    if not rows:
        return 1
    skipped: List[str] = []

    def mutate(plan: Dict[str, Any]) -> None:
        skipped.clear()
        at = 0 if where == FRONT else back_index(plan["queue"], tail)
        for row in rows:
            if any(facts.row_ref(r).lower() == row["ref"].lower() for r in history.all_rows(plan)):
                skipped.append(row["ref"])
                continue
            chief_plan.add_item(plan, row["ref"], row["title"], at=at + 1, model=model, brief=row["brief"],
                                after=row["after"], weight=row["weight"])
            at += 1

    try:
        written = chief_plan.update(plan_path, mutate, also=[row["ref"] for row in rows])
    except TimeoutError as exc:  # a busy plan lock: `chief_ops.main` would read it as a launcher timeout
        raise ValueError(f"nothing queued: {exc}") from exc
    for row in rows:
        if row["ref"] in skipped:
            print(f"QUEUE_REFUSED={row['ref']} reason=already-on-plan")
            continue
        journal.log_transition(journal.journal_for_plan(plan_path), "filed", f"filed: {row['title']}", row["ref"])
        print(f"QUEUED={row['ref']} model={model} weight={row['weight']} "
              + plan_cli.position_line(written, row["ref"]))
    return 1 if refused or skipped else 0


# ---- filing --------------------------------------------------------------------

def create_issue(repo: str, title: str, body_file: str, label: str,
                 owner: str = launcher.DEFAULT_OWNER) -> int:
    """The new issue's number. Raises ValueError when nothing was created; a create whose outcome
    cannot be read says so, and is never repeated blind."""
    slug = f"{owner}/{repo}"
    listed = git_run.run_gh(["label", "list", "--repo", slug, "--limit", "200", "--json", "name",
                             "--jq", ".[].name"], stdin=subprocess.DEVNULL)
    if listed.returncode != 0:
        raise ValueError(f"nothing filed: cannot list labels of {slug}: {listed.stderr.strip()}")
    if label not in listed.stdout.splitlines():
        colour, about = TYPE_LABELS[label]
        made = git_run.run_gh(["label", "create", label, "--repo", slug, "--color", colour,
                               "--description", about], stdin=subprocess.DEVNULL)
        if made.returncode != 0:
            raise ValueError(f"nothing filed: cannot create label {label}: {made.stderr.strip()}")
    res = git_run.run_gh(["issue", "create", "--repo", slug, "--title", title, "--body-file", body_file,
                          "--label", label, "--assignee", "@me"], stdin=subprocess.DEVNULL)
    number = res.stdout.strip().rsplit("/", 1)[-1]
    if res.returncode != 0 or not number.isdigit():
        raise ValueError(f"ISSUE=unknown: gh issue create did not confirm ({res.stderr.strip() or res.stdout.strip()}); "
                         "check the repo's issues before filing again")
    print(f"ISSUE={repo}#{number} url={res.stdout.strip()}")
    return int(number)


# ---- the commands --------------------------------------------------------------

def _plan_path(args: argparse.Namespace) -> Path:
    return Path(args.plan_file) if args.plan_file else chief_plan.plan_file()


def cmd_queue(args: argparse.Namespace) -> int:
    return queue_refs(_plan_path(args), args.refs, args.where, model=args.model, weight=args.weight,
                      after=args.after)


def cmd_file_queue(args: argparse.Namespace) -> int:
    path = _plan_path(args)
    extra = Path(args.brief_extra).read_text(encoding="utf-8") if args.brief_extra else ""
    if not Path(args.body_file).is_file():
        raise ValueError(f"nothing filed: no body file at {args.body_file}")
    if args.where != ONLY:  # everything that can refuse is checked before the issue exists
        read_tail(path)
        chief_plan.load(path)
        if args.after:
            chief_plan.parse_after(args.after)
    number = create_issue(args.repo, args.title, args.body_file, args.label)
    if args.where == ONLY:
        print("PLAN=not-queued reason=where-only")
        return 0
    ref = f"{args.repo}#{number}"
    try:
        code = queue_refs(path, [ref], args.where, model=args.model, weight=args.weight, after=args.after,
                          extra=extra)
    except (OSError, ValueError) as exc:
        print(f"QUEUE_REFUSED={ref} reason={exc}")
        code = 1
    if code:
        print(f"TRY=chief_ops.py queue {ref} --where {args.where} (the issue is filed; never file it again)")
    return code


def _add_row_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--weight", default=None, choices=chief_plan.WEIGHTS,
                        help="admission weight; default from the repo, brief and labels")
    parser.add_argument("--after", default=None,
                        help="more conditions beside no-lane:<repo>: <repo>#<N> and/or no-lane:<repo>")
    parser.add_argument("--plan-file", default=None, help="override the plan path (tests)")


def add_parser(sub: argparse._SubParsersAction) -> None:
    q = sub.add_parser("queue", help="brief and queue filed issues (the Board's 'Queue from the Board' message)")
    q.add_argument("refs", nargs="+", help="<repo>#<number> ...")
    q.add_argument("--where", choices=(BACK, FRONT), default=BACK)
    q.add_argument("--model", default=DEFAULT_MODEL, choices=chief_plan.MODELS)
    _add_row_args(q)
    q.set_defaults(func=cmd_queue)

    f = sub.add_parser("file-queue", help="create an issue, then brief, queue and place it")
    f.add_argument("repo")
    f.add_argument("--title", required=True)
    f.add_argument("--body-file", required=True)
    f.add_argument("--label", required=True, choices=tuple(TYPE_LABELS))
    f.add_argument("--model", required=True, choices=chief_plan.MODELS)
    f.add_argument("--brief-extra", default=None, help="file whose text joins the brief's 'This run'")
    f.add_argument("--where", choices=(BACK, FRONT, ONLY), default=BACK,
                   help="only: file the issue without queueing it")
    _add_row_args(f)
    f.set_defaults(func=cmd_file_queue)
