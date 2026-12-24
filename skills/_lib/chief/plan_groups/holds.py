"""Why a plan row is held and what clears it: the `kind`, `reason` and `clears` a held row must carry.

Pure on one row, except `owner_label_state`. `chief_plan` applies it to every `add` and `set`.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from . import conditions
from .status import WAITING, QueueStatus

# Why a row is `parked`. Only `owner` rows are the owner's to act on, and they
# ride the `needs-owner` label into the Board's "Waiting for start".
PARKED_KINDS = ("owner", "umbrella", "blocked-by")
_HOLD_FIELDS = ("kind", "blocked_by", "reason", "clears", "live")


def release(row: Dict[str, Any]) -> None:
    """Drop everything that says why the row was held."""
    for name in _HOLD_FIELDS:
        row.pop(name, None)


def parse_kind(spec: str) -> Tuple[str, str]:
    """`owner` | `umbrella` | `blocked-by <gate>` -> (kind, blocked_by or ""). A gate is `<repo>#<N>`,
    `machine:<name>` or `date:<YYYY-MM-DD>`."""
    kind, _, rest = spec.strip().partition(" ")
    rest = rest.strip()
    if kind not in PARKED_KINDS:
        raise ValueError(f"unknown kind {spec!r}; use owner, umbrella or 'blocked-by <repo>#<N>'")
    if kind == "blocked-by":
        if not rest:
            raise ValueError("blocked-by needs the blocking issue: --kind 'blocked-by <repo>#<N>'")
        if conditions.is_gate(rest):
            return kind, rest
        raise ValueError(f"blocked-by needs <repo>#<N>, machine:<name> or date:<YYYY-MM-DD>, got {rest!r}")
    if rest:
        raise ValueError(f"kind {kind!r} takes no argument, got {rest!r}")
    return kind, ""


def owner_label_state(ref: str) -> Optional[bool]:
    """Whether the issue carries `needs-owner`; None when GitHub could not say.

    One `gh` read per owner-kind write: the label is what puts the item in the
    Board's "Waiting for start", so a kind that disagrees with it is the drift
    this check exists to stop. Tests replace this function.
    """
    from owner_check import block, github  # lazy: only an owner-kind write needs gh
    repo, _, number = ref.partition("#")
    try:
        issue = github.fetch_issue(repo, int(number))
    except github.GhError:
        return None
    return block.LABELS["before-start"] in issue["labels"]


def _kind_for(kind: Optional[str], clears: Optional[str]) -> Optional[str]:
    """The `--kind` to apply: the one given, or the one `--clears` implies. The two must agree."""
    if not clears:
        return kind
    implied = conditions.kind_spec(conditions.parse(clears))
    if not kind or kind.strip() == "blocked-by":
        return implied if not kind or implied.startswith("blocked-by") else kind
    if parse_kind(kind) != parse_kind(implied):
        raise ValueError(f"--clears {clears!r} does not match --kind {kind!r}")
    return kind


def apply_hold(row: Dict[str, Any], status: str, kind: Optional[str], reason: Optional[str],
                clears: Optional[str]) -> None:
    """Store why a row is held and what clears it, or drop both when it is not held.

    A parked row takes its kind from `--kind` or `--clears` and refuses to be written without a
    reason. A waiting row's reason is its question; its `--clears` is an extra gate.
    """
    if status == QueueStatus.PARKED:
        _apply_kind(row, status, _kind_for(kind, clears))
        row["clears"] = conditions.for_kind(row["kind"], row.get("blocked_by") or "")
        if reason:
            row["reason"] = reason
        if not row.get("reason"):
            raise ValueError('parked needs a reason: --reason "<one line: why it is held>"')
        return
    if reason or (clears and status != WAITING):
        raise ValueError(f"--reason and --clears only apply to a held item, not {status!r}")
    was_parked = bool(row.get("kind"))
    _apply_kind(row, status, kind)
    if was_parked or clears or status != WAITING:
        release(row)
    if clears:
        if not conditions.is_gate(conditions.parse(clears)):
            raise ValueError(f"a waiting item clears on an issue, a machine or a date, not {clears!r}")
        row["clears"] = clears.strip()


def _apply_kind(row: Dict[str, Any], status: str, kind: Optional[str]) -> None:
    """Stamp or drop a row's parked kind so it always matches its status.

    A `parked` status needs a kind, passed now or already on the row. Leaving
    `parked` drops it. An `owner` kind is refused unless the issue already carries
    `needs-owner`, because that label is the Board's only owner list.
    """
    if status != QueueStatus.PARKED:
        if kind:
            raise ValueError(f"--kind only applies to a parked item, not {status!r}")
        row.pop("kind", None)
        row.pop("blocked_by", None)
        return
    if not kind and not row.get("kind"):
        raise ValueError("parked needs a kind: --kind owner (the owner's step; the issue must carry "
                         "needs-owner via owner_check mark), --kind umbrella (kept open on purpose) "
                         "or --kind 'blocked-by <repo>#<N>'")
    if not kind:
        return
    parsed, blocker = parse_kind(kind)
    if parsed == "owner":
        ref = f"{row['repo']}{row['ref']}"
        state = owner_label_state(ref)
        if state is None:
            raise ValueError(f"could not confirm {ref} carries needs-owner (GitHub unreadable); "
                             "not written")
        if not state:
            raise ValueError(f"{ref} has no needs-owner label, so it would not reach Waiting for "
                             f'start: run `owner_check mark {ref} --kind before-start --reason "..." '
                             '--try "..." --run "<where>: <command|URL|screen>" --expect "..."` first')
    row["kind"] = parsed
    if blocker:
        row["blocked_by"] = blocker
    else:
        row.pop("blocked_by", None)
