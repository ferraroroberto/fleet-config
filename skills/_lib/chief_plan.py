"""The chief's structured backlog plan -- the writer.

The Board's "Chief's plan" card renders what the chief
intends to do next: the live lanes, the ordered queue and what is waiting on
The owner. The handover log (`chief-handover.md`) carries the same intent as
prose for the chief itself; this file carries it as data for a parser. The
format is one contract, documented in `docs/chief-plan.md` -- this module is
its only writer, and `chief_ops.py plan ...` is the only way the chief calls it.

Every write is a locked read-modify-write: load, apply one mutation, validate
the *whole* document, then replace the file atomically (temp file +
`os.replace`, `state_rows.write_rows`). A mutation that would leave an
invalid document raises before anything is written, so the reader never sees
a half-applied or malformed plan. A file this writer cannot parse is refused
too, never silently overwritten -- `plan clear` is the explicit reset.

The writer is deliberately stricter than the readers: it writes only v1's
known fields, single-line strings, and the enumerated statuses. Readers are
tolerant of all of that (unknown fields, unknown statuses) so a future writer
can add to v1 without breaking an older card.

stdlib only.
"""

from __future__ import annotations

import json
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Collection, Dict, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chief import journal  # noqa: E402
from chief.models import DISPATCH_MODELS as MODELS  # noqa: E402
from chief.plan_groups import conditions, facts, history, holds, reconcile  # noqa: E402
from chief.plan_groups.holds import PARKED_KINDS  # noqa: E402
from chief.plan_groups.status import FINAL, QueueStatus  # noqa: E402
from fleet_core.hooks_state import state_dir  # noqa: E402
from fleet_core.state_rows import iso_z, state_lock, utc_now, write_rows  # noqa: E402

STATE_FILENAME = "chief-plan.json"
VERSION = 1

LANE_STATUSES = ("building", "gate", "idle", "waiting")


QUEUE_STATUSES = tuple(status.value for status in QueueStatus)
# "One short line" -- long enough for a real title, short enough for a phone chip row.
MAX_TEXT = 200
# A question's prose (question, detail, recommendation) is still one line, but
# it is read on the Board's answer sheet, not in a chip row.
MAX_PROSE = 1000
MAX_LABEL = 80
MAX_OPTIONS = 4

TOP_FIELDS = {"version", "updated_at", "lanes", "queue", "waiting_on_roberto"}
LANE_FIELDS = {"repo", "session", "item", "status", "model"}
QUEUE_FIELDS = {"repo", "ref", "title", "status", "note", "model", "kind", "blocked_by", "brief", "after",
                "trigger", "weight", "reason", "clears", "live", "children",
                "closed_at"}
# A row's admission weight (`chief/admission.py`): heavy rows share the heavy slots.
HEAVY, LIGHT = "heavy", "light"
WEIGHTS = (HEAVY, LIGHT)
# The drain trigger that queued a row; the Board's plan card shows it ("by label", ...).
TRIGGERS = ("label", "ci", "schedule")
WAITING_FIELDS = {"text", "ref", "id", "repo", "question", "detail", "recommendation",
                  "options", "multi", "asked_at"}
OPTION_FIELDS = {"label", "description", "recommended"}
# Optional at the top level and dropped when empty, so a plan with no reminder is
# exactly the shape a writer without reminders accepts.
REMINDERS = "reminders"
REMINDER_FIELDS = {"id", "ref", "when", "note", "set_at", "fired_at"}
# A fired row only proves the reminder was delivered; past this it is dropped on the next add.
FIRED_REMINDER_KEEP = timedelta(days=14)
AFTER_JOB = "after-job:"

