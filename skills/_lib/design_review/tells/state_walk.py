"""Drive each tab's loading and error states on a synthetic instance, and read whether they show words.

Three passes in a fresh browser context each, on one leg of the run: `ready` (nothing touched), `loading` (every data
read held open) and `error` (every data read answered with a 500, a stream aborted). A data read is a same-origin GET
the page's script makes; its own files (a view fragment, a script, a style) load as always, and a write is never
touched. It never runs against a live app: `walk.py` calls it on a synthetic run only.

A tab the app did not open with its reads held or failing, or a pass that made no data read, is `reached: false` with
the reason. A tab that lost none of its ready words and says nothing about waiting or failing reads no data: `static`.

    metrics.states = {"loading": {reached, reason} | {reached, static} | {reached, shown, text | sel, why}, "error": ...}
"""
from __future__ import annotations

import json
import logging
import re
from typing import Callable, Dict, List, Optional
from urllib.parse import urlsplit

log = logging.getLogger("design_review.walk")

# The three passes: nothing touched, reads held open, reads failing. The last two are the states judged.
READY, LOADING, ERROR = ("ready", "loading", "error")
STATES = (LOADING, ERROR)
# The ready view is what the other two are compared with, so a tab still saying it is loading gets this long to finish.
SETTLE_MAX_MS, SETTLE_STEP_MS = 6000, 500
_DATA_TYPES = frozenset({"fetch", "xhr", "eventsource"})
_PAGE_FILE = re.compile(r"\.(?:html?|m?js|css|svg|png|jpe?g|webp|gif|ico|woff2?|webmanifest|map)$", re.I)

# The words a tab shows, digits masked so a live figure is not a change, and what it says about its own state. The page
# header, tab bar and controls are chrome that is there in every state. `blank` is a region that declares the state and
# shows nothing at all: rows holding a dash per value are design.md's glance card still loading, not a blank.
PROBE_JS = r"""
() => {
  const pane = document.querySelector('[role=tabpanel]:not([hidden])') || document.querySelector('section.pane:not([hidden])') || document.querySelector('main') || document.body;
  const CHROME = 'script, style, noscript, template, svg, nav, header, .home-head, [role=tablist], button, select, input, textarea, [role=button], dialog';
  const HEAD = 'h1, h2, h3, h4, h5, h6, [role=heading], summary';
  const shown = (el) => { const r = el.getBoundingClientRect(); if (r.width < 1 || r.height < 1) return false;
    const s = getComputedStyle(el); if (s.visibility === 'hidden' || +s.opacity === 0) return false;
    return typeof el.checkVisibility !== 'function' || el.checkVisibility(); };
  const LOADING = /^(?:loading|reading|checking|connecting|fetching|waiting|starting|looking|getting|refreshing)\b|\p{L}{2,}\s?(?:…|\.\.\.)$/iu;
  const ERROR = /\b(?:could ?n[o']t|couldn’t|can ?n[o']t|can[’']t|cannot|did ?n[o’']t|failed|failure|error|unavailable|unreachable|not reachable|no answer|offline|not available|try again|retry|went wrong|unknown)\b/i;
  const WAITS = '[data-state=loading], [aria-busy=true]', FAILS = '[data-state=error], [data-state=stale], [role=alert]';
  const words = [], said = {loading: [], error: []};
  const tw = document.createTreeWalker(pane, NodeFilter.SHOW_TEXT);
  for (let n = tw.nextNode(); n; n = tw.nextNode()) {
    const el = n.parentElement, text = n.data.replace(/\s+/g, ' ').trim();
    if (!el || !/\p{L}/u.test(text) || el.closest(CHROME) || !shown(el)) continue;
    const line = text.replace(/\d+/g, '#').slice(0, 120);
    if (words.length < 400) words.push(line);
    const label = !!el.closest(HEAD);
    if (LOADING.test(text) || (!label && el.closest('[data-state=loading]'))) said.loading.push(line);
    if (ERROR.test(text) || (!label && el.closest(FAILS))) said.error.push(line); }
  const name = (el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id : el.classList[0] ? '.' + el.classList[0] : '');
  const blankIn = (s) => { const b = [...pane.querySelectorAll(s)].find(el => shown(el) && !(el.innerText || '').trim()); return b ? name(b) : null; };
  return { words, said, blank: {loading: blankIn(WAITS), error: blankIn(FAILS)} };
}
"""


def is_data_read(method: str, resource_type: str, url: str, base_url: str) -> bool:
    """A same-origin GET the page's script makes for data, not one of the app's own files."""
    there, here = urlsplit(url), urlsplit(base_url)
    return (method == "GET" and resource_type in _DATA_TYPES and (there.scheme, there.netloc) == (here.scheme, here.netloc)
            and not _PAGE_FILE.search(there.path))


