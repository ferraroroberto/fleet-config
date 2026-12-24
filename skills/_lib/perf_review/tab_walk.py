"""The tab walk of /perf-review: open each primary view once and time what it waits for.

Part of the `load.py` Playwright child (the target's `.venv`), self-contained like it. The landing budgets
never see a view behind a tab, so a slow one only shows up here.

The tabs are the fleet's vendored nav (`.tabs .tab[data-tab]`), so no app needs configuring. Each one is
clicked once, on the throttled phone profile, and is **drawn** when every request it started has finished,
no new one has started for `QUIET_MS`, its pane shows no `aria-busy` element and its optional
`tab_ready` selector is visible. A tab that does not get there in time is `unsettled`, never a time.

Read-only: clicking a tab writes to an app's usage log, which /design-review reads as the owner's own
behaviour, so the walk's page drops every non-GET request before it leaves (`GUARD_JS`). Request
interception would do it too, but turns the HTTP cache off.
"""
from __future__ import annotations

import time
from typing import List
from urllib.parse import urlsplit

from playwright.sync_api import Error as PwError

QUIET_MS = 1000  # no new request for this long: the view asked for everything it was going to
TAB_TIMEOUT_MS = 30_000
WALK_BUDGET_MS = 60_000  # one app's whole walk; a tab past it is reported as not reached
TICK_MS = 50
POLL_GAP_S = 1.0  # a repeat GET of one path starting this long after the last is a poll, not what the view waits for
USAGE_PATH = "/usage/events"  # the vendored usage log's endpoint: dropping it costs the view nothing

# Answers a non-GET inside the page with an empty 204 and remembers it, for fetch, XHR and beacons.
GUARD_JS = """(() => {
  const blocked = window.__perfBlocked = [];
  const reads = (m) => ['GET', 'HEAD', 'OPTIONS'].includes(String(m || 'GET').toUpperCase());
  const note = (m, url) => {
    let path = '(unknown)';
    try { path = new URL(url, location.href).pathname; } catch (_) {}
    blocked.push(String(m).toUpperCase() + ' ' + path);
  };
  const realFetch = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const method = (init && init.method) || (input && input.method) || 'GET';
    if (reads(method)) return realFetch(input, init);
    note(method, (input && input.url) || input);
    return Promise.resolve(new Response(null, { status: 204 }));
  };
  const open = XMLHttpRequest.prototype.open;
  const send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.__perf = { method, url };
    return open.call(this, method, url, ...rest);
  };
  XMLHttpRequest.prototype.send = function (body) {
    const q = this.__perf;
    if (!q || reads(q.method)) return send.call(this, body);
    note(q.method, q.url);
    this.abort();
  };
  if (navigator.sendBeacon) navigator.sendBeacon = (url) => { note('POST', url); return true; };
})()"""

TABS_JS = """() => [...document.querySelectorAll('.tabs .tab[data-tab]')]
  .filter((b) => b.offsetWidth)
  .map((b) => ({tab: b.dataset.tab, pane: b.getAttribute('aria-controls') || '',
                active: b.getAttribute('aria-selected') === 'true'}))"""

CLICK_JS = """(tab) => {
  const b = [...document.querySelectorAll('.tabs .tab[data-tab]')].find((x) => x.dataset.tab === tab);
  if (!b || !b.offsetWidth) return false;
  b.click();
  return true;
}"""

# `busy`: a visible aria-busy element in the pane (or anywhere when the tab names no pane).
# `ready`: the declared selector is visible; true when none is declared.
STATE_JS = """([pane, selector]) => {
  const shown = (el) => el.getBoundingClientRect().width > 0 && getComputedStyle(el).visibility === 'visible';
  const root = (pane && document.getElementById(pane)) || document.body;
  const busy = [...(root.matches('[aria-busy="true"]') ? [root] : []), ...root.querySelectorAll('[aria-busy="true"]')];
  const el = selector ? document.querySelector(selector) : null;
  return {busy: busy.some(shown), ready: !selector || Boolean(el && shown(el))};
}"""

PAINTED_JS = "() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))"


class Recorder:
    """Every request of the walk's page, stamped with this process's clock as Chrome reports it."""

    def __init__(self, cdp, base: str) -> None:
        self.base, self.rows = base, {}
        cdp.on("Network.requestWillBeSent", self._sent)
        cdp.on("Network.responseReceived", self._received)
        cdp.on("Network.loadingFinished", self._done)
        cdp.on("Network.loadingFailed", self._failed)

    def _sent(self, ev) -> None:
        url = ev["request"]["url"]
        if not url.startswith(("http:", "https:")):
            return
        path = urlsplit(url).path if url.startswith(self.base) else "(external)"
        self.rows[ev["requestId"]] = {"key": url.split("?")[0], "path": path, "method": ev["request"]["method"],
                                      "start": time.monotonic(), "end": None, "failed": False,
                                      "stream": ev.get("type") == "EventSource"}

    def _received(self, ev) -> None:
        row = self.rows.get(ev["requestId"])
        if not row:
            return
        mime = str(ev["response"].get("mimeType", ""))
        row["stream"] = row["stream"] or mime.startswith(("text/event-stream", "multipart/x-mixed-replace"))
        row["failed"] = row["failed"] or ev["response"].get("status", 0) >= 500

    def _done(self, ev) -> None:
        row = self.rows.get(ev["requestId"])
        if row:
            row["end"] = time.monotonic()

    def _failed(self, ev) -> None:
        row = self.rows.get(ev["requestId"])
        if row:  # a request the app cancelled itself is over, not broken
            row.update(end=time.monotonic(), failed=not ev.get("canceled", False))