_LOCAL_REF = re.compile(r"#[1-9][0-9]*")
# A lane that runs a skill (an upstream-sync run) has no issue, so its `item` names the skill.
_SKILL_ITEM = re.compile(r"skill:[a-z0-9][a-z0-9-]{0,63}")
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_QUALIFIED_REF = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)(#[1-9][0-9]*)")
_NO_LANE = re.compile(r"no-lane:([A-Za-z0-9][A-Za-z0-9._-]*)")
_ISO_Z = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# Letter-first, so `unwait <key>` can still tell an id from a 1-based index.
_ID = re.compile(r"[a-z][a-z0-9-]{0,31}")
_AUTO_ID = re.compile(r"q([1-9][0-9]*)")
_REMINDER_ID = re.compile(r"[0-9a-f]{32}")
# The launcher's own Job-id rule, at most 64 characters.
_JOB_ID = re.compile(r"(?=.{1,64}\Z)[a-z0-9]+(?:-[a-z0-9]+)*")


def plan_file() -> Path:
    """`~/.claude/hooks/state/chief-plan.json`, honouring `CLAUDE_HOOKS_STATE_DIR`."""
    return state_dir() / STATE_FILENAME


def empty_plan() -> Dict[str, Any]:
    return {"version": VERSION, "updated_at": "", "lanes": [], "queue": [],
            "waiting_on_roberto": [], history.HISTORY: []}


# ---- validation --------------------------------------------------------------

def _check_text(errors: List[str], where: str, value: Any, *, required: bool,
                limit: int = MAX_TEXT) -> None:
    if not isinstance(value, str):
        errors.append(f"{where}: must be a string")
        return
    if required and not value.strip():
        errors.append(f"{where}: must not be empty")
    if _CONTROL.search(value):
        errors.append(f"{where}: must be one line with no control characters")
    if len(value) > limit:
        errors.append(f"{where}: longer than {limit} characters")


def _check_fields(errors: List[str], where: str, row: Any, allowed: set, required: set) -> bool:
    if not isinstance(row, dict):
        errors.append(f"{where}: must be an object")
        return False
    unknown = sorted(set(row) - allowed)
    if unknown:
        errors.append(f"{where}: unknown field(s) {', '.join(unknown)}")
    missing = sorted(required - set(row))
    if missing:
        errors.append(f"{where}: missing field(s) {', '.join(missing)}")
    return True


def _check_repo(errors: List[str], where: str, value: Any) -> None:
    if not isinstance(value, str) or not _REPO.fullmatch(value):
        errors.append(f"{where}: must be a repo name")


def _check_model(errors: List[str], where: str, row: Dict[str, Any]) -> None:
    if "model" in row and row["model"] not in MODELS:
        errors.append(f"{where}.model: must be one of {', '.join(MODELS)}")


def validate(doc: Any) -> List[str]:
    """Every reason `doc` is not a v1 plan this writer may publish; empty = valid."""
    errors: List[str] = []
    if not _check_fields(errors, "plan", doc, TOP_FIELDS | {REMINDERS, history.HISTORY}, TOP_FIELDS):
        return errors
    if doc.get("version") != VERSION:
        errors.append(f"version: must be {VERSION}")
    stamp = doc.get("updated_at")
    if not isinstance(stamp, str) or not _ISO_Z.fullmatch(stamp):
        errors.append("updated_at: must be a UTC timestamp like 2026-09-26T14:40:00Z")
    for key in ("lanes", "queue", "waiting_on_roberto", REMINDERS, history.HISTORY):
        if key in doc and not isinstance(doc[key], list):
            errors.append(f"{key}: must be a list")
    if errors:
        return errors

    lane_repos = set()
    for i, lane in enumerate(doc["lanes"]):
        where = f"lanes[{i}]"
        if not _check_fields(errors, where, lane, LANE_FIELDS, {"repo", "status"}):
            continue
        _check_repo(errors, f"{where}.repo", lane.get("repo"))
        if lane.get("repo") in lane_repos:
            errors.append(f"{where}: a second lane for {lane.get('repo')}")
        lane_repos.add(lane.get("repo"))
        if lane.get("status") not in LANE_STATUSES:
            errors.append(f"{where}.status: must be one of {', '.join(LANE_STATUSES)}")
        if "session" in lane:
            _check_text(errors, f"{where}.session", lane["session"], required=False)
        item = lane.get("item", "")
        if item and (not isinstance(item, str)
                     or not (_LOCAL_REF.fullmatch(item) or _SKILL_ITEM.fullmatch(item))):
            errors.append(f"{where}.item: must be #N, skill:<name> or empty")
        _check_model(errors, where, lane)

    # One ref is on the plan once, whichever list holds it.
    seen = set()
    listed = [(f"{name}[{i}]", row) for name in ("queue", history.HISTORY) for i, row in enumerate(doc.get(name, []))]
    for where, row in listed:
        if not _check_fields(errors, where, row, QUEUE_FIELDS,
                             {"repo", "ref", "title", "status"}):
            continue
        _check_repo(errors, f"{where}.repo", row.get("repo"))
        ref = row.get("ref")
        if not isinstance(ref, str) or not _LOCAL_REF.fullmatch(ref):
            errors.append(f"{where}.ref: must be #N")
        key = (row.get("repo"), ref)
        if key in seen:
            errors.append(f"{where}: {row.get('repo')}{ref} is already queued")
        seen.add(key)
        _check_text(errors, f"{where}.title", row.get("title"), required=True)
        if row.get("status") not in QUEUE_STATUSES:
            errors.append(f"{where}.status: must be one of {', '.join(QUEUE_STATUSES)}")
        if "note" in row:
            _check_text(errors, f"{where}.note", row["note"], required=False)
        _check_model(errors, where, row)
        _check_kind(errors, where, row)
        _check_dispatch_fields(errors, where, row)
        if "closed_at" in row and not _is_stamp(row["closed_at"]):
            errors.append(f"{where}.closed_at: must be a UTC timestamp like 2026-09-26T14:40:00Z")
    for i, row in enumerate(doc.get(history.HISTORY, [])):
        if isinstance(row, dict) and row.get("status") not in tuple(FINAL):
            errors.append(f"{history.HISTORY}[{i}].status: must be one of {', '.join(sorted(FINAL))}")

    ids: set = set()
    for i, row in enumerate(doc["waiting_on_roberto"]):
        where = f"waiting_on_roberto[{i}]"
        if not _check_fields(errors, where, row, WAITING_FIELDS, {"text"}):
            continue
        _check_waiting(errors, where, row, ids)
    _check_reminders(errors, doc.get(REMINDERS, []))
    return errors


def _check_reminders(errors: List[str], rows: List[Any]) -> None:
    ids: set = set()
    for i, row in enumerate(rows):
        where = f"{REMINDERS}[{i}]"
        if not _check_fields(errors, where, row, REMINDER_FIELDS, REMINDER_FIELDS - {"fired_at"}):
            continue
        key = row.get("id")
        if not isinstance(key, str) or not _REMINDER_ID.fullmatch(key):
            errors.append(f"{where}.id: must be 32 lowercase hex characters")
        elif key in ids:
            errors.append(f"{where}.id: {key} is already used by another reminder")
        else:
            ids.add(key)
        ref = row.get("ref")
        if not isinstance(ref, str) or not _QUALIFIED_REF.fullmatch(ref):
            errors.append(f"{where}.ref: must be repo#N")
        _check_text(errors, f"{where}.note", row.get("note"), required=True)
        when = row.get("when")
        try:
            canonical = isinstance(when, str) and parse_when(when) == when
        except ValueError:
            canonical = False
        if not canonical:
            errors.append(f"{where}.when: must be a UTC timestamp like 2026-09-26T14:40:00Z or after-job:<job id>")
        for name in ("set_at", "fired_at"):
            if name in row and not _is_stamp(row[name]):
                errors.append(f"{where}.{name}: must be a UTC timestamp like 2026-09-26T14:40:00Z")


def _check_kind(errors: List[str], where: str, row: Dict[str, Any]) -> None:
    """A row's optional parked `kind` and, for `blocked-by`, the issue it waits on."""
    kind = row.get("kind")
    blocker = row.get("blocked_by")
    if "kind" in row and kind not in PARKED_KINDS:
        errors.append(f"{where}.kind: must be one of {', '.join(PARKED_KINDS)}")
    if kind == "blocked-by":
        if not conditions.is_gate(blocker):
            errors.append(f"{where}.blocked_by: must be repo#N, machine:<name> or date:<YYYY-MM-DD> "
                          "when kind is blocked-by")
    elif "blocked_by" in row:
        errors.append(f"{where}.blocked_by: only allowed when kind is blocked-by")
    for name in ("reason", "live"):
        if name in row:
            _check_text(errors, f"{where}.{name}", row[name], required=True)
    if "clears" in row and not conditions.is_condition(row["clears"]):
        errors.append(f"{where}.clears: must be a condition the writer can check")
    if "children" in row:
        _check_text(errors, f"{where}.children", row["children"], required=True, limit=MAX_PROSE)
        if not all(_QUALIFIED_REF.fullmatch(child) for child in str(row["children"]).split()):
            errors.append(f"{where}.children: must be repo#N refs")


def _check_dispatch_fields(errors: List[str], where: str, row: Dict[str, Any]) -> None:
    """A row's optional `brief` path, `after` conditions, `trigger` and `weight`, which `chief_ops.py drain`
    writes or reads."""
    if "weight" in row and row["weight"] not in WEIGHTS:
        errors.append(f"{where}.weight: must be one of {', '.join(WEIGHTS)}")
    if "trigger" in row and row["trigger"] not in TRIGGERS:
        errors.append(f"{where}.trigger: must be one of {', '.join(TRIGGERS)}")
    if "brief" in row:
        _check_text(errors, f"{where}.brief", row["brief"], required=True)
    if "after" in row:
        _check_text(errors, f"{where}.after", row["after"], required=True)
        if isinstance(row["after"], str) and row["after"].strip():
            try:
                normalized = parse_after(row["after"])
            except ValueError as exc:
                errors.append(f"{where}.after: {exc}")
            else:
                if normalized != row["after"]:
                    errors.append(f"{where}.after: must be single-space-separated conditions")


def _check_waiting(errors: List[str], where: str, row: Dict[str, Any], ids: set) -> None:
    """One waiting item: v1's `text`/`ref` plus the structured question."""
    _check_text(errors, f"{where}.text", row.get("text"), required=True)
    ref = row.get("ref", "")
    ref_match = _QUALIFIED_REF.fullmatch(ref) if isinstance(ref, str) else None
    if ref and not ref_match:
        errors.append(f"{where}.ref: must be repo#N or empty")
    if "id" in row:
        if not isinstance(row["id"], str) or not _ID.fullmatch(row["id"]):
            errors.append(f"{where}.id: must be a lowercase letter then up to 31 "
                          "letters, digits or hyphens")
        elif row["id"] in ids:
            errors.append(f"{where}.id: {row['id']} is already used by another waiting item")
        else:
            ids.add(row["id"])
    if "asked_at" in row and not (isinstance(row["asked_at"], str)
                                  and _ISO_DATE.fullmatch(row["asked_at"])):
        errors.append(f"{where}.asked_at: must be YYYY-MM-DD")
    if "repo" in row:
        _check_repo(errors, f"{where}.repo", row["repo"])
        if ref_match and row["repo"] != ref_match.group(1):
            errors.append(f"{where}.repo: {row['repo']} does not match ref {ref}")
    for key in ("question", "detail", "recommendation"):
        if key in row:
            _check_text(errors, f"{where}.{key}", row[key], required=True, limit=MAX_PROSE)
    multi = row.get("multi", False)
    if not isinstance(multi, bool):
        errors.append(f"{where}.multi: must be true or false")
    if "options" not in row:
        if multi is True:
            errors.append(f"{where}.multi: needs options to choose from")
        return
    options = row["options"]
    if not isinstance(options, list):
        errors.append(f"{where}.options: must be a list")
        return
    if len(options) > MAX_OPTIONS:
        errors.append(f"{where}.options: at most {MAX_OPTIONS} options, got {len(options)}")
    labels: set = set()
    recommended = 0
    for j, option in enumerate(options):
        at = f"{where}.options[{j}]"
        if not _check_fields(errors, at, option, OPTION_FIELDS, {"label"}):
            continue
        label = option.get("label")
        _check_text(errors, f"{at}.label", label, required=True, limit=MAX_LABEL)
        if isinstance(label, str) and label.strip():
            if label in labels:
                errors.append(f"{at}.label: {label!r} is already an option")
            labels.add(label)
        if "description" in option:
            _check_text(errors, f"{at}.description", option["description"], required=False)
        if "recommended" in option:
            if not isinstance(option["recommended"], bool):
                errors.append(f"{at}.recommended: must be true or false")
            elif option["recommended"]:
                recommended += 1
    if recommended > 1 and multi is not True:
        errors.append(f"{where}.options: {recommended} options are recommended; "
                      "at most one unless multi is true")


# ---- load / write ------------------------------------------------------------

def load(path: Path) -> Dict[str, Any]:
    """The current plan, finished rows in `history`; a missing file is the empty plan.

    Raises ValueError for a file that exists but is not a valid v1 plan -- the
    writer refuses to build on it rather than overwrite it silently.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return empty_plan()
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path.name} is not valid JSON ({exc}); `plan clear` resets it") from exc
    problems = validate(doc)
    if problems:
        raise ValueError(f"{path.name} is not a valid v1 plan ({problems[0]}); "
                         "`plan clear` resets it")
    history.split(doc)
    return doc


def update(
    path: Path,
    mutate: Callable[[Dict[str, Any]], None],
    *,
    now: Optional[datetime] = None,
    reset: bool = False,
    known: Optional[facts.Facts] = None,
    also: Collection[str] = (),
    changes: Optional[List[reconcile.Change]] = None,
    actor: Optional[str] = None,
) -> Dict[str, Any]:
    """Apply one mutation under the state lock and publish the result atomically.

    Every write also settles each row against its live state (`plan_groups.reconcile`). That state is
    read before the lock is taken (`known` when the caller already has it, `also` for refs the mutation
    is about to add), and the rows are judged again on the document loaded under the lock. Each row
    moved is journalled as `actor`'s once the plan is written, and appended to `changes`.

    Nothing is written unless the mutated document validates. `reset` starts
    from the empty plan instead of loading (the `clear` escape hatch for a
    file this writer cannot parse).
    """
    if known is None:
        known = facts.gather(empty_plan() if reset else load(path), also)
    with state_lock(path):
        doc = empty_plan() if reset else load(path)
        mutate(doc)
        # One time for the file, the rows this write finishes and their journal lines.
        moment = now or utc_now()
        doc["updated_at"] = iso_z(moment)
        moved = reconcile.reconcile(doc, known, doc["updated_at"])
        problems = validate(doc)
        if problems:
            raise ValueError("; ".join(problems))
        write_rows(path, doc)
    for change in moved:
        journal.log_transition(journal.journal_for_plan(path), change.kind, change.text, change.ref,
                               actor=actor, now=moment)
    if changes is not None:
        changes.extend(moved)
    return doc


def refresh(path: Path, *, write: bool = True, known: Optional[facts.Facts] = None,
            actor: Optional[str] = None) -> Tuple[Dict[str, Any], List[reconcile.Change], facts.Facts]:
    """Settle the plan against its live state with no other change: `(plan, rows moved, facts)`.

    A plan already settled is not rewritten, so `updated_at` still says when it last changed.
    `write=False` returns the settled plan without storing it.
    """
    doc = load(path)
    known = facts.gather(doc) if known is None else known
    before = json.dumps(doc)
    moved = reconcile.reconcile(doc, known)
    if not write or json.dumps(doc) == before:
        return doc, moved, known
    moved = []
    doc = update(path, lambda _doc: None, known=known, changes=moved, actor=actor)
    return doc, moved, known


# ---- mutations (pure, on a loaded document) ----------------------------------

def split_ref(ref: str) -> Tuple[str, str]:
    """`repo#N` -> (`repo`, `#N`)."""
    match = _QUALIFIED_REF.fullmatch(ref.strip())
    if not match:
        raise ValueError(f"expected <repo>#<number>, got {ref!r}")
    return match.group(1), match.group(2)


def _locate(doc: Dict[str, Any], ref: str) -> Tuple[List[Dict[str, Any]], int]:
    """The list holding `ref`, the queue or the history, and its index there."""
    repo, local = split_ref(ref)
    for rows in (doc["queue"], doc.get(history.HISTORY, [])):
        for i, row in enumerate(rows):
            if row["repo"] == repo and row["ref"] == local:
                return rows, i
    raise ValueError(f"{ref} is not in the queue")


def _set_model(row: Dict[str, Any], model: Optional[str]) -> None:
    """`None` leaves the row's model alone, `""` clears it, anything else must be in MODELS."""
    if model is None:
        return
    if not model:
        row.pop("model", None)
    elif model in MODELS:
        row["model"] = model
    else:
        raise ValueError(f"--model must be one of {', '.join(MODELS)} (\"\" clears it), got {model!r}")


def set_lane(doc: Dict[str, Any], repo: str, status: str,
             item: Optional[str] = None, session: Optional[str] = None,
             model: Optional[str] = None) -> None:
    """Upsert the lane for `repo` (one lane per repo).

    `item` and `session` are replaced with the row; the lane's model outlives a
    status change, so an omitted `model` keeps it and `""` clears it.
    """
    existing = next((i for i, lane in enumerate(doc["lanes"]) if lane["repo"] == repo), None)
    lane: Dict[str, Any] = {"repo": repo, "status": status}
    if item:
        lane["item"] = item
    if session:
        lane["session"] = session
    if existing is not None and "model" in doc["lanes"][existing]:
        lane["model"] = doc["lanes"][existing]["model"]
    _set_model(lane, model)
    if existing is None:
        doc["lanes"].append(lane)
    else:
        doc["lanes"][existing] = lane


def drop_lane(doc: Dict[str, Any], repo: str) -> None:
    kept = [lane for lane in doc["lanes"] if lane["repo"] != repo]
    if len(kept) == len(doc["lanes"]):
        raise ValueError(f"no lane for {repo}")
    doc["lanes"] = kept


def _require_question(doc: Dict[str, Any], ref: str) -> None:
    """A row may wait on the owner only while an open `plan ask` question names it.

    A bare `waiting-roberto` status renders on the Board as "waiting on you" with
    nothing to answer. Enforced by the mutations, not `validate()`, so a plan file
    written before the rule still loads.
    """
    repo, local = split_ref(ref)
    qualified = f"{repo}{local}"
    if not any(row.get("question") and row.get("ref") == qualified for row in doc["waiting_on_roberto"]):
        raise ValueError(
            f"{qualified} can wait on the owner only behind an answerable question: run "
            f'`plan ask "<question>" --ref {qualified} --detail "..." --recommend "..." '
            f'[--option "Label::description" ...]` first, then set waiting-roberto')


def parse_after(spec: str) -> str:
    """`"repo#N no-lane:repo"` -> the conditions, single-space separated.

    Each condition is `repo#N` (that issue is merged or closed) or `no-lane:<repo>`
    (no live worker session in that repo). Commas also separate. All must hold.
    """
    tokens = spec.replace(",", " ").split()
    if not tokens:
        raise ValueError("needs at least one condition")
    for token in tokens:
        if not (_QUALIFIED_REF.fullmatch(token) or _NO_LANE.fullmatch(token)):
            raise ValueError(f"unknown condition {token!r}; use <repo>#<N> or no-lane:<repo>")
    return " ".join(tokens)


def _set_weight(row: Dict[str, Any], weight: Optional[str]) -> None:
    """`None` leaves the row's weight alone, `""` clears it (back to the default), else one of WEIGHTS."""
    if weight is None:
        return
    if not weight:
        row.pop("weight", None)
    elif weight in WEIGHTS:
        row["weight"] = weight
    else:
        raise ValueError(f"--weight must be one of {', '.join(WEIGHTS)} (\"\" clears it), got {weight!r}")


def _set_dispatch_fields(row: Dict[str, Any], brief: Optional[str], after: Optional[str]) -> None:
    """`None` leaves a field alone, `""` clears it; `after` is normalized."""
    if brief is not None:
        if brief.strip():
            row["brief"] = brief.strip()
        else:
            row.pop("brief", None)
    if after is not None:
        if after.strip():
            row["after"] = parse_after(after)
        else:
            row.pop("after", None)


def _child_refs(doc: Dict[str, Any], parent: str, children: str) -> List[str]:
    """The qualified refs in `--children`, each checked so the expansion is all-or-nothing."""
    refs: List[str] = []
    for token in children.replace(",", " ").split():
        repo, local = split_ref(token)
        refs.append(f"{repo}{local}")
    if not refs:
        raise ValueError("--children needs at least one <repo>#<N>")
    queued = {f"{row['repo']}{row['ref']}".lower() for row in history.all_rows(doc)}
    seen: Set[str] = set()
    for child in refs:
        if child.lower() == parent.lower():
            raise ValueError(f"{child} cannot be a child of itself")
        if child.lower() in seen:
            raise ValueError(f"{child} is named twice in --children")
        if child.lower() in queued:
            raise ValueError(f"{child} is already on the plan")
        seen.add(child.lower())
    return refs


def add_item(doc: Dict[str, Any], ref: str, title: str, status: str = QueueStatus.QUEUED,
             note: Optional[str] = None, at: Optional[int] = None,
             model: Optional[str] = None, kind: Optional[str] = None,
             brief: Optional[str] = None, after: Optional[str] = None,
             children: Optional[str] = None, trigger: Optional[str] = None,
             weight: Optional[str] = None, reason: Optional[str] = None,
             clears: Optional[str] = None) -> None:
    """Queue `ref`; `at` is a 1-based position (default: the end). `trigger` names the drain
    trigger that queued it (`TRIGGERS`); `weight` is its admission weight (`WEIGHTS`).

    `children` (`<repo>#<N>,...`) is an umbrella or wave expansion: each child is also queued, in
    order straight after `ref`, as `queued` with `after no-lane:<its repo>` and the parent's brief
    and model. Then `chief_ops.py drain` finds the next item with no judgment of its own.
    """
    repo, local = split_ref(ref)
    past = next((row for row in doc.get(history.HISTORY, []) if (row["repo"], row["ref"]) == (repo, local)), None)
    if past is not None:
        raise ValueError(f"{repo}{local} is {past['status']} in the plan's history; "
                         f"`plan set {repo}{local} --status queued` puts it back")
    if status == QueueStatus.WAITING_ROBERTO:
        _require_question(doc, ref)
    child_refs = _child_refs(doc, f"{repo}{local}", children) if children is not None else []
    row: Dict[str, Any] = {"repo": repo, "ref": local, "title": title, "status": status}
    holds.apply_hold(row, status, kind, reason, clears)
    if child_refs:
        row["children"] = " ".join(child_refs)
    if note:
        row["note"] = note
    if trigger:
        if trigger not in TRIGGERS:
            raise ValueError(f"trigger must be one of {', '.join(TRIGGERS)}, got {trigger!r}")
        row["trigger"] = trigger
    _set_model(row, model)
    _set_weight(row, weight)
    _set_dispatch_fields(row, brief, after)
    position =len(doc["queue"]) if at is None else _position(at, len(doc["queue"]) + 1)
    doc["queue"].insert(position, row)
    for offset, child in enumerate(child_refs, start=1):
        child_repo, child_local = split_ref(child)
        entry: Dict[str, Any] = {
            "repo": child_repo, "ref": child_local, "title": short_text(f"{title}: {child}"),
            "status": QueueStatus.QUEUED, "note": f"child of {repo}{local}",
        }
        _set_model(entry, model)
        _set_weight(entry, weight)
        _set_dispatch_fields(entry, brief, f"no-lane:{child_repo}")
        doc["queue"].insert(position + offset, entry)


def set_item(doc: Dict[str, Any], ref: str, status: Optional[str] = None,
             note: Optional[str] = None, title: Optional[str] = None,
             model: Optional[str] = None, kind: Optional[str] = None,
             brief: Optional[str] = None, after: Optional[str] = None,
             weight: Optional[str] = None, reason: Optional[str] = None,
             clears: Optional[str] = None, children: Optional[str] = None) -> None:
    """Change an item in place; an empty `note`, `model`, `brief`, `after` or `weight` clears it.

    Setting `status` to `parked` needs a kind and a reason; a row already parked keeps the ones
    it has, which lets a pre-kind row be edited until it is migrated. `children` records an
    umbrella's child issues without queueing them.
    """
    if all(value is None for value in (status, note, title, model, kind, brief, after, weight, reason, clears,
                                       children)):
        raise ValueError("nothing to set: pass --status, --note, --title, --model, --kind, --reason, --clears, "
                         "--children, --brief, --after or --weight")
    rows, index = _locate(doc, ref)
    row = rows[index]
    if status == QueueStatus.WAITING_ROBERTO:
        _require_question(doc, ref)
    if status is not None or kind or reason or clears:
        holds.apply_hold(row, status or row["status"], kind, reason, clears)
    if children is not None:
        row["children"] = " ".join("".join(split_ref(child)) for child in children.replace(",", " ").split())
    _set_model(row, model)
    _set_weight(row, weight)
    _set_dispatch_fields(row, brief, after)
    if status is not None:
        row["status"] = status
    if title is not None:
        row["title"] = title
    if note is not None:
        if note:
            row["note"] = note
        else:
            row.pop("note", None)


def _position(at: int, slots: int) -> int:
    if not 1 <= at <= slots:
        raise ValueError(f"position must be 1..{slots}, got {at}")
    return at - 1


def move_item(doc: Dict[str, Any], ref: str, to: int) -> None:
    """Move an item to 1-based position `to` in the queue; a finished row has no place there."""
    rows, index = _locate(doc, ref)
    if rows is not doc["queue"]:
        raise ValueError(f"{ref} is {rows[index]['status']}, so it has no place in the queue")
    row = rows.pop(index)
    doc["queue"].insert(_position(to, len(doc["queue"]) + 1), row)


def remove_item(doc: Dict[str, Any], ref: str) -> None:
    rows, index = _locate(doc, ref)
    rows.pop(index)


def prune_items(doc: Dict[str, Any], statuses: Sequence[str] = (QueueStatus.MERGED,)) -> int:
    """Drop every row, finished ones included, whose status is in `statuses`; returns how many went.

    Lanes and waiting items are never touched: a lane's `item` is only a `#N`
    pointer, and a question outlives the row it was asked about.
    """
    unknown = sorted(set(statuses) - set(QUEUE_STATUSES))
    if unknown:
        raise ValueError(f"unknown status {unknown[0]!r}; use one of {', '.join(QUEUE_STATUSES)}")
    before = len(history.all_rows(doc))
    for rows in (doc["queue"], doc.get(history.HISTORY, [])):
        rows[:] = [row for row in rows if row["status"] not in statuses]
    return before - len(history.all_rows(doc))


def prune_plan_file(path: Path, statuses: Sequence[str] = (QueueStatus.MERGED,)) -> int:
    """`prune_items` through the locked read-modify-write; the in-process entry for the app.

    Returns the number of rows removed. A plan this writer cannot parse raises
    ValueError rather than being overwritten, like every other verb.
    """
    pruned: List[int] = []
    update(path, lambda doc: pruned.append(prune_items(doc, statuses)))
    return pruned[0]


def _next_id(doc: Dict[str, Any]) -> str:
    """`q<N>`, one past the highest auto id in use, so a cleared id is not reissued
    while a later one is still waiting (an answer for it can't land on a new item)."""
    taken = [int(m.group(1)) for row in doc["waiting_on_roberto"]
             if (m := _AUTO_ID.fullmatch(str(row.get("id", ""))))]
    return f"q{max(taken, default=0) + 1}"


def add_waiting(doc: Dict[str, Any], text: str, ref: Optional[str] = None) -> str:
    """`plan wait`: the text becomes an answerable question; returns its id.

    A plain waiting line had nothing for the owner to answer on the Board's sheet,
    so `wait` is now the shortest `plan ask`. Prefer `ask` with
    `--detail` and `--recommend` for a real decision.
    """
    return add_question(doc, text, ref=ref)


def parse_option(spec: str) -> Dict[str, Any]:
    """`"Label::description"` -> an option; no `::` means a bare label."""
    label, _, description = spec.partition("::")
    option: Dict[str, Any] = {"label": label.strip()}
    if not option["label"]:
        raise ValueError(f"--option needs a label before '::', got {spec!r}")
    if description.strip():
        option["description"] = description.strip()
    return option


def short_text(question: str) -> str:
    """The card line for a question: whitespace collapsed, cut to MAX_TEXT."""
    text = " ".join(question.split())
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1].rstrip() + "\u2026"


