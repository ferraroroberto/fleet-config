"""/perf-review's tab walk: what each view waits for, scored per tab.

A tab that never settles is `unmeasured` with the path it was waiting on, never a pass or a time, and the walk
sends only GETs: a POST the tab makes (the usage log, above all) is dropped inside the page. The pure rules run
with `playwright.sync_api` stubbed; the walk itself runs once against a fixture page when a fleet `.venv` has
Playwright, else that half is a recorded skip. Invoked by tests/run_acceptance.py.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
PKG = REPO / "skills" / "_lib" / "perf_review"
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
sys.path.insert(0, str(REPO / "tests"))

from throwaway_dir import throwaway_dir  # noqa: E402

os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(throwaway_dir("perf-tabs-state-"))

from acceptance.shared import SKIP_EXIT  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402
from perf_review import report  # noqa: E402

_stubs = {"playwright": types.ModuleType("playwright"), "playwright.sync_api": types.ModuleType("playwright.sync_api")}
_stubs["playwright.sync_api"].Error = Exception
_saved = {k: sys.modules.get(k) for k in _stubs}
sys.modules.update(_stubs)
try:
    from perf_review import tab_walk  # noqa: E402
finally:
    for _k, _v in _saved.items():
        if _v is None:
            sys.modules.pop(_k, None)
        else:
            sys.modules[_k] = _v

_h = CheckHarness()
check = _h.check
budgets = report.load_budgets()


def req(key: str, start: float, end: float | None = 0.0, method: str = "GET", stream: bool = False) -> dict:
    return {"key": key, "path": key, "method": method, "start": start, "end": None if end is None else start + end,
            "failed": False, "stream": stream}


# ---- what a view waits for ----------------------------------------------------
rows = [req("/old", 1.0), req("/data", 10.1), req("/data", 10.2), req("/data", 15.0), req("/feed", 10.1, None, stream=True),
        req("/beacon", 10.3, method="POST")]
mine = tab_walk.waited(rows, 10.0)
check([(r["key"], r["start"]) for r in mine] == [("/data", 10.1), ("/data", 10.2)],
      f"a view waits for the GETs it started: not earlier ones, a later poll, a stream or a POST ({mine})")
check(not tab_walk.quiet([req("/data", 10.0, None)], 10.0, 99.0), "a request still open is never quiet")
check(not tab_walk.quiet([req("/data", 10.0, 0.5)], 10.0, 11.0) and tab_walk.quiet([req("/data", 10.0, 0.5)], 10.0, 11.6),
      "quiet only a full second after the last request ended")


# ---- the verdict, the lines and the issue section -----------------------------
def tab(name: str, state: str = "ok", ms: int | None = 200, **kw) -> dict:
    return {"tab": name, "state": state, "drawn_ms": ms, "slowest": {"path": f"/api/{name}", "ms": ms or 9}, "pending": [], **kw}


walk = {"status": "ok", "first_visit": "warm-server", "landing": "home", "elapsed_ms": 9000,
        "tabs": [tab("fast"), tab("slow", ms=14000), tab("hang", "unsettled", None, pending=["/api/hang"]),
                 tab("bad", "request-failed", 300)]}


def verdict_of(w: dict) -> dict:
    return report.verdict({"index": {}, "endpoints": {}}, {"legs": {}, "tabs": w}, budgets)


v = verdict_of(walk)
got = {c["id"]: (c["status"], c["measured"]) for c in v["checks"] if c["id"].startswith("tab.")}
check(got == {"tab.fast.ready_ms": ("pass", 200), "tab.slow.ready_ms": ("fail", 14000),
              "tab.hang.ready_ms": ("unmeasured", None), "tab.bad.ready_ms": ("unmeasured", None)},
      f"one check per tab: over budget fails, unsettled and failed requests are unmeasured, never passed ({got})")
body = report.merge_body("", v, "20261223T000000Z", "abc1234", "2026-12-23")
check("unsettled (/api/hang)" in body and "First visit after a restart: not measured." in body
      and "| `slow` | 14000 |" in body and "- [ ] Tab slow: drawn (ms): P4" in body,
      f"the issue body names each tab, what it waited on, the untested restart state and a fix pattern")
lines = "\n".join(report.tab_lines(walk))
check("first_visit_after_restart=not_measured" in lines and "unsettled (/api/hang)" in lines, f"measure prints it ({lines})")
after = verdict_of({**walk, "first_visit": "after-restart"})
check(any(c["id"] == "tab.slow.first_visit_ms" for c in after["checks"]),
      "a walk right after a restart has its own check ids, so it never diffs against a warm one")
broken = [c for c in verdict_of({"status": "error", "error": "boom", "tabs": []})["checks"] if c["id"].startswith("tab")]
check([(c["id"], c["status"]) for c in broken] == [("tab.walk", "unmeasured")], "a walk that broke is unmeasured, not absent")
check(not [c for c in verdict_of({"status": "no-nav", "tabs": []})["checks"] if c["id"].startswith("tab")],
      "an app with no nav has no tab check")

# ---- the walk, when a Playwright interpreter exists ---------------------------
PAGE = b"""<!doctype html><html><head><meta name="viewport" content="width=device-width"></head><body>
<nav class="tabs">
<button class="tab" data-tab="home" aria-selected="true">home</button>
<button class="tab" data-tab="slow">slow</button><button class="tab" data-tab="hang">hang</button>
<button class="tab" data-tab="writes">writes</button><button class="tab" data-tab="ready">ready</button></nav>
<div id="out"></div><script>
const act = {
  slow: () => fetch('/api/slow'),
  hang: () => fetch('/api/hang'),
  writes: () => fetch('/api/save', {method: 'POST', body: '1'}),
  ready: () => setTimeout(() => { out.innerHTML = '<p id="late">late</p>'; }, 1500),
};
document.querySelectorAll('.tab').forEach((b) => b.onclick = () => {
  navigator.sendBeacon('/api/usage/events', 'x');
  (act[b.dataset.tab] || (() => {}))();
});
</script></body></html>"""


class Fixture(BaseHTTPRequestHandler):
    methods: list = []

    def log_message(self, *args) -> None:  # keep the gate output clean
        pass

    def do_GET(self) -> None:
        type(self).methods.append("GET")
        if self.path == "/api/slow":
            time.sleep(0.8)
        if self.path == "/api/hang":
            time.sleep(8)
        body = PAGE if self.path == "/" else b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "text/html" if self.path == "/" else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        type(self).methods.append("POST")
        self.send_response(204)
        self.end_headers()


DRIVER = """import json, sys
sys.path.insert(0, sys.argv[1])
import tab_walk
from playwright.sync_api import sync_playwright
tab_walk.TAB_TIMEOUT_MS = 4000
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    ctx = browser.new_context(**pw.devices["Pixel 7"])
    print(json.dumps(tab_walk.walk(ctx, sys.argv[2] + "/", sys.argv[2], tab_walk.throttle_conditions(20, 50, 20),
                                   {"ready": "#late"})))
    browser.close()
