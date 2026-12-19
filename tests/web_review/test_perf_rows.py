"""/perf-review's boot-row summary: polls apart from boot traffic, and warm data scored by first data on screen.

`load.summarize_rows` turns a leg's request rows into its boot figures. A periodic poll is steady-state traffic, never
the cost of opening the app (fleet-config#1218). An API read that lands after the declared ready selector showed data
is a background refresh: reported beside the warm data check, never scored by it (fleet-config#2374). `load.py`
imports Playwright at the top, so it is loaded with `playwright.sync_api` stubbed. Invoked by tests/run_acceptance.py.
"""
from __future__ import annotations

import os
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))

from throwaway_dir import throwaway_dir  # noqa: E402

os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(throwaway_dir("perf-rows-state-"))

from check_harness import CheckHarness  # noqa: E402
from perf_review import report  # noqa: E402

_stubs = {"playwright": types.ModuleType("playwright"), "playwright.sync_api": types.ModuleType("playwright.sync_api")}
_stubs["playwright.sync_api"].Error = Exception
_stubs["playwright.sync_api"].sync_playwright = None
_saved = {k: sys.modules.get(k) for k in _stubs}
sys.modules.update(_stubs)
try:
    from perf_review import load as load_mod  # noqa: E402
finally:
    for _k, _v in _saved.items():
        if _v is None:
            sys.modules.pop(_k, None)
        else:
            sys.modules[_k] = _v

_h = CheckHarness()
check = _h.check
budgets = report.load_budgets()
probe = {"index": {}, "endpoints": {}}
leg = lambda **kw: {"status": "ok", "ready_ms": 500, "data_ms": 900, "bytes": 50 * 1024, **kw}  # noqa: E731

def row(path: str, start: float, nbytes: int, method: str = "GET", cached: bool = False) -> dict:
    return {"path": path, "method": method, "start": start, "end": start + 0.05, "bytes": nbytes, "cached": cached}


boot_rows = [row("/", 0.0, 4000), row("/static/app.js", 0.1, 60000), row("/api/status", 0.3, 2000),
             row("/api/status", 5.3, 2000), row("/api/status", 10.3, 2000)]
boot = load_mod.summarize_rows(boot_rows, 8000)
check(boot["requests"] == 3 and boot["poll_requests"] == 2 and boot["poll_bytes"] == 4000,
      f"one boot request and two later polls of a path: requests=1 for it, poll_requests=2, poll_bytes=4000 ({boot})")
check(boot["bytes"] == 66000 and boot["api_bytes"] == 2000 and boot["asset_bytes"] == 64000,
      "the polls' bytes are in poll_bytes, not in bytes, api_bytes or asset_bytes")
check(sum(r["path"] == "/api/status" for r in boot["top_responses"]) == 1,
      "top_responses lists the boot response of a polled path once, never its polls")
burst = load_mod.summarize_rows([row("/api/units", 0.2, 900), row("/api/units", 0.8, 900), row("/api/units", 1.7, 900)], 8000)
check(burst["requests"] == 3 and burst["poll_requests"] == 0,
      f"requests to one path each inside the 1.0 s gap of the last are all boot traffic ({burst})")
mixed = load_mod.summarize_rows([row("/api/a", 0.0, 100), row("/api/b", 0.2, 100), row("/api/a", 2.0, 100)], 8000)
check(mixed["requests"] == 2 and mixed["poll_requests"] == 1, "the gap is per path: another path's request in between resets nothing")
nonapi = load_mod.summarize_rows([row("/static/x.js", 0.0, 10), row("/static/x.js", 9.0, 10)], 8000)
check(nonapi["requests"] == 2 and nonapi["poll_requests"] == 0, "a repeat request to a non-/api/ path is never a poll")
post = load_mod.summarize_rows([row("/api/save", 0.0, 10, "POST"), row("/api/save", 9.0, 10, "POST")], 8000)
check(post["requests"] == 2 and post["poll_requests"] == 0 and post["non_get"] == ["POST /api/save"] * 2,
      "a POST is never a poll, and non-GET requests are still reported")
