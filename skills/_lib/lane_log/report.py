"""The weekly by-model summary of the finished-lane log, as one markdown table.

Merged lanes only (the log holds nothing else); counts and medians only: no repo, issue number or title appears in the output, so it can go into the
public learning-log digest. Rows from a repo that is not in ``public_repos`` are left out of it, and a
``public_repos`` that could not be read is its own state (``None``), never an empty fleet.

stdlib only.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta
from typing import AbstractSet, Any, Dict, List

from .store import UNKNOWN, parse_ts


def _median(values: List[float]) -> str:
    if not values:
        return "n/a"
    value = statistics.median(values)
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


def rows_since(rows: List[Dict[str, Any]], since: datetime,
               public_repos: AbstractSet[str]) -> List[Dict[str, Any]]:
    """The rows finished at or after ``since`` on a public repo."""
    return [r for r in rows
            if (parse_ts(r["ts"]) or since) >= since and r.get("repo") in public_repos]


def summarize(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One entry per ``agent / model``, most lanes first: counts and medians over its rows."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        key = f"{row.get('agent') or UNKNOWN} / {row.get('model') or UNKNOWN}"
        groups.setdefault(key, []).append(row)
    entries = []
    for key, group in groups.items():
        entries.append({
            "model": key,
            "lanes": len(group),
            "median_minutes": _median([float(r["minutes"]) for r in group
                                       if isinstance(r.get("minutes"), (int, float))]),
            "median_gate_reds": _median([float(r["gate_reds"]) for r in group
                                         if isinstance(r.get("gate_reds"), int)]),
            "median_steers": _median([float(r["steers"]) for r in group
                                      if isinstance(r.get("steers"), int)]),
        })
    return sorted(entries, key=lambda e: (-e["lanes"], e["model"]))


def render(entries: List[Dict[str, Any]], since: datetime, today: datetime) -> str:
    """The summary table as markdown."""
    head = f"### Lanes by model, {since.date().isoformat()} → {today.date().isoformat()}\n"
    if not entries:
        return head + "\nNo finished lanes in the window.\n"
    lines = [head, "| Agent / model | Lanes | Median minutes | Median gate reds | Median steers |",
             "|---|---|---|---|---|"]
    for e in entries:
        lines.append(f"| {e['model']} | {e['lanes']} | {e['median_minutes']} | "
                     f"{e['median_gate_reds']} | {e['median_steers']} |")
    lines.append("\n_Minutes run from the lane's start to its merge; gate reds are failed gate runs before the "
                 "pass; steers are messages sent to the lane after it started. `unknown` is a lane the chief "
                 "did not dispatch._")
    return "\n".join(lines) + "\n"


def window_start(days: int, today: datetime) -> datetime:
    return today - timedelta(days=days)
