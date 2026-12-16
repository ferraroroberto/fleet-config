"""The admission queue: which lane may start beside the ones already running.

Lane gates share one machine, and browser or process-tree gates go red from load alone when too
many run at once. The worker cap is one flat number, so this rule sits under it:

- `heavy` work waits while the live heavy lanes are at the heavy limit (`admission_heavy_max`).
- Past `ALWAYS_ADMITTED` live lanes of any weight, a lane starts only while the machine is not busy.

A load reading that cannot be taken counts as busy, never as idle. `dispatch` asks this module;
each wait is a refusal whose text starts with `WAIT_PREFIX`, which `drain` reads as "skip this
row and keep going" instead of "stop the drain". Pure except `read_load`, which tests replace.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Tuple

from chief_plan import HEAVY, LIGHT

from . import rails

# With fewer live lanes than this, a start does not depend on the machine's load.
ALWAYS_ADMITTED = 3
WAIT_PREFIX = "queued: "
# A wait whose text holds one of these rests on a fact that could not be read, not on a measured limit.
LIMIT_UNREADABLE = "heavy limit unreadable"
THRESHOLDS_UNREADABLE = "thresholds unreadable"
LOAD_UNKNOWN = "load unknown"

# Launcher chief settings that tune the rule; absent keys take these defaults. Three gates with a
# browser or process tree are what the machine runs green; one second of CPU over 75% or under 4 GB
# of free memory leaves too little headroom for another.
HEAVY_MAX_KEY = "admission_heavy_max"
DEFAULT_HEAVY_MAX = 3
CPU_MAX_KEY = "admission_cpu_max_pct"
FREE_MEM_MIN_KEY = "admission_free_mem_min_gb"
DEFAULT_CPU_MAX_PCT = 75.0
DEFAULT_FREE_MEM_MIN_GB = 4.0

# A drain pass asks once per waiting row; one reading serves the whole pass.
LOAD_CACHE_SECONDS = 60.0
_CPU_COUNTER = "\\Processor(_Total)\\% Processor Time"

# Issue labels (or drain's audit kinds) whose work runs no gate worth waiting for.
LIGHT_TAGS = frozenset({"documentation", "docs"})


@dataclass(frozen=True)
class Load:
    """One machine reading; `error` set means it could not be taken."""

    cpu_pct: Optional[float] = None
    free_gb: Optional[float] = None
    error: str = ""


def _sample_load() -> Load:
    if sys.platform != "win32":
        return Load(error=f"no load reader on {sys.platform}")
    import stall_probe  # Windows-only ctypes readers, imported only where they work

    cpu = stall_probe.pdh_counters((_CPU_COUNTER,), interval_s=1.0)
    mem = stall_probe.memory_status()
    cpu_pct = cpu.get(_CPU_COUNTER)
    free_gb = mem.get("phys_avail_gb")
    if not isinstance(cpu_pct, (int, float)):
        return Load(error=f"cpu unreadable ({cpu.get('error') or cpu_pct})")
    if not isinstance(free_gb, (int, float)):
        return Load(error=f"memory unreadable ({mem.get('error')})")
    return Load(cpu_pct=float(cpu_pct), free_gb=float(free_gb))


_cache: Tuple[float, Optional[Load]] = (0.0, None)


def read_load(clock: Callable[[], float] = time.monotonic) -> Load:
    """The machine's CPU and free memory, sampled at most once per `LOAD_CACHE_SECONDS`."""
    global _cache
    at, load = _cache
    if load is not None and clock() - at < LOAD_CACHE_SECONDS:
        return load
    try:
        load = _sample_load()
    except (OSError, AttributeError, ValueError) as exc:
        load = Load(error=f"load read failed ({exc})")
    _cache = (clock(), load)
    return load


def thresholds(settings: Mapping[str, Any]) -> Tuple[Optional[float], Optional[float], str]:
    """`(cpu_max_pct, free_mem_min_gb, error)` from the chief settings; a value that is not a
    number leaves both None with the error, so the busy test cannot be passed."""
    values = []
    for key, default in ((CPU_MAX_KEY, DEFAULT_CPU_MAX_PCT), (FREE_MEM_MIN_KEY, DEFAULT_FREE_MEM_MIN_GB)):
        raw = settings.get(key, default)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None, None, f"{key} {raw!r} is not a number"
        values.append(float(raw))
    return values[0], values[1], ""


def busy_reason(load: Load, settings: Mapping[str, Any]) -> Optional[str]:
    """Why the machine counts as busy, None when it is not. Unknown is busy."""
    cpu_max, mem_min, error = thresholds(settings)
    if error:
        return f"machine busy ({THRESHOLDS_UNREADABLE}: {error})"
    if load.error or load.cpu_pct is None or load.free_gb is None:
        return f"machine busy ({LOAD_UNKNOWN}: {load.error or 'no reading'})"
    if load.cpu_pct > cpu_max or load.free_gb < mem_min:
        return (f"machine busy cpu={load.cpu_pct:.0f}% free={load.free_gb:.1f}GB "
                f"(limits cpu<={cpu_max:g}% free>={mem_min:g}GB)")
    return None


