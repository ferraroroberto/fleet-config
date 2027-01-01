"""The read-only browser walk — a child process of the *target's* interpreter.

`capture.py` spawns this file by path with `<target>/.venv/Scripts/python.exe`
(POSIX `bin/python`), the same interpreter `browser_verify.py` resolves for
the visual gate: Playwright lives in the fleet apps' venvs, and this repo's
venv stays stdlib-only. Everything Playwright-shaped is confined here; the
measurement script comes from the sibling `measure.py` (stdlib, imported by
path), and the effective-rect JS from project-scaffolding's
`tests/e2e/_geometry.py`, loaded from the scaffold checkout at run time.

What it does, per device x theme, and nothing else:

  1. `goto` the base URL (loopback, certificate errors ignored);
  2. click each primary tab (`[role=tablist] [role=tab]`, first tablist),
     wait for its requests to go quiet (bounded) and read the glance card
     tracker, screenshot, set every `details.open` in the visible
     pane, full-page screenshot, run the measurement script;
  3. `showModal()` each `dialog[id]`, screenshot, set every `details.open`
     in the dialog, measure, `close()`;
  4. the Settings gear: after a fresh `goto`, click the header button named "Settings" -- the vendored
     `home-head` gear, found by role and accessible name, never a per-app selector -- screenshot the pane it
     opens, set every `details.open` in it, measure. The one click the walk makes without a declaration:
     it only switches a view and writes nothing. Refused when the gear sits inside a `no_go` selector; an app
     with no such button records `SETTINGS_GEAR_ABSENT`, its own state, never a pass;
  5. any `[design.review].extra_steps` after a fresh `goto`: optionally set
     one declared `open` details, then each `clicks` selector in turn (or
     the single `click`), screenshot, set every `details.open` in the open
     dialog or else the page, measure. Every click is vetoed when the
     element about to be clicked sits inside a `no_go` selector;
  6. on a synthetic run, once (the first device, light): each tab again with its data reads held, then failing, to
     read whether its loading and error states show words (`tells/state_walk.py`);
  7. on each desktop leg, each tab again with one row of every list hovered, and on a synthetic run clicked, to read
     the row's fill (`tells/row_walk.py`).

With `--map-walk <plan.json>` it does none of that: it opens the listed surface-map entries, on a synthetic instance only
(`map_walk.py`), and writes one `<out>/map/<id>.json` per entry it tried.

Every screen on a phone leg also records `metrics.fit` (LAYOUT-11): the open overlays' boxes, primary
actions and sideways overflow, read as the overlay opened (before any disclosure is opened in it) at the two phone
viewports a sheet is judged at, 390x664 and 390x844. The page is resized for that read only when an overlay is open, and put
back. A step may declare `primary = "<selector>"` (the action that must stay on screen) and `overlay = true` (it opens
a sheet, dialog or menu, so a target that never attaches is not confirmed rather than absent).

Every navigation first waits on the shared paced helper's TIME_WAIT budget for the target's port
(`tests/e2e/_paced_browser.py`; a `file://` target has no port and is not paced).

Disclosures are opened on every screen kind so folded content is measured
open. One that stays closed -- an exclusive accordion
closes its siblings -- stays excluded by `measure.py`'s `checkVisibility()`
. A popover-shaped disclosure (its body positioned over the page) opens
only as the first of its family -- the row menus of a list never coexist in the
app. A screen that opened any also gets a full screenshot of that state.

The glance tracker is an init script that only reads the first card's height every frame, and the idle wait only listens to request events.

No submit, no fill, no session attach, no navigation away from the base URL. The only click beyond the
primary tabs that needs no declaration is the Settings gear, and on a synthetic run one row per list.

Output: `<out>/screens.json` — a list of screen records
`{id, device, theme, view, kind, status, reason, error, screenshot,
screenshot_full, note, metrics, theme_applied, theme_observed}` — plus `<out>/walk.json` with engine versions and
timings. A screen that fails to open is recorded with `status: "error"` and a
distinct `reason` (`TIMEOUT`, `NOT_LISTENING`, `TAB_FAILED`, `DIALOG_FAILED`,
`BROWSER_FAILED`, `NO_GO`, `TOUCH_LOST`); its rules evaluate to `unmeasured`, never pass.
A step whose target never attaches (a menu on an empty list) is `status:
"absent"`, `reason: "STEP_TARGET_ABSENT"`: that surface does not exist in
this app state, so it leaves unrelated rules alone. The Settings step
does the same with `reason: "SETTINGS_GEAR_ABSENT"` when no Settings button exists.
`theme_applied` is whether the page rendered the theme the leg asked for (`false` when the app re-applied
its own after the stamp, `null` when it could not be read); `theme_observed` is `{attr, luminance, rendered}`.
The walk records it and never fights the app for it.
A full-page capture never fails its screen: a page over the
engines' 32767 device-px limit is captured clipped to it, any other
capture error skips it, and the screen keeps its metrics with a `note`.

Usage (normally via capture.py):

    <target-venv-python> walk.py --url URL --out DIR --devices iphone,desktop
        [--scaffold E:/automation/project-scaffolding] [--params params.json]
        [--review review.json]
    <target-venv-python> walk.py --url URL --out DIR --synthetic --map-walk DIR/map_plan.json --devices iphone,desktop
    <target-venv-python> walk.py --emit-script DIR/script.js [--scaffold E:/automation/project-scaffolding]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import re
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import map_walk  # noqa: E402
import measure  # noqa: E402
import measure_js_fit  # noqa: E402
import plan  # noqa: E402
from tells import row_walk, state_walk  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fleet_core import runtime_files  # noqa: E402

log = logging.getLogger("design_review.walk")

SETTLE_MS = 2500       # after goto — the prototype's numbers were taken with these waits
TAB_SETTLE_MS = 2200
DETAILS_SETTLE_MS = 1200
DIALOG_SETTLE_MS = 500
STEP_SETTLE_MS = 1200
STEP_TARGET_WAIT_MS = 5000   # a step target not attached by then is absent from this app state
WAIT_MS_MAX = 30000          # the ceiling on a declared `wait_ms` / tab `ready` wait: a target may wait longer, never forever
READY_WAIT_MS = 15000        # how long a declared tab `ready` selector is waited for before the tab is captured as it stands
GEAR_WAIT_MS = 1000          # the base page has settled (SETTLE_MS); a gear not visible this much later is not there
# The glance card's late reads: after the tab settles, wait for no request in flight for IDLE_QUIET_MS, at
# most IDLE_WAIT_MS. A page that never goes quiet is read as unmeasured, never as settled. Streams never finish, so
# an EventSource or WebSocket is not a read in flight.
IDLE_WAIT_MS = 10000
IDLE_QUIET_MS = 500
IDLE_POLL_MS = 100
_STREAM_TYPES = frozenset({"eventsource", "websocket"})
# The vendored home-head gear is an icon-only button named "Settings": found by role and name.
_SETTINGS_NAME = re.compile(r"^\s*settings\s*$", re.I)
DEFAULT_TIMEOUT_MS = 15000
FIT_SETTLE_MS = 400     # after a viewport resize: the overlay re-lays out on the media query and the resize event
# Neither engine captures an image over this many device px on a side: an iPhone (3x) page
# over ~10,900 CSS px tall fails its full-page screenshot.
SCREENSHOT_MAX_PX = 32767
_PAGE_SIZE_JS = ("() => ({dpr: devicePixelRatio, width: document.documentElement.scrollWidth,"
                 " height: document.documentElement.scrollHeight})")

_TABS_JS = """
sel => { const list = document.querySelector('[role=tablist]'); const root = list || document;
  return [...root.querySelectorAll(sel)].map((t, i) => ({
    index: i,
    id: t.dataset.tab || (t.getAttribute('aria-controls') || '').replace(/^pane[-_]?/i, '') || t.id || t.textContent.trim().toLowerCase()
  })); }
