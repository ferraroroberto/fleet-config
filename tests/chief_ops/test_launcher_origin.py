"""Every launcher call from fleet-config says who is calling, in `X-Launcher-Origin`.

app-launcher counts a caller with no browser and no header as `unknown`; this is what keeps the
chief's, a lane's and a Job's use out of that bucket. A local fake server on loopback records the
header of each request it actually receives; nothing here touches the live launcher.

Run it with the fleet-config venv's Python (also invoked by tests/run_acceptance.py).
"""
from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from unittest import mock

from _suite import _h, check, co, notify_on_idle  # noqa: E402
from chief import launcher_scheme  # noqa: E402
from dead_code import entry_inventory  # noqa: E402

# isort: split
import send_file  # noqa: E402
import stall_probe  # noqa: E402

# A suite started from a Job or a declared-origin shell must not skew what is asserted.
for _var in (launcher_scheme.ORIGIN_ENV_VAR, "APP_LAUNCHER_JOB_ID", "APP_LAUNCHER_JOB_RUN_ID"):
    os.environ.pop(_var, None)

_BOARD = {"columns": {"claude_turn": [], "your_turn": [], "other": []}, "running_jobs": []}


class _Handler(http.server.BaseHTTPRequestHandler):
    """Answers every route and records the origin header it was sent (None when absent)."""

    seen: list = []

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _handle(self) -> None:
        type(self).seen.append(self.headers.get(launcher_scheme.ORIGIN_HEADER))
        if self.command == "POST":
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.dumps({"/api/board": _BOARD, "/api/jobs": {"jobs": []}}.get(
            self.path, {"ok": True, "entry": {"id": "e1"}})).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _handle  # noqa: N815 -- http.server dispatches on these names


def _origins(call) -> list:
    """The origin header of every request `call(base_url)` made to a fresh fake launcher."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    launcher_scheme._schemes.clear()
    _Handler.seen.clear()
    try:
        call(f"http://127.0.0.1:{server.server_address[1]}")
        return list(_Handler.seen)
    finally:
        server.shutdown()
        server.server_close()
        launcher_scheme._schemes.clear()


# ---- the accepted values are exactly app-launcher's four script origins ----
check(launcher_scheme.ORIGINS == ("chief", "lane", "job", "test"),
      f"the scripted origins are app-launcher's chief, lane, job and test ({launcher_scheme.ORIGINS})")

# ---- each caller sends its own origin on the wire ----
check(_origins(lambda base: co.launcher._request(base, "/api/board")) == ["chief"],
      "the chief's launcher read sends chief")
check(_origins(lambda base: co.launcher.post_session_input(base, "abc", "hello")) == ["chief"],
      "the chief's session-input write sends chief")
with contextlib.redirect_stdout(io.StringIO()):
    _verb_origins = _origins(lambda base: co.main(["board", "--base-url", base]))
check(_verb_origins and set(_verb_origins) == {"chief"},
      f"a chief_ops verb sends chief on every call it makes ({_verb_origins})")
check(_origins(lambda base: send_file.send(__file__, env={"APP_LAUNCHER_SESSION_ID": "s1"}, base_url=base)) == ["lane"],
      "send_file from a session sends lane")
check(_origins(lambda base: stall_probe.running_jobs(base)) == ["job"], "the stall probe's Jobs read sends job")
check(_origins(lambda base: entry_inventory.collect_jobs(Path("repo"), base)) == ["lane"],
      "the dead-code inventory's Jobs read sends lane")

# ---- the environment outranks a helper's default ----
os.environ[launcher_scheme.ORIGIN_ENV_VAR] = "test"
try:
    check(_origins(lambda base: co.launcher._request(base, "/api/board")) == ["test"],
          "a declared FLEET_LAUNCHER_ORIGIN reaches the wire")
    os.environ[launcher_scheme.ORIGIN_ENV_VAR] = "owner"
    check(_origins(lambda base: co.launcher._request(base, "/api/board")) == ["chief"],
          "owner cannot be declared: an unaccepted override is ignored, the helper's default stands")
finally:
    os.environ.pop(launcher_scheme.ORIGIN_ENV_VAR, None)

_resolve = launcher_scheme.resolve_origin
check(_resolve("chief", {"APP_LAUNCHER_JOB_ID": "nightly"}) == "job", "a Job's child is job, whatever helper it ran")
check(_resolve("chief", {"APP_LAUNCHER_JOB_ID": "nightly", "APP_LAUNCHER_SESSION_ID": "s1"}) == "chief",
      "a session id wins over a Job id, as it does in send_file")
check(_resolve("lane", {}) == "lane", "no marker keeps the helper's default")
check(_resolve("chief", {"FLEET_LAUNCHER_ORIGIN": " Lane "}) == "lane", "an override is trimmed and case-folded")
check(_resolve("chief", {"FLEET_LAUNCHER_ORIGIN": "lane", "APP_LAUNCHER_JOB_ID": "j"}) == "lane",
      "a declared override outranks the Job marker")

# ---- a hook's chief_ops subprocess runs as the lane it is in ----
_captured: dict = {}


def _fake_run(argv, **kwargs):
    _captured.update(kwargs)
    return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")


# `chief_live` returns before spawning when the venv python is absent (a fresh clone has none), so the
# paths it checks are pinned to files that exist wherever the suite runs.
with (mock.patch.object(notify_on_idle.subprocess, "run", _fake_run),
      mock.patch.object(notify_on_idle, "CHIEF_OPS_PYTHON", Path(sys.executable)),
      mock.patch.object(notify_on_idle, "CHIEF_OPS", Path(__file__)),
      contextlib.redirect_stderr(io.StringIO())):
    notify_on_idle.chief_live()
check((_captured.get("env") or {}).get("FLEET_LAUNCHER_ORIGIN") == "lane",
      f"notify_on_idle's chief-sid lookup runs as a lane ({sorted(_captured)})")

_h.report_and_exit("test_launcher_origin")