def _has_e2e(repo: str, resolve: Callable[[str], Path]) -> bool:
    """The repo's gate has a browser or process-tree end-to-end tier; an unresolvable repo counts as having one."""
    try:
        return (resolve(repo) / "tests" / "e2e").is_dir()
    except (ValueError, OSError):
        return True


def default_weight(repo: str, brief: Optional[str], tags: Iterable[str] = (),
                   resolve: Callable[[str], Path] = rails.resolve_repo_path) -> str:
    """The weight a row has when nobody set one: a propagation across adopters or a repo with an
    e2e tier is heavy; documentation work (`tags`: issue labels or an audit kind), or a repo with
    no e2e tier, is light."""
    if rails.is_fleet_wide_brief(brief):
        return HEAVY
    if {tag.lower() for tag in tags} & LIGHT_TAGS:
        return LIGHT
    return HEAVY if _has_e2e(repo, resolve) else LIGHT


def heavy_limit(settings: Mapping[str, Any]) -> Tuple[Optional[int], str]:
    """`(limit, error)`: how many heavy lanes may run at once. A value that is not a whole number
    of 1 or more leaves the limit None with the error, never the default."""
    raw = settings.get(HEAVY_MAX_KEY, DEFAULT_HEAVY_MAX)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        return None, f"{HEAVY_MAX_KEY} {raw!r} is not a whole number of 1 or more"
    return raw, ""


def heavy_lane_count(lanes: Mapping[str, str], marks: Mapping[str, Any],
                     queue: Optional[Iterable[Mapping[str, Any]]],
                     resolve: Callable[[str], Path] = rails.resolve_repo_path) -> int:
    """How many of `lanes` (session id -> its card's folder, "" when not listed yet) are heavy.

    A lane's weight is read in dispatch's order: the one in its chief-managed mark, else its plan
    row's, else the repo's default. `queue` None is an unreadable plan: a lane with no recorded
    weight then counts as heavy, as does one whose repo is unknown.
    """
    planned = {f"{row['repo']}{row['ref']}".lower(): row.get("weight") for row in queue or []}
    count = 0
    for sid, folder in lanes.items():
        mark = marks.get(sid)
        mark = mark if isinstance(mark, dict) else {}
        repo = str(mark.get("repo") or folder)
        weight = mark.get("weight") or planned.get(f"{repo}#{mark.get('number')}".lower())
        if not weight:
            # An empty name would resolve to the current directory, so it is never looked up.
            weight = HEAVY if queue is None or not repo else default_weight(repo, None, resolve=resolve)
        count += weight != LIGHT
    return count


def refusal(lanes: int, weight: Callable[[], Tuple[str, str]], settings: Mapping[str, Any],
            load: Optional[Callable[[], Load]] = None,
            heavy_lanes: Optional[Callable[[], int]] = None) -> Tuple[Optional[str], Optional[str]]:
    """`(refusal, weight_line)` for a lane that would join `lanes` live ones. `weight` returns
    `(weight, source)` and is asked only when it can change the answer; the load only past
    `ALWAYS_ADMITTED`. `heavy_lanes` counts the live heavy ones, asked only for heavy work; a
    caller that cannot count them leaves it out, and every live lane counts as heavy."""
    limit, error = heavy_limit(settings)
    crowded = lanes >= ALWAYS_ADMITTED
    if not crowded and not error and lanes < limit:
        return None, None
    value, source = weight()
    line = f"WEIGHT={value} source={source}"
    if value == HEAVY:
        if error:
            return f"{WAIT_PREFIX}{LIMIT_UNREADABLE} ({error})", line
        running = lanes if heavy_lanes is None else heavy_lanes()
        if running >= limit:
            counted = ("lanes live, heavy ones not counted" if heavy_lanes is None
                       else "heavy lanes live")
            return f"{WAIT_PREFIX}heavy slots full ({running} {counted}; limit {limit})", line
    if not crowded:
        return None, line
    busy = busy_reason((load or read_load)(), settings)
    return (f"{WAIT_PREFIX}{busy}" if busy else None), line


_WAIT = re.compile(rf"^REFUSED={re.escape(WAIT_PREFIX)}(.*)$", re.MULTILINE)


def is_unreadable(reason: str) -> bool:
    """True when a wait's text says the queue could not establish its answer."""
    return any(mark in reason for mark in (LIMIT_UNREADABLE, THRESHOLDS_UNREADABLE, LOAD_UNKNOWN))


def brief_text(path: Optional[str]) -> Optional[str]:
    """A brief file's text for the weight signals; None when there is none or it cannot be read."""
    if not path:
        return None
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def wait_reason(output: str) -> Optional[str]:
    """The admission wait in a dispatch's output, None when it did not wait."""
    match = _WAIT.search(output)
    return match.group(1).strip() if match else None