"""
# Open every closed `<details>` under `root`, but only one popover per family: a disclosure
# whose body is positioned over the page (a row's menu) is one of a family -- its `name` group, else
# its first class -- of which the app shows one at a time, so opening them all stacks menus that never
# coexist. The first of each family opens (or the one already open stays); inline disclosures all open.
_OPEN_ALL_JS = """
const openAll = (root) => {
  const popover = d => [...d.children].some(c => c.tagName !== 'SUMMARY' && /^(absolute|fixed)$/.test(getComputedStyle(c).position));
  const family = d => d.getAttribute('name') || d.classList[0] || '';
  const all = [...root.querySelectorAll('details')]; const shown = new Set();
  all.forEach(d => { if (d.open && popover(d)) shown.add(family(d)); });
  let n = 0; all.forEach(d => { if (d.open) return;
    if (popover(d)) { if (shown.has(family(d))) return; shown.add(family(d)); }
    d.open = true; d.__designReviewOpened = true; n++; });
  return n; };
"""
_OPEN_DETAILS_JS = """
() => { const pane = document.querySelector('[role=tabpanel]:not([hidden])')
  || document.querySelector('section.pane:not([hidden])') || document.querySelector('main') || document.body;
  """ + _OPEN_ALL_JS + """ return openAll(pane); }
"""
# Dialogs and extra steps: the open dialog when there is one, else the page.
_OPEN_SCOPE_DETAILS_JS = """
() => { const root = document.querySelector('dialog[open]') || document.body;
  """ + _OPEN_ALL_JS + """ return openAll(root); }
"""
_DIALOG_IDS_JS = "() => [...document.querySelectorAll('dialog[id]')].map(d => d.id)"
# Is the element inside any no_go selector? An invalid selector fails closed.
_NO_GO_JS = "(el, sels) => sels.some(s => { try { return !!el.closest(s); } catch (e) { return true; } })"


class NoGo(Exception):
    """A step's click target sits inside a declared `no_go` selector."""


class GearAbsent(Exception):
    """The page has no button named "Settings" to open."""


class TargetAbsent(Exception):
    """A step's target never attached: the surface does not exist in this app state (an empty list)."""


def bounded_wait_ms(value: object, default: int) -> int:
    """A declared wait in ms: `default` when absent or not a positive integer, capped at WAIT_MS_MAX."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return default
    return min(value, WAIT_MS_MAX)


def step_clicks(step: dict) -> List[str]:
    """The step's click sequence: `clicks = [...]`, else the single `click`."""
    clicks = step.get("clicks")
    if isinstance(clicks, list):
        return [str(c) for c in clicks if c]
    return [str(step["click"])] if step.get("click") else []


