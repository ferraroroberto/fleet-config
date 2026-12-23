"""The tab walk's half of the /perf-review verdict and report: pure stdlib, no browser.

One check per tab, `tab.<name>.ready_ms` (`.first_visit_ms` when the walk ran right after a restart, so the
two never diff against each other). A tab with no time of its own is `unmeasured` and says why.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fleet_core import fleet_toml  # noqa: E402

REMEDY = "P4 serve hot reads from memory / P6 paint the last good data first / P5 concurrent reads"
AFTER_RESTART = "after-restart"
_REASON = {"unsettled": "unsettled", "blocked": "needs a non-GET request, which the walk drops",
           "request-failed": "a request failed", "not-clicked": "the tab could not be clicked",
           "not-reached": "not reached: the walk ran out of time"}


def load_tab_ready(root: Optional[Path], block: dict) -> dict:
    """`{tab: selector}`: `[perf.review.tab_ready]` over the `[design.review.tab_ready]` an app already declares."""
    design: dict = {}
    if root:
        data, _ = fleet_toml.load_checked(Path(root))
        design = ((data or {}).get("design") or {}).get("review", {}).get("tab_ready", {})
    return {**design, **block.get("tab_ready", {})}


def reason(row: dict) -> Optional[str]:
    """Why a tab has no time, with the paths behind it; None when it has one."""
    if row["state"] == "ok":
        return None
    pending = ", ".join(row.get("pending") or [])
    return _REASON[row["state"]] + (f" ({pending})" if pending else "")


def add_tab_checks(add: Callable, walk: Optional[dict], budgets: dict) -> None:
    """One check per walked tab; a walk that broke is one `unmeasured` check, an app with no nav has none."""
    if not walk:
        return
    limit = budgets["tab"]["ready_ms"]
    if walk["status"] == "error":
        add("tab.walk", "Tab walk", limit, None, "unmeasured")
        return
    first = walk.get("first_visit") == AFTER_RESTART
    for row in walk["tabs"]:
        ms = row["drawn_ms"] if row["state"] == "ok" else None
        status = "unmeasured" if ms is None else ("pass" if ms <= limit else "fail")
        add(f"tab.{row['tab']}.{'first_visit_ms' if first else 'ready_ms'}",
            f"Tab {row['tab']}: {'first visit after restart' if first else 'drawn'} (ms)", limit, ms, status)


def tab_remedy(check_id: str) -> Optional[str]:
    return REMEDY if check_id.startswith("tab.") else None


def _slowest(row: dict) -> str:
    s = row.get("slowest")
    return f"`{s['path']}` {s['ms']} ms" if s else "—"


def tab_lines(walk: Optional[dict]) -> List[str]:
    """The `TAB` / `TABS` lines `measure` prints."""
    if not walk:
        return []
    if walk["status"] != "ok":
        return [f"TABS status={walk['status']}" + (f" error={walk['error']}" if walk.get("error") else "")]
    out = [f"TAB {r['state']:<14} {r['tab']:<20} drawn_ms={r['drawn_ms'] if r['drawn_ms'] is not None else '—'} "
           f"slowest={_slowest(r).replace('`', '')}" + (f" reason={reason(r)}" if reason(r) else "") for r in walk["tabs"]]
    restart = "measured" if walk.get("first_visit") == AFTER_RESTART else "not_measured"
    return out + [f"TABS walked={len(walk['tabs'])} landing={walk.get('landing')} "
                  f"elapsed_s={walk['elapsed_ms'] / 1000:.0f} landing_quiet_ms={walk.get('landing_settle_ms')} "
                  f"landing_slowest={_slowest({'slowest': walk.get('landing_slowest')}).replace('`', '')} "
                  f"first_visit_after_restart={restart}"]


def tab_section(walk: Optional[dict]) -> List[str]:
    """The issue body's `## Tabs` section."""
    if not walk:
        return []
    if walk["status"] != "ok":
        note = "The app has no vendored nav, so there is no tab to walk." if walk["status"] == "no-nav" else \
            "The tab walk failed, so no tab is measured."
        return ["", "## Tabs", "", note]
    first = walk.get("first_visit") == AFTER_RESTART
    lines = ["", "## Tabs", "",
             f"Each tab opened once on the throttled phone profile (landing tab `{walk.get('landing')}` is scored above). "
             + ("The app had just been restarted: these are first visits." if first else
                "First visit after a restart: not measured."), "",
             "| Tab | Drawn ms | Slowest request | State |", "|---|---|---|---|"]
    return lines + [f"| `{r['tab']}` | {r['drawn_ms'] if r['drawn_ms'] is not None else '—'} | {_slowest(r)} | "
                    f"{reason(r) or 'drawn'} |" for r in walk["tabs"]]