def add_question(
    doc: Dict[str, Any],
    question: str,
    *,
    repo: Optional[str] = None,
    ref: Optional[str] = None,
    detail: Optional[str] = None,
    recommendation: Optional[str] = None,
    options: Optional[List[str]] = None,
    recommended: Optional[List[str]] = None,
    multi: bool = False,
    item_id: Optional[str] = None,
    text: Optional[str] = None,
) -> str:
    """Append a structured question for the Board's answer sheet; returns its id.

    `options` are `"Label::description"` specs; `recommended` names option
    labels to mark. `repo` is derived from `ref` when omitted. The shape rules
    (option count, one recommendation unless `multi`, repo/ref agreement,
    unique ids) are `validate()`'s, so they hold for every writer.
    """
    # `asked_at` is the date the Board's "Waiting for start" shows beside the question.
    row: Dict[str, Any] = {"id": item_id or _next_id(doc),
                           "text": short_text(question) if text is None else text,
                           "asked_at": iso_z(utc_now())[:10]}
    if ref:
        row["repo"] = repo or split_ref(ref)[0]
        row["ref"] = ref.strip()
    elif repo:
        row["repo"] = repo
    row["question"] = question.strip()
    if detail:
        row["detail"] = detail.strip()
    if recommendation:
        row["recommendation"] = recommendation.strip()
    parsed = [parse_option(spec) for spec in options or []]
    for label in recommended or []:
        match = [opt for opt in parsed if opt["label"] == label.strip()]
        if not match:
            raise ValueError(f"--recommended {label!r} is not one of the --option labels")
        match[0]["recommended"] = True
    if parsed:
        row["options"] = parsed
    if multi:
        row["multi"] = True
    doc["waiting_on_roberto"].append(row)
    return row["id"]