cached_poll = load_mod.summarize_rows([row("/api/status", 0.0, 10), row("/api/status", 5.0, 10, cached=True)], 8000)
check(cached_poll["requests"] == 1 and cached_poll["from_cache"] == 0 and cached_poll["poll_requests"] == 1
      and cached_poll["poll_bytes"] == 0, "a poll served from cache is a poll: out of requests and from_cache, no bytes")
late = load_mod.summarize_rows([row("/api/status", 0.0, 10), row("/api/status", 9.0, 10)], 8000)
check(late["data_ms"] == 50, "boot data landing reads the first completion of the path, never a later poll")
check(load_mod.summarize_rows([], 8000)["requests"] == 0, "an empty leg summarises to zero requests")

# ---- warm data is scored by first data on screen, not a background refresh (fleet-config#2374) ----
# An app that paints its saved data and then refreshes (playbook P6) was scored by the refresh landing inside the
# 8 s boot window, so an app had to delay its refresh past the window to pass.
for refresh_at in (1.0, 4.0, 7.5):
    painted = load_mod.summarize_rows([row("/", 0.0, 4000), row("/static/app.js", 0.1, 9000),
                                       row("/api/items", refresh_at, 2000)], 8000, ready_ms=300)
    check(painted["data_ms"] == 300 and painted["background_reads"] == ["/api/items"]
          and painted["background_ms"] == round((refresh_at + 0.05) * 1000),
          f"saved data painted at 300 ms scores 300 ms; the refresh at {refresh_at} s is a background read ({painted})")
fetch_first = [row("/", 0.0, 4000), row("/api/status", 0.3, 2000), row("/api/units", 0.5, 2000)]
for ready in (None, 900):
    plain = load_mod.summarize_rows(fetch_first, 8000, ready_ms=ready)
    check(plain["data_ms"] == 550 and plain["background_reads"] == [] and plain["background_ms"] is None,
          f"a page whose reads all land before ready (ready_ms={ready}) scores its last boot read, as before ({plain})")
mixed_paint = load_mod.summarize_rows(fetch_first + [row("/api/feed", 3.0, 500)], 8000, ready_ms=900)
check(mixed_paint["data_ms"] == 550 and mixed_paint["background_reads"] == ["/api/feed"],
      f"reads that landed by ready put data on screen; the later one is background ({mixed_paint})")
check(load_mod.selector_ready({"ready_ms": 300, "ready_by": "selector"}) == 300
      and load_mod.selector_ready({"ready_ms": 300, "ready_by": "fcp"}) is None
      and load_mod.selector_ready({"ready_ms": None, "ready_by": "selector-not-visible"}) is None,
      "only a visible declared selector gives a data-on-screen moment; FCP or a selector never shown leaves every read counted")
bg_warm = leg(cache="trusted", data_ms=300, background_reads=["/api/items"], background_ms=4050)
bv = {c["id"]: c for c in report.verdict(probe, {"legs": {"android_cold": leg(), "android_warm": bg_warm}}, budgets)["checks"]}
check(bv["warm.data_ms"]["status"] == "pass" and bv["warm.data_ms"]["background"] == {"reads": ["/api/items"], "latest_ms": 4050},
      "the warm data check passes on data on screen and carries the background reads beside it")
check("landed after it (`/api/items`, last at 4050 ms)" in report.render_body(
          report.verdict(probe, {"legs": {"android_cold": leg(), "android_warm": bg_warm}}, budgets), "r", "b"),
      "the report body names the background reads")
check("background" not in {c["id"]: c for c in report.verdict(probe, {"legs": {"android_cold": leg(), "android_warm": leg(cache="trusted")}}, budgets)["checks"]}["warm.data_ms"],
      "a warm leg with no background reads carries no background note")

_h.report_and_exit("test_perf_rows")
