"""Drain's ledger of its own refs, and the queued rows it can never start for want of a brief.

`drain`, `slots-idle`, `plan add`/`set` and `plan audit` all read the one rule here: a queued hand
row needs a brief file that can be loaded; a row drain added gets a generic one at dispatch.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import chief_plan
from fleet_core.hooks_state import state_dir

from .. import dispatch

LEDGER_FILENAME = "chief-drain.json"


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


def brief_unreadable(path: str) -> Optional[str]:
    """The `reason=` text when the brief file cannot be loaded for dispatch; None when it can."""
    try:
        dispatch.load_dispatch_brief(path)
    except ValueError as exc:
        return f"brief-unreadable ({exc})"
    return None


def own_refs() -> Set[str]:
    """Drain's own refs, lowercased: those rows get a generic brief at dispatch, so need none of their own."""
    return {ref.lower() for ref in load_ledger(ledger_file())}


def no_brief_refs(doc: Dict[str, Any], known: Set[str]) -> List[str]:
    """Queued hand rows drain will never start: no brief, or one that cannot be read."""
    return [f"{row['repo']}{row['ref']}" for row in doc["queue"]
            if row["status"] == chief_plan.QueueStatus.QUEUED
            and f"{row['repo']}{row['ref']}".lower() not in known
            and (not row.get("brief") or brief_unreadable(row["brief"]))]


def no_brief_line(plan_path: Path) -> str:
    """The `NO_BRIEF=` line for the stored plan; an unreadable plan or ledger is `unknown`, never 0."""
    try:
        refs = no_brief_refs(chief_plan.load(plan_path), own_refs())
    except (ValueError, OSError) as exc:
        return f"NO_BRIEF=unknown reason=state-unreadable ({exc})"
    return f"NO_BRIEF={len(refs)} refs={','.join(refs)}" if refs else "NO_BRIEF=0"