def clear_waiting(doc: Dict[str, Any], key: str) -> bool:
    """Drop a waiting item by 1-based index, by its id, by its `repo#N` ref, or by exact text.

    Returns False when nothing matches: an instruction typed into the terminal is not a Board
    answer, so `unwait` on it is a no-op for the caller to report, not a failure.
    """
    rows = doc["waiting_on_roberto"]
    if key.isdigit():
        if not 1 <= int(key) <= len(rows):
            return False
        rows.pop(int(key) - 1)
        return True
    kept = [row for row in rows if key not in (row.get("id"), row.get("ref"), row["text"])]
    if len(kept) == len(rows):
        return False
    doc["waiting_on_roberto"] = kept
    return True


# ---- reminders ---------------------------------------------------------------

def parse_stamp(value: str) -> datetime:
    """An ISO time with an explicit offset, as UTC at second precision.

    A time with no offset is refused: the chief reads three clocks, so guessing
    which one a bare time meant would fire the reminder at the wrong hour.
    """
    try:
        moment = datetime.fromisoformat(value)
        if moment.utcoffset() is None:
            raise ValueError("no UTC offset")
        return moment.astimezone(timezone.utc).replace(microsecond=0)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"expected an ISO time with Z or an offset, got {value!r} ({exc})") from exc


