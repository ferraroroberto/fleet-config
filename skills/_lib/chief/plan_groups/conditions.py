"""What clears a held plan row: `<repo>#<N>`, `machine:<name>`, `date:<YYYY-MM-DD>`, `owner-check` or `children`.

Every form is one the writer can evaluate, so a held row clears itself. Free text is refused: a
condition nobody can check is a row that waits forever. Imports nothing from the chief, so
`chief_plan` can validate with it.
"""

from __future__ import annotations

import re
from datetime import date

OWNER_CHECK = "owner-check"
CHILDREN = "children"
MACHINE = "machine:"
DATE = "date:"

_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*#[1-9][0-9]*")
_MACHINE = re.compile(r"machine:[A-Za-z0-9][A-Za-z0-9-]{0,62}")
_DATE = re.compile(r"date:(\d{4}-\d{2}-\d{2})")


def is_ref(value: str) -> bool:
    return bool(_REF.fullmatch(value))


def is_gate(value: object) -> bool:
    """Whether `value` can hold a `blocked-by` row: an issue, a machine or a date."""
    if not isinstance(value, str):
        return False
    if is_ref(value) or _MACHINE.fullmatch(value):
        return True
    match = _DATE.fullmatch(value)
    if not match:
        return False
    try:
        date.fromisoformat(match.group(1))
    except ValueError:
        return False
    return True


def is_condition(value: object) -> bool:
    return value in (OWNER_CHECK, CHILDREN) or is_gate(value)


def parse(spec: str) -> str:
    """`spec` trimmed, or ValueError naming the accepted forms."""
    value = spec.strip()
    if not is_condition(value):
        raise ValueError(f"unknown condition {spec!r}; use <repo>#<N>, machine:<name>, date:<YYYY-MM-DD>, "
                         f"{OWNER_CHECK} or {CHILDREN}")
    return value


def for_kind(kind: str, blocker: str) -> str:
    """What clears a row parked as `kind`."""
    return {"owner": OWNER_CHECK, "umbrella": CHILDREN}.get(kind) or blocker


def kind_spec(clears: str) -> str:
    """The `--kind` a `--clears` implies."""
    return {OWNER_CHECK: "owner", CHILDREN: "umbrella"}.get(clears) or f"blocked-by {clears}"
