"""The weekly spawn and flake trend: what the per-change gate no longer fails a merge on.

    python skills/_lib/unit_history/trend.py [--window-days N]

The test-value ratchet's `spawn-budget` and `flake-ledger` rules measure cost and noise, not whether a
change is correct, so the merge gate runs only `new-test-value` (tests/acceptance/test_value). This module
is where those two numbers are still read, once a week, by the burst (`.claude/skills/weekly-burst/burst.py`):

  spawns  per unit, the median process spawns over the gate runs of the last `window_days` against the
          window before it; a unit whose median rose is listed with both counts. A unit the earlier window
          never ran (routed out of those runs, or new) has nothing to compare and is left out
  flakes  the units the ratchet's own flake rule holds open (a pass and a fail on one tree hash), each with
          the day it began and its age, and the count against the previous burst's

Reading only: the verdict and exit code of the burst never depend on it. A fact it cannot establish (no gate
run in a window, no earlier burst to compare with, an unreadable ledger) is its own `unknown` state with a
reason, never a quiet "no rise" or "no flake".
"""

from __future__ import annotations

import argparse
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402

from unit_history import clone_baseline, ledger  # noqa: E402

WINDOW_DAYS = 7
# A weekly digest line per unit past this many is a wall of text; the count says how many were left out.
LIST_CAP = 15
OK, UNKNOWN = "ok", "unknown"
_UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_MEASURED = ("pass", "fail")


def _when(row: Mapping[str, Any]) -> Optional[datetime]:
    try:
        return datetime.strptime(str(row.get("utc")), _UTC_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _medians(rows: Sequence[Mapping[str, Any]], start: datetime, end: datetime) -> Optional[Dict[str, int]]:
    """Per-unit median spawns over the unit rows in `[start, end)`; None when no gate run falls in it."""
    spawns: Dict[str, List[int]] = defaultdict(list)
    runs = set()
    for row in rows:
        when = _when(row)
        if row.get("kind") != "unit" or row.get("status") not in _MEASURED or when is None or not start <= when < end:
            continue
        runs.add(row.get("run_id"))
        spawns[str(row.get("unit"))].append(int(row.get("spawns") or 0))
    return {unit: statistics.median_low(counts) for unit, counts in spawns.items()} if runs else None


def spawn_trend(rows: Sequence[Mapping[str, Any]], now: datetime, window_days: int = WINDOW_DAYS) -> Dict[str, Any]:
    """Units whose median spawns rose from the window before `now - window_days` to the last window."""
    span = timedelta(days=window_days)
    current = _medians(rows, now - span, now + timedelta(seconds=1))
    previous = _medians(rows, now - 2 * span, now - span)
    if current is None:
        return {"state": UNKNOWN, "reason": f"no gate run in the last {window_days} days"}
    if previous is None:
        return {"state": UNKNOWN, "reason": f"no gate run in the {window_days} days before that, nothing to compare",
                "total": sum(current.values())}
    rose = sorted(({"unit": u, "previous": previous[u], "current": n} for u, n in current.items()
                   if u in previous and n > previous[u]), key=lambda r: r["previous"] - r["current"])
    return {"state": OK, "window_days": window_days, "total": sum(current.values()),
            "previous_total": sum(previous.values()), "rose": rose}


def flake_trend(open_flakes: Mapping[str, datetime], now: datetime, previous_count: Optional[int]) -> Dict[str, Any]:
    """The open flakes with their age, and the count against the previous burst's (None when it has none)."""
    flakes = sorted(({"unit": unit, "since": start.strftime("%Y-%m-%d"), "age_days": (now - start).days}
                     for unit, start in open_flakes.items()), key=lambda r: -r["age_days"])
    return {"state": OK, "count": len(flakes), "previous_count": previous_count, "open": flakes}


def build(repo: Path, rows: Sequence[Mapping[str, Any]], now: datetime, previous: Optional[Mapping[str, Any]] = None,
          window_days: int = WINDOW_DAYS, label: str = "gate") -> Dict[str, Any]:
    """Both trends over the ledger `rows`; `previous` is the last burst's trend, if it left one."""
    gate_rows = [r for r in rows if r.get("label") == label]
    trend: Dict[str, Any] = {"spawns": spawn_trend(gate_rows, now, window_days)}
    ratchet = clone_baseline.load_ratchet()
    cfg = ratchet.load_config(repo)
    if cfg is None:
        trend["flakes"] = {"state": UNKNOWN, "reason": "the test-value ratchet is not enabled in .fleet.toml"}
        return trend
    # The ratchet's own reading of "open", so this report and its `flake-ledger` rule never disagree.
    flakes = ratchet.countable_flakes(list(rows), cfg, ratchet.fix_marks(repo))
    before = (previous or {}).get("flakes", {}).get("count")
    trend["flakes"] = flake_trend(flakes, now, before if isinstance(before, int) else None)
    return trend


def render(trend: Mapping[str, Any]) -> List[str]:
    """The trend as the lines the burst prints."""
    lines: List[str] = []
    spawns = trend["spawns"]
    if spawns["state"] != OK:
        lines.append(f"spawns: not confirmed -- {spawns['reason']}")
    else:
        lines.append(f"spawns: {spawns['total']} in the last {spawns['window_days']} days' median per unit, "
                     f"{spawns['previous_total']} the {spawns['window_days']} days before; "
                     f"{len(spawns['rose'])} unit(s) rose")
        lines += [f"  rose {r['unit']}: {r['previous']} -> {r['current']}" for r in spawns["rose"][:LIST_CAP]]
        left = len(spawns["rose"]) - LIST_CAP
        if left > 0:
            lines.append(f"  ... {left} more in the summary file")
    flakes = trend["flakes"]
    if flakes["state"] != OK:
        lines.append(f"flakes: not confirmed -- {flakes['reason']}")
    else:
        before = flakes["previous_count"]
        lines.append(f"flakes: {flakes['count']} open" + (f" (previous burst: {before})" if before is not None
                                                          else " (no earlier burst to compare)"))
        lines += [f"  open {r['unit']}: since {r['since']}, {r['age_days']} days" for r in flakes["open"][:LIST_CAP]]
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Spawn and flake trend over the acceptance-gate unit ledger.")
    parser.add_argument("--window-days", type=int, default=WINDOW_DAYS)
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    print("\n".join(render(build(REPO, ledger.load(), now, window_days=args.window_days))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