def _is_stamp(value: Any) -> bool:
    try:
        return isinstance(value, str) and iso_z(parse_stamp(value)) == value
    except ValueError:
        return False


def parse_when(spec: str) -> str:
    """`--when` in its stored form: `YYYY-MM-DDTHH:MM:SSZ` or `after-job:<job id>`."""
    text = spec.strip()
    if text.startswith(AFTER_JOB):
        if not _JOB_ID.fullmatch(text[len(AFTER_JOB):]):
            raise ValueError(f"after-job needs a Job id (lowercase letters, digits and hyphens), got {spec!r}")
        return text
    return iso_z(parse_stamp(text))


def add_reminder(doc: Dict[str, Any], ref: str, when: str, note: str, now: Optional[datetime] = None) -> str:
    """Store one reminder; returns its id, which is also the id of the event it becomes."""
    moment = now or utc_now()
    repo, local = split_ref(ref)
    row = {"id": uuid.uuid4().hex, "ref": f"{repo}{local}", "when": parse_when(when),
           "note": note.strip(), "set_at": iso_z(moment)}
    kept = [old for old in doc.get(REMINDERS, [])
            if "fired_at" not in old or moment - parse_stamp(old["fired_at"]) <= FIRED_REMINDER_KEEP]
    doc[REMINDERS] = [*kept, row]
    return row["id"]


def drop_reminder(doc: Dict[str, Any], key: str) -> str:
    """Drop the one reminder whose id starts with `key`; returns the full id."""
    rows = doc.get(REMINDERS, [])
    matches = [row["id"] for row in rows if key and row["id"].startswith(key)]
    if len(matches) != 1:
        raise ValueError(f"{key!r} matches {len(matches)} reminders; pass an id from `plan remind --list`")
    kept = [row for row in rows if row["id"] != matches[0]]
    if kept:
        doc[REMINDERS] = kept
    else:
        doc.pop(REMINDERS)
    return matches[0]