def judge(state: str, ready: Optional[dict], seen: Optional[dict], reads: int, why: Optional[str]) -> Dict[str, object]:
    """One tab's reading in one state, from what it showed ready and what it shows now."""
    if seen is None:
        return {"reached": False, "reason": why or "the tab was not read"}
    if not reads:
        return {"reached": False, "reason": "the app made no data read to " + ("hold" if state == LOADING else "fail")}
    verb = "held" if state == LOADING else "failing"
    if seen["blank"][state]:
        return {"reached": True, "shown": False, "sel": seen["blank"][state], "why": f"declares it is {state} and shows nothing"}
    # A line the ready view shows too says nothing about this state ("3 failed" on a list of runs).
    said = [line for line in seen["said"][state] if ready is None or line not in ready["words"]]
    if said:
        return {"reached": True, "shown": True, "text": said[0]}
    if ready is None:
        return {"reached": False, "reason": "the tab's ready state was not read, so what is missing is unknown"}
    now = set(seen["words"])
    lost = [line for line in dict.fromkeys(ready["words"]) if line not in now]
    if not lost:
        return {"reached": True, "static": True}
    return {"reached": True, "shown": False, "why": f"{len(lost)} line(s) are gone with its reads {verb} and nothing says so, such as {lost[0][:40]!r}"}


class _Reads:
    """The page's data reads during one pass, held or failed as they arrive."""

    def __init__(self, page, base_url: str, state: str) -> None:
        self.count, self.state, self.base_url = 0, state, base_url
        self.held: List[object] = []
        if state != READY:
            page.route("**/*", self._on)

    def _on(self, route, request) -> None:
        if not is_data_read(request.method, request.resource_type, request.url, self.base_url):
            route.continue_()
            return
        self.count += 1
        if self.state == LOADING:
            self.held.append(route)
        elif request.resource_type == "eventsource":
            route.abort()
        else:
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "design review: a failed read"}))

    def release(self) -> None:
        for route in self.held:
            try:
                route.abort()   # type: ignore[attr-defined]
            except Exception as exc:  # noqa: BLE001 -- the page that asked is gone, so there is nothing to answer
                log.debug("held read already gone: %s", str(exc)[:120])
        self.held = []


def _pass(leg, state: str) -> Dict[str, dict]:
    """`{tab id: {seen, reads, why}}` for one state; a tab that would not open carries `why` and no reading."""
    reads = _Reads(leg.page, leg.args.url, state)
    out: Dict[str, dict] = {}
    leg.open_base()
    leg.find_tabs()
    for i, tab in enumerate(list(leg.tabs)):
        tab_id, seen, why = str(tab["id"] or f"tab{tab['index']}"), None, None
        try:
            if state == LOADING and i:
                # A held read times out in the app sooner or later, so each tab gets a load of its own.
                reads.release()
                leg.open_base()
            if tab["index"] is not None:
                target = leg.tablist.locator(leg.tab_selector).nth(int(tab["index"]))
                if not target.is_visible():
                    raise RuntimeError("its tab is not on the page")
                leg.open_tab(tab["index"])
            if state == READY:
                leg.inflight.wait_quiet(leg.page)
            seen = leg.page.evaluate(PROBE_JS)
            waited = 0
            while state == READY and seen["said"][LOADING] and waited < SETTLE_MAX_MS:
                leg.page.wait_for_timeout(SETTLE_STEP_MS)
                waited += SETTLE_STEP_MS
                seen = leg.page.evaluate(PROBE_JS)
        except Exception as exc:  # noqa: BLE001 -- one tab that does not open leaves the others to read
            why = f"the app did not open this tab in the {state} pass ({str(exc).splitlines()[0][:120]})"
            log.warning("state walk %s %s: %s", state, tab_id, why)
        out[tab_id] = {"seen": seen, "reads": reads.count, "why": why}
    reads.release()
    return out


def walk(new_leg: Callable[[], tuple], screens: List[dict]) -> None:
    """Drive the states and leave each tab's readings on its screen. `new_leg` gives a `(context, leg)` in a fresh context."""
    passes: Dict[str, Dict[str, dict]] = {}
    failed: Dict[str, str] = {}
    for state in (READY, *STATES):
        ctx, leg = new_leg()
        try:
            passes[state] = _pass(leg, state)
        except Exception as exc:  # noqa: BLE001 -- a pass that never loaded is a state nobody reached
            failed[state] = f"the {state} pass did not load ({str(exc).splitlines()[0][:120]})"
            log.warning("state walk: %s", failed[state])
        finally:
            ctx.close()
    for screen in screens:
        metrics = screen.get("metrics")
        if screen.get("kind") != "tab" or not isinstance(metrics, dict):
            continue
        view = str(screen.get("view"))
        ready = passes.get(READY, {}).get(view, {}).get("seen")
        metrics["states"] = {}
        for state in STATES:
            got = passes.get(state, {}).get(view, {})
            why = failed.get(state) or got.get("why") or f"the {state} pass did not show this tab"
            metrics["states"][state] = judge(state, ready, got.get("seen"), int(got.get("reads") or 0), why)
        log.info("states %s: %s", screen.get("id"), metrics["states"])
