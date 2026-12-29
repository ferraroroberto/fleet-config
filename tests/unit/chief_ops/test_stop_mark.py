"""One session-end per session, and none after a confirmed chief stop (fleet-config#2350).

The hook side runs the real `session_state` hook as a subprocess against a temp
`CLAUDE_HOOKS_STATE_DIR`; the chief side runs the real `chief_ops.py stop` / `inbox` / `ack` with the
launcher stubbed. The launcher's reaper lives in app-launcher, so `reap` is a stand-in that follows
docs/chief-mailbox.md "Session-end and stop marks" and nothing else.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/unit/chief_ops/test_stop_mark.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from unittest import mock

from _suite import REPO, _h, _session_card, check, co  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

# isort: split
from chief import stop_mark  # noqa: E402

sys.path.insert(0, str(REPO / "tests"))
from acceptance.shared import HOOKS, PYTHON, hook_env  # noqa: E402

sys.path.insert(0, str(REPO / "hooks"))
import subprocess  # noqa: E402

import _lib  # noqa: E402
import chief_inbox  # noqa: E402

SID = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
OTHER = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"


@contextlib.contextmanager
def fleet_state():
    """A temp state dir whose registry names both workers, live for this process and its hooks."""
    state = Path(tempfile.mkdtemp(prefix="chief_stop_mark_"))
    (state / "chief-managed.json").write_text(json.dumps(
        {sid: {"repo": "app-a", "number": 1, "dispatched_at": "2026-11-30T10:00:00Z"} for sid in (SID, OTHER)}),
        encoding="utf-8")
    try:
        with mock.patch.dict(os.environ, {"CLAUDE_HOOKS_STATE_DIR": str(state)}):
            yield state / "chief-inbox"
    finally:
        remove_dir(state)


def hook(event: str, sid: str = SID, **payload) -> str:
    """Run the real Claude hook for `sid`; its log output."""
    env = hook_env({"CLAUDE_HOOKS_STATE_DIR": os.environ["CLAUDE_HOOKS_STATE_DIR"],
                    "CLAUDE_SESSIONS_DIR": os.environ["CLAUDE_HOOKS_STATE_DIR"] + "/no-sessions",
                    "APP_LAUNCHER_SESSION_ID": sid, "APP_LAUNCHER_AGENT": "", "PYTHONIOENCODING": "utf-8"})
    body = {"hook_event_name": event, "session_id": "claude-uuid", "cwd": str(REPO), **payload}
    done = subprocess.run([PYTHON, str(HOOKS / "session_state.py")], input=json.dumps(body), env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                          creationflags=_lib.NO_WINDOW)
    check(done.returncode == 0, f"the {event} hook exits 0 (got {done.returncode})")
    return done.stderr


def publish(inbox: Path, kind: str, sid: str = SID, folder: str = "") -> Path:
    event_id = uuid.uuid4().hex
    target = inbox / folder / f"{time.time_ns() // 1_000_000}-{event_id}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"v": 2, "id": event_id, "kind": kind, "launcher_sid": sid,
                                  "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}), encoding="utf-8")
    return target


def reap(inbox: Path, sid: str = SID) -> None:
    """The documented reaper rule: either mark present as a regular file means skip."""
    names = (f".session-end-{sid}.stamp", f".stopped-{sid}.stamp")
    if any((inbox / name).is_file() for name in names):
        return
    publish(inbox, "session-end", sid)
    (inbox / names[0]).write_text("", encoding="utf-8")


def cli(*argv: str, columns=None, post_exc=None, freshness=None) -> "tuple[int, str]":
    def request(_base, path, method="GET", body=None, timeout=10.0):
        if path == "/api/board":
            return {"columns": columns if columns is not None else {}, "live_sessions": {"available": True},
                    **(freshness or {"stale": False, "age_seconds": 0.0})}
        if path.endswith("/stop") and post_exc is not None:
            raise post_exc
        return {}

    with mock.patch.object(co.launcher, "_request", request), contextlib.redirect_stdout(io.StringIO()) as out:
        code = co.main(list(argv))
    return code, out.getvalue()


def pending() -> str:
    return cli("inbox", "--count")[1].strip()


def kinds(inbox: Path, sid: str = SID) -> list:
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(inbox.glob("*.json"))]
    return [row["kind"] for row in rows if row["launcher_sid"] == sid]


# ---- one session-end across hook and reaper ------------------------------------------------

with fleet_state() as inbox:
    hook("SessionEnd")
    reap(inbox)
    check(kinds(inbox) == ["session-end"] and pending() == "PENDING=1",
          f"hook then reaper: one session-end ({kinds(inbox)})")
    ids = [p.stem.split("-", 1)[1] for p in inbox.glob("*.json")]
    code, _ = cli("ack", *ids)
    reap(inbox)
    log = hook("SessionEnd")
    check(code == 0 and kinds(inbox) == [] and pending() == "PENDING=0",
          "after the first was acked, neither the reaper nor the hook publishes another")
    check("already published" in log, f"the hook logs why it skipped ({log!r})")

with fleet_state() as inbox:
    inbox.mkdir(parents=True)
    reap(inbox)
    hook("SessionEnd")
    check(kinds(inbox) == ["session-end"],
          f"a death without a hook publishes one session-end, and a late hook adds none ({kinds(inbox)})")

with fleet_state() as inbox:
    hook("SessionEnd", reason="clear")
    hook("SessionEnd", reason="other")
    check(kinds(inbox) == ["session-end"] * 2,
          f"a /clear is not the session's end: the real end still publishes ({kinds(inbox)})")

# ---- silence after a confirmed stop --------------------------------------------------------

with fleet_state() as inbox:
    code, out = cli("stop", SID)
    check(code == 0 and "STOP_MARK=written swept=0 unread=0" in out, f"stop reports its mark (got {out!r})")
    log = hook("Stop") + hook("SessionEnd")
    reap(inbox)
    check(kinds(inbox) == [] and pending() == "PENDING=0",
          f"a stopped lane's later turn-end and session-end publish nothing ({kinds(inbox)})")
    check("the chief stopped this session" in log, f"the hook logs the skip ({log!r})")
    hook("SessionEnd", sid=OTHER)
    check(kinds(inbox, OTHER) == ["session-end"], "another worker's end still wakes the chief")

# ---- the sweep -----------------------------------------------------------------------------

with fleet_state() as inbox:
    publish(inbox, "turn-end")
    publish(inbox, "session-end")
    kept = [publish(inbox, "needs-input"), publish(inbox, "turn-end", OTHER)]
    claimed = publish(inbox, "turn-end", folder=".claimed")
    junk = inbox / f"1-{'f' * 32}.json"
    junk.write_text("{not json", encoding="utf-8")
    check(pending() == "PENDING=5", f"five unclaimed events before the stop ({pending()})")
    _, out = cli("stop", SID)
    check("swept=2 unread=1" in out and pending() == "PENDING=3", f"the stopped sid's two events go ({out!r}, {pending()})")
    check(all(p.exists() for p in (*kept, claimed, junk)),
          "its needs-input, its claimed event, another worker's event and an unreadable file stay")

# ---- only a confirmed stop marks -----------------------------------------------------------

alive = {"claude_turn": [_session_card(project="app-a", session_id=SID)]}
with fleet_state() as inbox:
    publish(inbox, "turn-end")
    code, out = cli("stop", SID, columns=alive, post_exc=TimeoutError("slow"))
    check(code == 1 and "STILL_LIVE" in out and "STOP_MARK" not in out and kinds(inbox) == ["turn-end"],
          f"STILL_LIVE keeps the events and writes no mark (got {out!r})")
    check(not list(inbox.glob(".stopped-*")), "no stop mark after STILL_LIVE")

with fleet_state() as inbox:
    inbox.parent.joinpath("chief-inbox").write_text("a file, not a directory", encoding="utf-8")
    code, out = cli("stop", SID)
    check(code == 0 and "STOPPED sid=" in out and "STOP_MARK=unknown reason=" in out,
          f"a mark that cannot be written is unknown and does not undo the stop (got {out!r})")

check(stop_mark.apply(Path("unused"), "../x").startswith("STOP_MARK=unknown"),
      "a sid that is not a plain file name is never written")

# ---- unreadable marks publish --------------------------------------------------------------

for name in (f".stopped-{SID}.stamp", f".session-end-{SID}.stamp"):
    with fleet_state() as inbox:
        (inbox / name).mkdir(parents=True)
        log = hook("SessionEnd")
        check(kinds(inbox) == ["session-end"] and "dedupe not established" in log,
              f"{name} unreadable: the event is published and the log says so ({kinds(inbox)}, {log!r})")

with mock.patch.object(Path, "stat", side_effect=PermissionError("denied")):
    check(chief_inbox._marked(Path("x.stamp")) is False, "a mark whose stat is denied suppresses nothing")

# ---- a stop landing while the hook publishes ------------------------------------------------
# The write itself runs the stop, so the mark appears after the hook's first read and the sweep runs
# before the event file exists: only the hook's second read can catch it.

with fleet_state() as inbox:
    real_write = chief_inbox._lib.atomic_write_text

    def write_during_stop(*args, **kwargs):
        line = stop_mark.apply(inbox, SID)
        check("swept=0" in line, f"the racing sweep runs before the file exists ({line})")
        return real_write(*args, **kwargs)

    own_env = {"APP_LAUNCHER_SESSION_ID": SID, "CLAUDE_SESSIONS_DIR": str(inbox / "none")}
    with mock.patch.dict(os.environ, own_env), \
            mock.patch.object(chief_inbox._lib, "atomic_write_text", write_during_stop):
        os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
        result = chief_inbox.record({"hook_event_name": "SessionEnd"}, "SessionEnd")
    check(result is None and pending() == "PENDING=0", f"the hook takes its event back ({result}, {pending()})")

# ---- retirement ----------------------------------------------------------------------------

with fleet_state() as inbox:
    inbox.mkdir(parents=True)
    old, fresh = inbox / ".session-end-old.stamp", inbox / ".stopped-fresh.stamp"
    for path in (old, fresh):
        path.write_text("", encoding="utf-8")
    past = time.time() - stop_mark.STAMP_TTL_SECONDS - 60
    os.utime(old, (past, past))
    cli("stop", SID)
    check(not old.exists() and fresh.exists(), "stop drops marks past the TTL and keeps the rest")

# The two import trees cannot share the names, so a test holds them equal.
check((chief_inbox.STOPPED_STAMP, chief_inbox.SESSION_END_STAMP)
      == (stop_mark.STOPPED_STAMP, stop_mark.SESSION_END_STAMP), "hook and chief spell the marks the same")

_h.report_and_exit("test_stop_mark")