"""


def _playwright_python() -> str | None:
    for cand in [os.environ.get("PERF_REVIEW_PLAYWRIGHT", "")] + [str(p) for p in Path("E:/automation").glob("*/.venv/Scripts/python.exe")]:
        if cand and Path(cand).is_file():
            if subprocess.run([cand, "-c", "import playwright"], capture_output=True, creationflags=NO_WINDOW).returncode == 0:
                return cand
    return None


py = _playwright_python()
if py is None:
    _h.skip("tab walk: no fleet .venv with Playwright on this host")
else:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    proc = subprocess.run([py, "-c", DRIVER, str(PKG), f"http://127.0.0.1:{server.server_address[1]}"],
                          capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW)
    server.shutdown()
    doc = json.loads(proc.stdout) if proc.returncode == 0 else {}
    by = {t["tab"]: t for t in doc.get("tabs", [])}
    check(sorted(by) == ["hang", "ready", "slow", "writes"] and doc.get("landing") == "home",
          f"walk: every tab but the landing one ({doc or proc.stderr[-600:]})")
    check(by.get("slow", {}).get("state") == "ok" and by["slow"]["drawn_ms"] >= 800 and by["slow"]["slowest"]["path"] == "/api/slow",
          f"walk: a tab's time covers the request it waited for ({by.get('slow')})")
    check(by.get("hang", {}).get("state") == "unsettled" and by["hang"]["drawn_ms"] is None and by["hang"]["pending"] == ["/api/hang"],
          f"walk: a tab that never settles has no time and names what it waited on ({by.get('hang')})")
    check(by.get("writes", {}).get("state") == "blocked" and by["writes"]["pending"] == ["POST /api/save"],
          f"walk: a tab needing a POST is blocked, not timed ({by.get('writes')})")
    check(by.get("ready", {}).get("state") == "ok" and by["ready"]["drawn_ms"] >= 1500,
          f"walk: a declared tab_ready selector holds the tab until it shows ({by.get('ready')})")
    check("GET" in Fixture.methods and "POST" not in Fixture.methods,
          f"walk: no POST reaches the server, usage beacons included ({set(Fixture.methods)})")

_h.report_and_exit("test_perf_tabs", skip_code=SKIP_EXIT)
