"""Give every moment of a lane exactly one activity, so overlapping work counts once."""

from __future__ import annotations

import heapq
from typing import Dict, List, Sequence, Tuple

# When several activities overlap, the first of these wins.
PRIORITY = ("mac", "ci", "gate", "e2e", "baseline", "tests", "wait?", "agent", "tool")


def split_time(first: float, last: float, events: Sequence[Tuple[float, str]],
               calls: Sequence[Tuple[float, float, str]],
               runs: Sequence[Tuple[float, float, str]]) -> Dict[str, float]:
    """Seconds per activity between `first` and `last`.

    `events` are sorted (time, kind) rows, `calls` foreground tool calls and `runs` background runs as
    (start, end, activity). A call that only waits (`W:<hint>`) counts as the run it waits on. With no
    call running, an ended turn is that run's time or idle, and anything else is the model.
    """
    calls = sorted(calls)
    runs = sorted(runs, key=lambda r: (r[0], r[1], PRIORITY.index(r[2])))
    points = {first, last} | {t for t, _ in events}
    points |= {x for row in list(calls) + list(runs) for x in row[:2]}
    ordered = sorted(p for p in points if first <= p <= last)
    totals: Dict[str, float] = {}
    active: List[Tuple[float, str]] = []
    state, event_at, call_at = "a", 0, 0
    for a, b in zip(ordered, ordered[1:]):
        while event_at < len(events) and events[event_at][0] <= a:
            state = events[event_at][1]
            event_at += 1
        while call_at < len(calls) and calls[call_at][0] <= a:
            heapq.heappush(active, (calls[call_at][1], calls[call_at][2]))
            call_at += 1
        while active and active[0][0] <= a:
            heapq.heappop(active)
        behind = sorted((c for x, y, c in runs if x <= a < y), key=PRIORITY.index)
        running = [(behind[0] if behind else c[2:]) if c.startswith("W:") else c for _, c in active]
        if running:
            activity = min(running, key=PRIORITY.index)
        elif state == "end":
            activity = behind[0] if behind else "idle"
        else:
            activity = "model"
        totals[activity] = totals.get(activity, 0.0) + b - a
    return totals
