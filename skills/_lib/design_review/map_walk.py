"""The map walk — opens each surface-map entry the way its `walk` says, in the target's interpreter.

`walk.py --map-walk <plan.json>` runs this on a target's throwaway synthetic instance after the ordinary walk.
`surface_walk.resolve` (this repo's interpreter) decided what to click; this file only does it, one entry at a time:

  1. a fresh load with the page's own storage cleared, so a card an earlier entry folded or a filter it saved does not
     decide what this one finds;
  2. each click in order, on the first *visible* match, under the synthetic `no_go`; a click on the summary of a section
     that is already open is left out, since it would close it;
  3. wait for the entry's `data-surface` to show, then measure it in light and, in place, in dark.

An entry is `opened` when its id is in what the measurement lists as shown (a root-less one, when every click landed).
A toast that showed and faded first is `opened` with `CLOSED_BEFORE_MEASURED`: it opens, and no rule judged it.
Anything else is `failed` with its own reason, and never a screen: a page that does not show the surface measures
something else. Each entry's result and screens are saved as soon as it is done, so a walk killed at its timeout keeps
what it had, and the entries it never reached are absent, which the report reads as not attempted.
"""
from __future__ import annotations

import logging
import re
from typing import Callable, Dict, List

import measure
import plan

log = logging.getLogger("design_review.walk")

SHOW_WAIT_MS = 5000      # how long the surface may take to show after its last click
THEME_SETTLE_MS = 400    # after the in-place theme flip
NOT_SHOWN = "SURFACE_NOT_SHOWN"
NOT_MEASURED = "CLOSED_BEFORE_MEASURED"
TRIGGER_ABSENT = "TRIGGER_NOT_FOUND"

_CLEAR_STORAGE_JS = "() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) { /* storage blocked */ } }"
_OPEN_SUMMARY_JS = "el => el.tagName === 'SUMMARY' && !!el.parentElement && el.parentElement.open"


def _click_through(leg, entry: dict, settle_ms: int) -> None:
    for at, selector in enumerate(entry["clicks"]):
        if at:
            leg.page.wait_for_timeout(settle_ms)
        target = leg.guarded(selector, visible=True)
        if target.evaluate(_OPEN_SUMMARY_JS):
            continue
        target.click()


def _wait_shown(leg, entry: dict, settle_ms: int) -> bool:
    """Wait for the surface to show, then for it to settle. Running out of time decides nothing: the measurement's own listing does."""
    shown = True
    try:
        if not entry["rootless"]:
            leg.page.locator(f'[data-surface="{entry["id"]}"]').locator("visible=true").first.wait_for(
                state="attached", timeout=SHOW_WAIT_MS)
    except Exception as exc:  # noqa: BLE001 — a surface inside a folded section shows only once the capture opens it
        shown = False
        log.info("%s not on screen after its clicks: %s", entry["id"], str(exc).splitlines()[0][:120])
    leg.page.wait_for_timeout(settle_ms)
    return shown


def _shown_ids(screen: dict) -> set:
    listed = measure.metric_value(screen.get("metrics") or {}, "coverage.surface_ids")
    return set(listed) if isinstance(listed, list) else set()


def _measure(leg, entry: dict) -> bool:
    """Capture the open surface in both themes; keep the screens that show it. True when at least one did."""
    view, kept, start = f"map-{entry['id']}", 0, leg.theme
    try:
        for theme in plan.THEMES:
            if theme != leg.theme:
                leg.theme = theme
                leg.page.emulate_media(color_scheme=theme)
                leg.stamp_theme()
                leg.page.wait_for_timeout(THEME_SETTLE_MS)
            leg.capture(leg.sid(view), view, "step", source="map", surface=entry["id"])
            if entry["rootless"] or entry["id"] in _shown_ids(leg.screens[-1]):
                kept += 1
            else:
                leg.screens.pop()
    finally:
        if leg.theme != start:
            leg.theme = start
            leg.page.emulate_media(color_scheme=start)
    return kept > 0


def _attempt(leg, entry: dict, settle_ms: int, absent: type, no_go: type, classify: Callable) -> Dict[str, object]:
    """Open one entry on this leg: `{status, reason, detail}`."""
    phone = leg.phone
    try:
        # Reading an overlay's fit resizes the phone, and some popovers close on any resize. One that showed and was gone
        # when measured is opened once more and measured at the size it opened at, without the fit reading.
        for leg.phone in (True, False) if phone else (False,):
            leg.page.evaluate(_CLEAR_STORAGE_JS)
            leg.open_base()
            _click_through(leg, entry, settle_ms)
            shown = _wait_shown(leg, entry, settle_ms)
            if _measure(leg, entry):
                return {"status": plan.MAP_OPENED, "reason": None, "detail": None}
            if not shown:
                break
        if shown:
            return {"status": plan.MAP_OPENED, "reason": NOT_MEASURED, "detail": "it closed by itself before it could be measured"}
        return {"status": plan.MAP_FAILED, "reason": NOT_SHOWN, "detail": "its clicks landed, but no visible element carries its id"}
    except Exception as exc:  # noqa: BLE001 — one entry's failure is its own result; the walk goes on
        reason = TRIGGER_ABSENT if isinstance(exc, absent) else "NO_GO" if isinstance(exc, no_go) else classify(exc)
        return {"status": plan.MAP_FAILED, "reason": reason, "detail": re.sub(r"\s+", " ", str(exc))[:200]}
    finally:
        leg.phone = phone
        for extra in leg.page.context.pages:
            if extra is not leg.page:
                extra.close()


def walk_band(leg, band: str, entries: List[dict], results: Dict[str, dict], save: Callable[[str, dict, list], None],
              settle_ms: int, absent: type, no_go: type, classify: Callable) -> None:
    """Every entry this band should try, into `results`; `save(id, result, screens)` runs after each.

    An entry with a root that an earlier opening already measured on screen is not opened again. One a phone could not
    open is tried here on the desktop, and keeps the phone's reason when that fails too."""
    seen: Dict[str, str] = {}
    for entry in entries:
        before = results.get(entry["id"])
        if band not in entry["bands"] or (before and (before["status"] == plan.MAP_OPENED or before["reason"] == "NO_GO")):
            continue
        if not entry["rootless"] and entry["id"] in seen:
            results[entry["id"]] = {"status": plan.MAP_OPENED, "reason": None, "detail": f"shown on {seen[entry['id']]}", "device": leg.device}
            save(entry["id"], results[entry["id"]], [])
            continue
        count = len(leg.screens)
        result = {**_attempt(leg, entry, settle_ms, absent, no_go, classify), "device": leg.device}
        for screen in leg.screens[count:]:
            for shown in _shown_ids(screen):
                seen.setdefault(shown, str(screen["id"]))
        if result["status"] == plan.MAP_OPENED or before is None:
            results[entry["id"]] = result
            save(entry["id"], result, leg.screens[count:])
        log.log(logging.INFO if result["status"] == plan.MAP_OPENED else logging.WARNING, "map %s %s on %s: %s %s", result["status"],
                entry["id"], leg.device, result["reason"] or "", result["detail"] or "")