def load_geometry_js(scaffold_root: Optional[str]) -> Optional[str]:
    """`_EFFECTIVE_RECT_JS` from project-scaffolding's `tests/e2e/_geometry.py`.

    Imported from the scaffold checkout rather than copied: the issue is
    explicit that a second implementation must not exist. The module imports
    `playwright.sync_api` at top level, which is why this runs here (target
    venv) and not in `measure.py`. Returns `None` when the file is absent or
    the constant is gone (a rename upstream surfaces as `GEOMETRY_MISSING`).
    The public `EFFECTIVE_RECT_JS` name is preferred; the underscored one is
    what the scaffold ships today.
    """
    if not scaffold_root:
        return None
    path = Path(scaffold_root) / "tests" / "e2e" / "_geometry.py"
    if not path.is_file():
        log.warning("GEOMETRY_MISSING: %s not found", path)
        return None
    # security-exempt: a fixed file under the scaffold checkout the operator names
    spec = importlib.util.spec_from_file_location("_fleet_geometry", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    # Registered before exec: its `@dataclass`es resolve `sys.modules[__module__]`
    # at class-creation time, which is None for an unregistered module.
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001 — a broken scaffold file is a missing geometry, reported
        log.warning("GEOMETRY_MISSING: %s failed to import: %s", path, exc)
        return None
    js = getattr(module, "EFFECTIVE_RECT_JS", None) or getattr(module, "_EFFECTIVE_RECT_JS", None)
    return str(js) if js else None


def load_pacer(ctx, url: str) -> Optional[object]:
    """The shared `PacedWalk` over `ctx` for a loopback URL with a port, else `None` (a `file://` page has no port).

    The helper is project-scaffolding's vendored `tests/e2e/_paced_browser.py`, read from this repo's checkout. A
    helper that cannot be loaded is logged and the walk goes unpaced, which `walk.log` says: it is never silent.
    """
    port = urlparse(url).port
    if port is None:
        return None
    path = Path(__file__).resolve().parents[3] / "tests" / "e2e" / "_paced_browser.py"
    try:
        spec = importlib.util.spec_from_file_location("_fleet_paced_browser", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"no loader for {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.PacedWalk(ctx, port)
    except Exception as exc:  # noqa: BLE001 — a missing or broken helper is an unpaced walk, said so
        log.warning("⚠️ PACING NOT CONFIRMED: could not load %s (%s); the walk is not held to a TIME_WAIT budget", path, exc)
        return None


class TouchLost(Exception):
    """A touch leg's page reads `(pointer: fine)` and re-applying the emulation did not bring `coarse` back."""


def classify_error(exc: BaseException) -> str:
    """Map a Playwright failure to one of the distinct walk reasons."""
    text = f"{type(exc).__name__}: {exc}"
    lowered = text.lower()
    if "timeout" in lowered:
        return "TIMEOUT"
    if any(k in lowered for k in ("err_connection_refused", "could not connect", "connection refused", "econnrefused")):
        return "NOT_LISTENING"
    if isinstance(exc, TouchLost):
        return "TOUCH_LOST"
    return "RENDER_FAILED"


class _Inflight:
    """The page's requests still in flight, counted from Playwright's request events: it listens, never intercepts."""

    def __init__(self, page) -> None:
        self.pending: Dict[object, str] = {}
        page.on("request", self._start)
        page.on("requestfinished", self._end)
        page.on("requestfailed", self._end)

    def _start(self, request) -> None:
        if request.resource_type not in _STREAM_TYPES:
            self.pending[request] = request.url

    def _end(self, request) -> None:
        self.pending.pop(request, None)

    def wait_quiet(self, page) -> Dict[str, object]:
        """Wait until nothing has been in flight for IDLE_QUIET_MS, at most IDLE_WAIT_MS; never clicks, never reloads."""
        waited = quiet = 0
        while waited < IDLE_WAIT_MS:
            quiet = quiet + IDLE_POLL_MS if not self.pending else 0
            if quiet >= IDLE_QUIET_MS:
                return {"idle": True, "idle_ms": waited}
            page.wait_for_timeout(IDLE_POLL_MS)
            waited += IDLE_POLL_MS
        # Only the path: the walk's base URL is loopback, and a query string may carry data.
        paths = sorted({re.sub(r"^[a-z]+://[^/]*", "", url).split("?")[0] or "/" for url in self.pending.values()})
        return {"idle": False, "idle_ms": waited, "pending": paths[:5]}


def _record(**fields: object) -> Dict[str, object]:
    base: Dict[str, object] = {
        "id": None, "device": None, "theme": None, "view": None, "kind": None,
        "status": "ok", "reason": None, "error": None,
        "screenshot": None, "screenshot_full": None, "note": None, "metrics": None,
        "theme_applied": None, "theme_observed": None,
    }
    base.update(fields)
    return base


def _shot(page, shots: Path, name: str) -> str:
    path = shots / f"{name}.png"
    page.screenshot(path=str(path))
    return path.name


def _full_shot(page, shots: Path, name: str,
               after_full: Optional[Callable[[], None]] = None) -> Tuple[Optional[str], Optional[str]]:
    """The full-page capture and a note; never fatal to the screen, whose metrics don't need it.

    A page over the engine's SCREENSHOT_MAX_PX limit is captured clipped to its first
    SCREENSHOT_MAX_PX device px; a capture that still fails is skipped. The note says which.
    """
    path = shots / f"{name}-full.png"
    try:
        try:
            page.screenshot(path=str(path), full_page=True)
            return path.name, None
        except Exception as exc:  # noqa: BLE001 — Playwright's Error; only the size limit gets a clipped retry
            if str(SCREENSHOT_MAX_PX) not in str(exc):
                raise
            size = page.evaluate(_PAGE_SIZE_JS)
            limit = int(SCREENSHOT_MAX_PX // (float(size["dpr"]) or 1.0))
            clip = {"x": 0, "y": 0, "width": min(int(size["width"]), limit), "height": min(int(size["height"]), limit)}
            page.screenshot(path=str(path), full_page=True, clip=clip)
            log.info("clipped the full-page capture of %s to %d of %d CSS px", name, clip["height"], size["height"])
            return path.name, (f"full-page capture clipped to the first {clip['height']} of {size['height']} CSS px "
                               f"(engine limit {SCREENSHOT_MAX_PX} device px)")
    except Exception as exc:  # noqa: BLE001 — a lost capture is a note, the metrics still stand
        first = str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__
        log.warning("skipped the full-page capture of %s: %s", name, first)
        return None, f"full-page capture skipped: {first}"
    finally:
        if after_full:
            after_full()


TRANSITION_SETTLE_MS = 1500   # a restore flips every (pointer: coarse) rule at once; their CSS transitions start from the fine-pointer value
# Flipping the media query starts every `transition` the coarse rules change (the nav's inactive label colour), and a
# read in the same tick sees its first frame. `getAnimations()` forces the style update that starts them; infinite
# animations are not CSSTransitions, so a spinner never holds this up, and the wait is bounded either way.
_SETTLE_TRANSITIONS_JS = """
ms => Promise.race([
  Promise.all(document.getAnimations().filter(a => a instanceof CSSTransition).map(a => a.finished.catch(() => {}))),
  new Promise(done => setTimeout(done, ms))]).then(() => undefined)
"""


def touch_restorer(ctx, page, engine: str, ctx_args: dict) -> Optional[Callable[[], None]]:
    """Re-enable touch emulation after a Chromium full-page screenshot.

    A `full_page=True` capture resizes the Chromium viewport and drops the
    device descriptor's touch emulation: `(pointer: coarse)` turns into
    `(pointer: fine)` and `maxTouchPoints` into 0 until the page is closed,
    reloads included, so every later screen measures the desktop layout.
    CDP `Emulation.setTouchEmulationEnabled` puts it back, and the transitions that flip starts are let to finish
    so the next measure reads their end values. `None` for WebKit (unaffected) and for a context without
    touch (desktop).
    """
    if engine != "chromium" or not ctx_args.get("has_touch"):
        return None
    cdp = ctx.new_cdp_session(page)

    def restore() -> None:
        cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 1})
        page.evaluate(_SETTLE_TRANSITIONS_JS, TRANSITION_SETTLE_MS)

    return restore


_POINTER_COARSE_JS = "() => matchMedia('(pointer: coarse)').matches"


def read_metrics(page, script: str, params: dict, retouch: Optional[Callable[[], None]]) -> object:
    """Run the measurement script, on a touch page only while it reads `(pointer: coarse)`.

    A Chromium touch leg that reads `fine` has lost its emulation (a full-page capture, or any resize, drops
    it), and the vendored nav's coarse-pointer rules would not apply to what is measured. One re-apply is tried;
    a page still fine raises `TouchLost`, so the screen is `unmeasured` and never scored on the desktop layout.
    `retouch` is None for WebKit and for a context without touch: nothing to hold the page to.
    """
    if retouch is not None and not page.evaluate(_POINTER_COARSE_JS):
        log.warning("pointer read fine on a touch leg; re-applying touch emulation before measuring")
        retouch()
        if not page.evaluate(_POINTER_COARSE_JS):
            raise TouchLost("(pointer: coarse) is false after re-applying touch emulation")
    return page.evaluate(script, params)


def _open_scope_details(page, shots: Path, sid: str,
                        after_full: Optional[Callable[[], None]] = None) -> Tuple[Optional[str], Optional[str]]:
    """Open every closed `<details>` in the dialog or page; the full screenshot of that state, if any opened, and its note."""
    opened = int(page.evaluate(_OPEN_SCOPE_DETAILS_JS) or 0)
    if not opened:
        return None, None
    page.wait_for_timeout(DETAILS_SETTLE_MS)
    log.info("opened %d details on %s", opened, sid)
    return _full_shot(page, shots, sid, after_full)


def _failed(device: str, theme: str, view: str, kind: str, reason: str, exc: BaseException,
            status: str = "error") -> Dict[str, object]:
    """The record of a screen that could not be captured; the caller logs it, at the level its arm warrants."""
    return _record(id=plan.screen_id(device, theme, view), device=device, theme=theme, view=view,
                   kind=kind, status=status, reason=reason, error=str(exc)[:300])


class _Leg:
    """One device x theme leg: its page, the screens recorded so far, and the helpers every screen kind shares.

    `find_tabs` must run once the base page is open; the tab and extra-step legs read what it found.
    """

    def __init__(self, page, device: str, theme: str, args: argparse.Namespace, script: str, params: dict,
                 shots: Path, retouch: Optional[Callable[[], None]], tab_selector: str, no_go: List[str],
                 inflight: _Inflight, tab_ready: Optional[Dict[str, str]] = None, phone: bool = False,
                 pace: Optional[object] = None) -> None:
        self.page, self.device, self.theme, self.args = page, device, theme, args
        self.phone, self.pace = phone, pace
        self.script, self.params, self.shots, self.retouch = script, params, shots, retouch
        self.tab_selector, self.no_go = tab_selector, no_go
        self.tab_ready = tab_ready or {}
        self.inflight = inflight
        self.screens: List[Dict[str, object]] = []
        self.tabs: List[dict] = []
        self.tablist = page

    def sid(self, view: str) -> str:
        return plan.screen_id(self.device, self.theme, view)

    def failed(self, view: str, kind: str, reason: str, exc: BaseException, status: str = "error") -> None:
        self.screens.append(_failed(self.device, self.theme, view, kind, reason, exc, status))

    def stamp_theme(self) -> None:
        self.page.evaluate("t => { document.documentElement.dataset.theme = t; }", self.theme)

    def theme_fields(self) -> Dict[str, object]:
        """Which theme this screen actually rendered; unknown when the page cannot be read.

        The app owns its theme, so a mismatch is recorded and never fought: no re-stamping here.
        """
        try:
            applied, seen = measure.theme_agreement(self.theme, self.page.evaluate(measure.RENDERED_THEME_JS))
        except Exception as exc:  # noqa: BLE001 — an unreadable page is an unknown theme, not a failed screen
            log.warning("could not read the rendered theme: %s", str(exc)[:200])
            return {}
        if applied is False:
            log.warning("theme not applied: asked for %s, rendered %s", self.theme, (seen or {}).get("rendered"))
        return {"theme_applied": applied, "theme_observed": seen}

    def open_base(self) -> None:
        if self.pace is not None:
            self.pace.wait_for_budget()   # type: ignore[attr-defined]
        self.page.goto(self.args.url, wait_until="domcontentloaded")
        self.stamp_theme()
        self.page.wait_for_timeout(SETTLE_MS)

    def find_tabs(self) -> None:
        """The primary tabs (a lone root screen when there are none) and the tablist they sit in."""
        page = self.page
        self.tabs = page.evaluate(_TABS_JS, self.tab_selector) or [{"index": None, "id": "root"}]
        self.tablist = page.locator("[role=tablist]").first if page.locator("[role=tablist]").count() else page

    def open_tab(self, index: object) -> Dict[str, object]:
        """Click one primary tab and let it settle; the record of its declared `ready` wait, `{}` when none is declared."""
        self.tablist.locator(self.tab_selector).nth(int(index)).click()
        self.page.wait_for_timeout(TAB_SETTLE_MS)
        tab_id = next((t["id"] for t in self.tabs if t["index"] == index), None)
        selector = self.tab_ready.get(str(tab_id)) if tab_id else None
        return {"ready": self.wait_ready(selector)} if selector else {}

    def wait_ready(self, selector: str) -> Dict[str, object]:
        """Wait up to READY_WAIT_MS for a tab's declared `ready` selector to attach; never clicks, never retries.

        A selector that never attaches does not fail the screen: the tab is captured as it stands and the record
        says `met: false`, so a loading state is named, not scored as the app.
        """
        try:
            self.page.locator(selector).first.wait_for(state="attached", timeout=READY_WAIT_MS)
            met = True
        except Exception as exc:  # noqa: BLE001 — Playwright's TimeoutError, the only way wait_for fails here
            if classify_error(exc) != "TIMEOUT":
                raise
            met = False
            log.warning("tab ready selector %s not attached within %d ms", selector, READY_WAIT_MS)
        return {"selector": selector, "wait_ms": READY_WAIT_MS, "met": met}

    def read_glance(self) -> Dict[str, object]:
        """The tab's first card at first paint against now, once the late reads have landed.

        Read before anything opens a disclosure, which would change the card itself. A page whose requests never go
        quiet within the bound is `not_idle` whatever the card showed: its reads may still be landing.
        """
        idle = self.inflight.wait_quiet(self.page)
        try:
            seen = self.page.evaluate(measure.GLANCE_READ_JS)
        except Exception as exc:  # noqa: BLE001 -- an unreadable tracker is an unmeasured card, not a failed tab
            log.warning("could not read the glance card tracker: %s", str(exc)[:200])
            return {"state": "error", "error": str(exc)[:200], **idle}
        glance = dict(seen) if isinstance(seen, dict) else {"state": "unavailable"}
        if not idle["idle"]:
            glance["state"] = "not_idle"
        glance.update(idle)
        return glance

    def read_fit(self, primary: Optional[str]) -> Optional[Dict[str, object]]:
        """The open overlays' fit at each of `plan.FIT_VIEWPORTS`; `None` off a phone leg, where no sheet is judged.

        Read first at the leg's own viewport, which is enough when nothing is open. With an overlay open the page is
        resized to each phone viewport in turn (the one it already has is not resized) and put back, with the touch
        emulation a Chromium resize drops.
        """
        if not self.phone:
            return None
        page = self.page
        params = {"primary": primary, "primaryFallback": self.params.get("primarySelector"),
                  "exclude": self.params.get("excludeSelectors") or []}
        start = dict(page.viewport_size or {})
        native = page.evaluate(measure_js_fit.FIT_JS, params)
        if not native.get("roots"):
            return {"viewports": [{"viewport": f"{native['vw']}x{native['vh']}", **native}]}
        views: List[Dict[str, object]] = []
        try:
            for size in plan.FIT_VIEWPORTS:
                if size != start:
                    page.set_viewport_size(size)
                    page.wait_for_timeout(FIT_SETTLE_MS)
                    seen = page.evaluate(measure_js_fit.FIT_JS, params)
                else:
                    seen = native
                views.append({"viewport": f"{size['width']}x{size['height']}", **seen})
        finally:
            if dict(page.viewport_size or {}) != start:
                page.set_viewport_size(start)
                page.wait_for_timeout(FIT_SETTLE_MS)
                if self.retouch is not None:
                    self.retouch()
        return {"viewports": views}

    def capture(self, sid: str, view: str, kind: str, before_record: Optional[Callable[[], None]] = None,
                primary: Optional[str] = None, **extra: object) -> None:
        """Screenshot, open the scope's details, measure and record the screen in front of the walk.

        The overlay's fit is read first, as it opened: opening every disclosure in it afterwards would grow it past
        what a person sees. `before_record` runs after the theme is read and before the record lands (a dialog closes there).
        """
        shot = _shot(self.page, self.shots, sid)
        fit = self.read_fit(primary)
        full, note = _open_scope_details(self.page, self.shots, sid, self.retouch)
        metrics = read_metrics(self.page, self.script, self.params, self.retouch)
        if fit is not None and isinstance(metrics, dict):
            metrics["fit"] = fit
        observed = self.theme_fields()
        if before_record:
            before_record()
        self.screens.append(_record(id=sid, device=self.device, theme=self.theme, view=view, kind=kind,
                                    screenshot=shot, screenshot_full=full, note=note, metrics=metrics, **observed, **extra))
        log.info("ok %s", sid)

    def step_failed(self, sid: str, view: str, exc: Exception, absent: type, absent_reason: str) -> None:
        """The Settings gear's and the extra steps' shared arms: target absent, refused by no_go, or failed."""
        if isinstance(exc, absent):
            self.failed(view, "step", absent_reason, exc, status="absent")
            log.info("absent %s: %s", sid, exc)
        elif isinstance(exc, NoGo):
            self.failed(view, "step", "NO_GO", exc)
            log.warning("NO_GO %s: %s", sid, exc)
        else:
            self.failed(view, "step", classify_error(exc), exc)
            log.warning("FAIL %s: %s", sid, str(exc)[:200])

    def refuse_no_go(self, loc, label: str):
        """`loc` itself, refused when its element sits inside a no_go selector."""
        if self.no_go and loc.evaluate(_NO_GO_JS, self.no_go):
            raise NoGo(f"{label} sits inside a no_go selector")
        return loc

    def guarded(self, selector: str, wait_ms: int = STEP_TARGET_WAIT_MS, visible: bool = False):
        """The first match for `selector`: absent when it never attaches in `wait_ms`, refused inside a no_go selector.

        The wait only polls for the element; the one click that follows is never retried. `visible` takes the first
        match a person could click: a surface map's selector often matches the same control in hidden panes too.
        """
        found = self.page.locator(selector)
        loc = (found.locator("visible=true") if visible else found).first
        try:
            loc.wait_for(state="attached", timeout=wait_ms)
        except Exception as exc:  # noqa: BLE001 — Playwright's TimeoutError, the only way wait_for fails here
            if classify_error(exc) != "TIMEOUT":
                raise
            raise TargetAbsent(f"{selector} never appeared within {wait_ms} ms") from exc
        return self.refuse_no_go(loc, selector)


def _walk_tabs(leg: _Leg) -> None:
    """Each primary tab: screenshot, open the pane's details, full screenshot, measure."""
    page = leg.page
    for tab in leg.tabs:
        view = str(tab["id"] or f"tab{tab['index']}")
        sid = leg.sid(view)
        try:
            ready: Dict[str, object] = leg.open_tab(tab["index"]) if tab["index"] is not None else {}
            glance = leg.read_glance()
            shot = _shot(page, leg.shots, sid)
            fit = leg.read_fit(None)
            page.evaluate(_OPEN_DETAILS_JS)
            page.wait_for_timeout(DETAILS_SETTLE_MS)
            full, note = _full_shot(page, leg.shots, sid, leg.retouch)
            metrics = read_metrics(page, leg.script, leg.params, leg.retouch)
            if isinstance(metrics, dict):
                metrics["glance"] = glance
                if fit is not None:
                    metrics["fit"] = fit
            leg.screens.append(_record(id=sid, device=leg.device, theme=leg.theme, view=view, kind="tab",
                                       screenshot=shot, screenshot_full=full, note=note, metrics=metrics,
                                       **leg.theme_fields(), **ready))
            log.info("ok %s", sid)
        except Exception as exc:  # noqa: BLE001 — the walk must continue past one broken tab
            reason = classify_error(exc)
            leg.failed(view, "tab", "TAB_FAILED" if reason == "RENDER_FAILED" else reason, exc)
            log.warning("FAIL %s: %s", sid, str(exc)[:200])


def _walk_dialogs(leg: _Leg) -> None:
    """Each `dialog[id]`, opened with `showModal()`, captured, then closed."""
    page = leg.page
    for did in page.evaluate(_DIALOG_IDS_JS) or []:
        view = f"dialog-{did}"
        sid = leg.sid(view)
        try:
            page.evaluate("id => document.getElementById(id).showModal()", did)
            page.wait_for_timeout(DIALOG_SETTLE_MS)
            leg.capture(sid, view, "dialog", lambda: page.evaluate("id => document.getElementById(id).close()", did))
        except Exception as exc:  # noqa: BLE001
            leg.failed(view, "dialog", "TOUCH_LOST" if isinstance(exc, TouchLost) else "DIALOG_FAILED", exc)
            log.warning("FAIL %s: %s", sid, str(exc)[:200])


def _walk_settings_gear(leg: _Leg) -> None:
    """The Settings pane behind the header gear: reviewed on every app, with no declaration."""
    page = leg.page
    gear_view = plan.SETTINGS_GEAR_VIEW
    gear_sid = leg.sid(gear_view)
    try:
        leg.open_base()
        gear = page.get_by_role("button", name=_SETTINGS_NAME).locator("visible=true").first
        try:
            gear.wait_for(state="attached", timeout=GEAR_WAIT_MS)
        except Exception as exc:  # noqa: BLE001 — Playwright's TimeoutError: no such button on this page
            if classify_error(exc) != "TIMEOUT":
                raise
            raise GearAbsent("no visible button named Settings") from exc
        leg.refuse_no_go(gear, "the Settings gear").click()
        page.wait_for_timeout(STEP_SETTLE_MS)
        leg.capture(gear_sid, gear_view, "step")
    except Exception as exc:  # noqa: BLE001
        leg.step_failed(gear_sid, gear_view, exc, GearAbsent, "SETTINGS_GEAR_ABSENT")


def _walk_extra_steps(leg: _Leg, review: dict) -> None:
    """Each declared `[design.review].extra_steps` entry, after a fresh `goto`."""
    page = leg.page
    for step in review.get("extra_steps", []) or []:
        if not isinstance(step, dict) or not step.get("id"):
            continue
        if step.get("synthetic") and not leg.args.synthetic:
            continue  # never against the live app: it may open a surface (a session) the walk must not attach to
        clicks = step_clicks(step)
        if not clicks and not step.get("open"):
            continue
        view = f"{step.get('tab', 'root')}-{step['id']}"
        sid = leg.sid(view)
        declared = [c for c in clicks if c in leg.no_go]
        if declared:
            leg.screens.append(_record(id=sid, device=leg.device, theme=leg.theme, view=view, kind="step",
                                       status="error", reason="NO_GO", error=f"{declared[0]} is declared no_go"))
            continue
        wait_ms = bounded_wait_ms(step.get("wait_ms"), STEP_TARGET_WAIT_MS)
        declared_wait = {"wait_ms": wait_ms} if "wait_ms" in step else {}
        opens_overlay = step.get("overlay") is True
        primary = str(step["primary"]) if step.get("primary") else None
        try:
            leg.open_base()
            tab_id = step.get("tab")
            if tab_id:
                idx = next((t["index"] for t in leg.tabs if t["id"] == tab_id), None)
                if idx is not None:
                    leg.open_tab(idx)
            if step.get("open"):
                leg.guarded(str(step["open"]), wait_ms).evaluate("d => { d.open = true; }")
                page.wait_for_timeout(DETAILS_SETTLE_MS)
            for selector in clicks:
                leg.guarded(selector, wait_ms).click()
                page.wait_for_timeout(STEP_SETTLE_MS)
            leg.capture(sid, view, "step", primary=primary, **({"overlay": True} if opens_overlay else {}), **declared_wait)
        except Exception as exc:  # noqa: BLE001
            leg.step_failed(sid, view, exc, TargetAbsent, "STEP_TARGET_ABSENT")
            if opens_overlay:
                leg.screens[-1]["overlay"] = True   # an absent overlay is not confirmed, never read as no overlay


def _start_leg(pw, browser, device: str, theme: str, args: argparse.Namespace, script: str, params: dict, review: dict,
               shots: Path) -> "tuple[object, _Leg]":
    """A fresh context and page for one device x theme leg, with nothing loaded yet: `(context, leg)`."""
    profile = plan.DEVICES[device]
    ctx_args: dict = dict(pw.devices[profile["descriptor"]]) if "descriptor" in profile else {"viewport": dict(profile["viewport"])}
    # security-exempt: the app under review on this PC, whose certificate names the tailnet host
    ctx = browser.new_context(ignore_https_errors=True, color_scheme=theme, **ctx_args)
    key = review.get("theme_storage_key")
    if key:
        ctx.add_init_script(f"try{{localStorage.setItem({json.dumps(str(key))},{json.dumps(theme)})}}catch(e){{}}")
    # The glance tracker watches the first card under the header from the first frame of every load; it only reads.
    ctx.add_init_script(measure.GLANCE_TRACK_JS)
    page = ctx.new_page()
    page.set_default_timeout(args.timeout_ms)
    inflight = _Inflight(page)
    retouch = touch_restorer(ctx, page, profile["engine"], ctx_args)
    tab_selector = str(review.get("tab_selector") or "[role=tab]")
    # A synthetic run walks a throwaway instance: its own no_go, when declared, replaces the live list.
    synth = review.get("synthetic") if isinstance(review.get("synthetic"), dict) else {}
    no_go_src = synth.get("no_go") if args.synthetic and isinstance(synth.get("no_go"), list) else review.get("no_go", [])
    declared_ready = review.get("tab_ready") if isinstance(review.get("tab_ready"), dict) else {}
    tab_ready = {str(k): str(v) for k, v in declared_ready.items() if k and v}
    pace = load_pacer(ctx, args.url)
    phone = bool(ctx_args.get("has_touch")) and int((ctx_args.get("viewport") or {}).get("width") or 0) <= plan.PHONE_MAX_WIDTH
    return ctx, _Leg(page, device, theme, args, script, params, shots, retouch, tab_selector,
                     [str(s) for s in no_go_src], inflight, tab_ready, phone, pace)


def walk_context(pw, device: str, theme: str, args: argparse.Namespace, script: str,
                 params: dict, review: dict, shots: Path, drive_states: bool = False,
                 read_rows: bool = False) -> List[Dict[str, object]]:
    """Every screen for one device x theme leg: the tabs, the dialogs, the Settings gear, the extra steps, the driven states, the rows."""
    try:
        browser = getattr(pw, plan.DEVICES[device]["engine"]).launch()
    except Exception as exc:  # noqa: BLE001 — a missing engine is a per-device fact, not a crash
        return [_failed(device, theme, "root", "tab", "BROWSER_FAILED", exc)]
    ctx, leg = _start_leg(pw, browser, device, theme, args, script, params, review, shots)

    try:
        leg.open_base()
    except Exception as exc:  # noqa: BLE001
        leg.failed("root", "tab", classify_error(exc), exc)
        ctx.close()
        browser.close()
        return leg.screens

    leg.find_tabs()
    _walk_tabs(leg)
    _walk_dialogs(leg)
    _walk_settings_gear(leg)
    _walk_extra_steps(leg, review)

    if leg.pace is not None:
        log.info("✅ %s", leg.pace.report())  # type: ignore[attr-defined]
    ctx.close()
    def fresh() -> "tuple[object, _Leg]":
        return _start_leg(pw, browser, device, theme, args, script, params, review, shots)

    if drive_states:
        state_walk.walk(fresh, leg.screens)
    if read_rows:
        row_walk.walk(fresh, leg.screens, opens=args.synthetic)
    browser.close()
    return leg.screens


def walk_map(pw, legs: Dict[str, str], entries: List[dict], args: argparse.Namespace, script: str, params: dict,
             review: dict, out: Path) -> None:
    """Open every planned surface-map entry on the phone, then the ones left on the desktop, one `map/<id>.json` each."""
    results: Dict[str, dict] = {}

    def save(surface: str, result: dict, screens: list) -> None:
        runtime_files.save_text(out / "map" / f"{surface}.json",
                                json.dumps({"id": surface, "result": result, "screens": screens}), encoding="utf-8")

    runtime_files.make_dirs(out / "map", parents=True, exist_ok=True)
    for band in plan.MAP_BANDS:
        device = legs.get(band)
        if not device or not any(band in e["bands"] for e in entries):
            continue
        try:
            browser = getattr(pw, plan.DEVICES[device]["engine"]).launch()
        except Exception as exc:  # noqa: BLE001 — a missing engine leaves this band's entries not attempted, said so
            log.warning("BROWSER_FAILED map walk on %s: %s", device, str(exc)[:200])
            continue
        ctx, leg = _start_leg(pw, browser, device, plan.THEMES[0], args, script, params, review, out / "shots")
        map_walk.walk_band(leg, band, entries, results, save, STEP_SETTLE_MS, TargetAbsent, NoGo, classify_error)
        ctx.close()   # type: ignore[attr-defined]
        browser.close()


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="design-review read-only browser walk (target-venv child)")
    ap.add_argument("--url")
    ap.add_argument("--out", help="run directory (screens.json, walk.json, shots/)")
    ap.add_argument("--emit-script", default=None,
                    help="write the page script (scaffold geometry spliced in) to this file, print GEOMETRY=, and exit: "
                         "no browser starts (`measure --e2e` hands it to the e2e suite's capture hook, #1498)")
    ap.add_argument("--devices", default=",".join(plan.DEFAULT_DEVICES))
    ap.add_argument("--scaffold", default=None, help="project-scaffolding root for tests/e2e/_geometry.py")
    ap.add_argument("--params", default=None, help="JSON file with the measurement params")
    ap.add_argument("--review", default=None, help="JSON file with the target's [design.review] block")
    ap.add_argument("--timeout-ms", type=int, default=DEFAULT_TIMEOUT_MS)
    ap.add_argument("--synthetic", action="store_true",
                    help="the URL is the target's synthetic instance: run synthetic steps under its no_go (#995)")
    ap.add_argument("--map-walk", default=None,
                    help="JSON plan of the surface-map entries to open instead of the ordinary walk; needs --synthetic")
    args = ap.parse_args(argv)
    if args.map_walk and not args.synthetic:
        ap.error("--map-walk opens triggers written for a throwaway instance: it needs --synthetic")

    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    if args.emit_script:
        geometry = load_geometry_js(args.scaffold)
        runtime_files.save_text(Path(args.emit_script), measure.build_script(geometry), encoding="utf-8")
        print(f"GEOMETRY={'loaded' if geometry else 'GEOMETRY_MISSING'}")
        return 0
    if not args.url or not args.out:
        ap.error("--url and --out are required unless --emit-script is given")
    out = Path(args.out)
    shots = out / "shots"
    runtime_files.make_dirs(shots, parents=True, exist_ok=True)
    params = json.loads(Path(args.params).read_text(encoding="utf-8")) if args.params else measure.default_params()
    review = json.loads(Path(args.review).read_text(encoding="utf-8")) if args.review else {}
    geometry = load_geometry_js(args.scaffold)
    script = measure.build_script(geometry)
    devices = plan.device_list([d for d in args.devices.split(",") if d])

    from playwright.sync_api import sync_playwright  # noqa: E402 — the one Playwright import, target venv only

    if args.map_walk:
        todo = json.loads(Path(args.map_walk).read_text(encoding="utf-8"))
        with sync_playwright() as pw:
            walk_map(pw, todo["legs"], todo["open"], args, script, params, review, out)
        return 0
    screens: List[Dict[str, object]] = []
    info: Dict[str, object] = {"engines": {}, "geometry": "loaded" if geometry else "GEOMETRY_MISSING",
                               "started": time.time()}
    try:
        with sync_playwright() as pw:
            for device in devices:
                for theme in plan.THEMES:
                    t0 = time.time()
                    screens.extend(walk_context(pw, device, theme, args, script, params, review, shots,
                                                drive_states=args.synthetic and (device, theme) == (devices[0], plan.THEMES[0]),
                                                read_rows="descriptor" not in plan.DEVICES[device]))
                    info.setdefault("legs", {})[f"{device}-{theme}"] = round(time.time() - t0, 1)  # type: ignore[union-attr]
    finally:
        info["finished"] = time.time()
        runtime_files.save_text(out / "screens.json", json.dumps(screens, indent=1), encoding="utf-8")
        runtime_files.save_text(out / "walk.json", json.dumps(info, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
