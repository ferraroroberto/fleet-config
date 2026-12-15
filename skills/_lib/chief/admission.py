"""The admission queue: which lane may start once three are already running.

Lane gates share one machine, and browser or process-tree gates go red from load alone when too
many run at once. The worker cap is one flat number, so this rule sits under it:

- While fewer than `ALWAYS_ADMITTED` lanes are live, any lane starts, whatever its weight.
- Past that, only `light` work starts, and only while the machine is not busy.
- `heavy` work waits until fewer than `ALWAYS_ADMITTED` lanes are live.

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

ALWAYS_ADMITTED = 3
WAIT_PREFIX = "queued: "

# Launcher chief settings that tune the busy test; absent keys take these defaults. One second of
# CPU over 75% or under 4 GB of free memory leaves too little headroom for another gate.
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
        return f"machine busy (thresholds unreadable: {error})"
    if load.error or load.cpu_pct is None or load.free_gb is None:
        return f"machine busy (load unknown: {load.error or 'no reading'})"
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


def refusal(lanes: int, weight: Callable[[], Tuple[str, str]], settings: Mapping[str, Any],
            load: Optional[Callable[[], Load]] = None) -> Tuple[Optional[str], Optional[str]]:
    """`(refusal, weight_line)` for a lane that would join `lanes` live ones. `weight` is asked
    only past `ALWAYS_ADMITTED` and returns `(weight, source)`; the load only for light work."""
    if lanes < ALWAYS_ADMITTED:
        return None, None
    value, source = weight()
    line = f"WEIGHT={value} source={source}"
    if value == HEAVY:
        return (f"{WAIT_PREFIX}heavy slots full ({lanes} lanes live; past {ALWAYS_ADMITTED} "
                "only light work starts)"), line
    busy = busy_reason((load or read_load)(), settings)
    return (f"{WAIT_PREFIX}{busy}" if busy else None), line


_WAIT = re.compile(rf"^REFUSED={re.escape(WAIT_PREFIX)}(.*)$", re.MULTILINE)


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