def waited(rows: List[dict], since: float) -> List[dict]:
    """The requests a view opened at `since` waits for: GETs started after it, without streams and polls.

    A repeat of one path starting more than `POLL_GAP_S` after the previous one is a poll; a burst of one path
    with different queries is one view's fan-out and is all waited for.
    """
    out, last = [], {}
    for r in sorted(rows, key=lambda r: r["start"]):
        if r["start"] < since or r["method"] != "GET" or r["stream"]:
            continue
        if r["key"] not in last or r["start"] - last[r["key"]] <= POLL_GAP_S:
            out.append(r)
        last[r["key"]] = r["start"]
    return out


def quiet(mine: List[dict], since: float, now: float) -> bool:
    """Every awaited request has finished and none has started or ended for `QUIET_MS`."""
    if any(r["end"] is None for r in mine):
        return False
    latest = max([since] + [r["end"] for r in mine])
    return now - latest >= QUIET_MS / 1000


def _settle(page, rec: Recorder, since: float, pane: str, selector: str, timeout_ms: float) -> dict:
    """Wait for the view opened at `since` to be drawn; `{state, drawn_ms, slowest, pending}`."""
    painted_at, painted_count = None, -1
    while True:
        page.wait_for_timeout(TICK_MS)
        mine = waited(list(rec.rows.values()), since)
        pending = [r for r in mine if r["end"] is None]
        now = time.monotonic()
        state = page.evaluate(STATE_JS, [pane, selector])
        drawn = not pending and not state["busy"] and state["ready"]
        if not drawn:
            painted_at = None
        elif painted_at is None or painted_count != len(mine):
            page.evaluate(PAINTED_JS)  # two frames: the response handlers have run and painted
            painted_at, painted_count = time.monotonic(), len(mine)
        done = [r for r in mine if r["end"] is not None]
        slow = max(done, key=lambda r: r["end"] - r["start"], default=None)
        slowest = {"path": slow["path"], "ms": round((slow["end"] - slow["start"]) * 1000)} if slow else None
        if painted_at is not None and quiet(mine, since, now):
            return {"state": "request-failed" if any(r["failed"] for r in mine) else "ok",
                    "drawn_ms": round((painted_at - since) * 1000), "slowest": slowest, "pending": []}
        if (now - since) * 1000 >= timeout_ms:
            return {"state": "unsettled", "drawn_ms": None, "slowest": slowest,
                    "pending": sorted({r["path"] for r in pending}), "waited_ms": round((now - since) * 1000)}


def _open_tab(page, rec: Recorder, tab: dict, selector: str, timeout_ms: float) -> dict:
    blocked_before = page.evaluate("() => window.__perfBlocked.length")
    since = time.monotonic()
    if not page.evaluate(CLICK_JS, tab["tab"]):
        return {"state": "not-clicked", "drawn_ms": None, "slowest": None, "pending": []}
    row = _settle(page, rec, since, tab["pane"], selector, timeout_ms)
    blocked = [b for b in page.evaluate("(n) => window.__perfBlocked.slice(n)", blocked_before)
               if not b.endswith(USAGE_PATH)]
    if blocked:  # the view may read its data by POST: what it drew without the answer is not its real time
        row.update(state="blocked", drawn_ms=None, pending=sorted(set(blocked)))
    return row


def walk(ctx, url: str, base: str, throttle: dict, tab_ready: dict) -> dict:
    """Open the app in a new page of `ctx`, then each tab but the landing one.

    `{"status": "ok"|"no-nav"|"error", "landing", "landing_state", "tabs": [...], "elapsed_ms"}`.
    """
    began = time.monotonic()
    page = ctx.new_page()
    try:
        page.add_init_script(GUARD_JS)
        cdp = ctx.new_cdp_session(page)
        cdp.send("Network.enable")
        cdp.send("Network.emulateNetworkConditions", throttle)
        rec = Recorder(cdp, base)
        # security-exempt: the address of the app under review, which the person who runs it names
        page.goto(url, wait_until="load")
        # the landing view's own reads must be over, or the first tab clicked is charged with them
        landing = _settle(page, rec, began, "", "", TAB_TIMEOUT_MS)
        tabs = page.evaluate(TABS_JS)
        if not tabs:
            return {"status": "no-nav", "tabs": []}
        out = []
        for tab in (t for t in tabs if not t["active"]):
            left = WALK_BUDGET_MS - (time.monotonic() - began) * 1000
            if left <= 0:
                out.append({"tab": tab["tab"], "state": "not-reached", "drawn_ms": None, "slowest": None, "pending": []})
                continue
            row = _open_tab(page, rec, tab, str(tab_ready.get(tab["tab"], "")), min(TAB_TIMEOUT_MS, left))
            out.append({"tab": tab["tab"], **row})
        return {"status": "ok", "landing": next((t["tab"] for t in tabs if t["active"]), None),
                "landing_state": landing["state"], "tabs": out,
                "landing_settle_ms": landing["drawn_ms"], "landing_slowest": landing["slowest"],
                "elapsed_ms": round((time.monotonic() - began) * 1000)}
    except PwError as exc:
        return {"status": "error", "error": str(exc).splitlines()[0][:300], "tabs": []}
    finally:
        page.close()


def throttle_conditions(rtt_ms: float, down_mbps: float, up_mbps: float) -> dict:
    """The CDP `Network.emulateNetworkConditions` parameters of the phone profile."""
    return {"offline": False, "latency": rtt_ms,
            "downloadThroughput": down_mbps * 1_000_000 / 8, "uploadThroughput": up_mbps * 1_000_000 / 8}

