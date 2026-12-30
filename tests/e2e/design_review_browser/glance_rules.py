"""Browser leg, part: LAYOUT-10, a glance card that grows as its late reads land."""
import functools as _gl_functools
import http.server as _gl_http
import json
import threading as _gl_threading
import time as _gl_time
import urllib.parse as _gl_parse

import walk
from _suite import REPO, STATE, _walk_failure, _walk_run, check, interp, scaffold
from design_review import evaluate as ev
from design_review_support import FIX, rubric
from design_review_support import L10_MISSING as _L10_MISSING
from design_review_support import specs as _specs
from loopback import QuietStaticHandler

# LAYOUT-10: a glance card that grows as its late reads land (#1354). Served over loopback: `/late?ms=N` answers after N ms
# (capped at 120 s, past every bound the walk has), so the page's reads are real requests the walk's idle wait can see.


class _LateReads(QuietStaticHandler):
    def do_GET(self):  # noqa: N802 -- http.server's name
        url = _gl_parse.urlparse(self.path)
        if url.path != "/late":
            return super().do_GET()
        _gl_time.sleep(min(int((_gl_parse.parse_qs(url.query).get("ms") or ["0"])[0]), 120000) / 1000)
        try:
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:  # the walk closed the page mid-read (the hang case)
            pass

_gl_srv = _gl_http.ThreadingHTTPServer(("127.0.0.1", 0), _gl_functools.partial(_LateReads, directory=str(FIX)))
_gl_threading.Thread(target=_gl_srv.serve_forever, daemon=True).start()

def _walk_glance(case: str, device: str = "desktop") -> dict:
    out_dir = STATE / f"fixture-glance-{case}-{device}"
    t0 = _gl_time.time()
    proc = _walk_run(
        [str(interp), str(REPO / "skills" / "_lib" / "design_review" / "walk.py"),
         "--url", f"http://127.0.0.1:{_gl_srv.server_address[1]}/glance_shift.html?case={case}",
         "--out", str(out_dir), "--devices", device, "--scaffold", str(scaffold), "--params", str(STATE / "steps-params.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    if proc.returncode != 0:
        return {"error": proc.stderr[-300:]}
    tabs = [s for s in json.loads((out_dir / "screens.json").read_text(encoding="utf-8")) if s.get("kind") == "tab"]
    return {"tabs": tabs, "seconds": round(_gl_time.time() - t0, 1)}

def _l10_on(walked: dict) -> dict:
    return next((r for r in ev.evaluate({"screens": walked["tabs"], "wide_views": []}, rubric, _specs("compliant"))["rules"]
                 if r["id"] == "LAYOUT-10"), _L10_MISSING)

gl = {case: _walk_glance(case) for case in ("fail", "pass", "shrink", "animate", "cols", "last", "none", "hang")}
gl["fail-iphone"] = _walk_glance("fail", "iphone")
_gl_srv.shutdown()
_gl_bad = {case: (w["error"] if "error" in w else _walk_failure((w["tabs"] or [None])[0]) if len(w["tabs"]) != 4
                  else next((f for f in map(_walk_failure, w["tabs"]) if f), None))
           for case, w in gl.items()}
_gl_bad = {case: why for case, why in _gl_bad.items() if why}
check(not _gl_bad, f"glance_shift.html: every case walks both tabs in light and dark with metrics -- {_gl_bad}")
if not _gl_bad:
    _gl = lambda case: {s["id"]: s["metrics"].get("glance") or {} for s in gl[case]["tabs"]}
    _gl_grew = lambda case: {sid: g.get("grew_px") for sid, g in _gl(case).items()}
    _gl_fail = _gl("fail")
    check(all(g.get("state") == "measured" and g.get("below") is True and g.get("grew_px", 0) >= 132 for g in _gl_fail.values())
          and _l10_on(gl["fail"])["status"] == "fail" and len(_l10_on(gl["fail"])["measured"]) == 4,
          f"LAYOUT-10: three rows appended after the read fail on both tabs, light and dark -- {_gl_grew('fail')}")
    _gl_today = _gl_fail.get("desktop-light-today") or {}
    check(_gl_today.get("first_px", 999) < 100 and _gl_today.get("change_count", 0) >= 1
          and all(c.get("ms", 0) >= 4500 for c in _gl_today.get("changes") or [{}]),
          f"LAYOUT-10: Today's 5 s read lands after the walk's fixed settle; only the idle wait sees the card grow at ~5 s -- {_gl_today}")
    check(all(g.get("grew_px", 0) >= 132 for g in _gl("fail-iphone").values()) and _l10_on(gl["fail-iphone"])["status"] == "fail",
          f"LAYOUT-10: the same growth is read in WebKit at the phone width -- {_gl_grew('fail-iphone')}")
    check(all(g.get("state") == "measured" and g.get("grew_px") == 0 for g in _gl("pass").values()) and _l10_on(gl["pass"])["status"] == "pass",
          f"LAYOUT-10: every row drawn at first paint with a dash and a spinning glyph, filled in place, passes -- {_gl_grew('pass')}")
    check(all(g.get("grew_px", 0) < 0 for g in _gl("shrink").values()) and _l10_on(gl["shrink"])["status"] == "pass",
          f"LAYOUT-10: a 'Reading...' block replaced by one shorter row only gets shorter and passes -- {_gl_grew('shrink')}")
    check(all(g.get("state") == "measured" and g.get("grew_px") == 0 and g.get("first_px", 0) > 100 for g in _gl("animate").values())
          and _l10_on(gl["animate"])["status"] == "pass",
          f"LAYOUT-10: a max-height entrance and a scale-in entrance are not growth: the baseline waits for them -- {_gl('animate')}")
    check(all(g.get("state") == "measured" and g.get("grew_px", 0) >= 132 for g in _gl("cols").values()) and _l10_on(gl["cols"])["status"] == "fail",
          f"LAYOUT-10: a card in the left column of a two-column pane is still the first card, and its growth fails -- {_gl('cols')}")
    _gl_last = _l10_on(gl["last"])
    check(all(g.get("below") is False and g.get("grew_px", 0) >= 132 for g in _gl("last").values())
          and _gl_last["status"] == "pass" and "nothing under the card" in _gl_last["reason"],
          f"LAYOUT-10: the same growth with nothing under the card moves nothing: n/a -- {_gl_last['reason']}")
    _gl_none = _l10_on(gl["none"])
    check(all(g.get("state") == "no_card" for g in _gl("none").values()) and _gl_none["status"] == "pass"
          and "no card under the page header" in _gl_none["reason"],
          f"LAYOUT-10: a tab with only a paragraph under its header is n/a -- {_gl_none['reason']}")
    _gl_hang = _l10_on(gl["hang"])
    check(all(g.get("state") == "not_idle" and g.get("idle") is False and g.get("pending") == ["/late"] for g in _gl("hang").values())
          and _gl_hang["status"] == "unmeasured" and "never went quiet" in _gl_hang["reason"],
          f"LAYOUT-10: a read that never lands is unmeasured, naming the request, never a pass -- {_gl_hang['reason']}")
    check(gl["hang"]["seconds"] < gl["pass"]["seconds"] + 4 * getattr(walk, "IDLE_WAIT_MS", 10000) / 1000 + 30,
          f"LAYOUT-10: the idle wait is bounded, so a page that never goes quiet does not hang the walk -- "
          f"{gl['hang']['seconds']}s against {gl['pass']['seconds']}s")
