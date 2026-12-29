"""chief_ops dispatch: the per-repo hold that stops two dispatch paths double-starting one repo.

A second dispatch is injected at the exact seam of the race: inside the first one's Board read,
after its occupancy answer and before its start POST. Without the hold both callers read a free repo
and both POST. Single-threaded and ordered by the fake transport, so no timing is involved.

Run: `.venv/Scripts/python.exe tests/unit/chief_ops/test_dispatch_repo_hold.py` from the repo root  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import tempfile
import time
import urllib.error
from pathlib import Path

from _suite import InstantClock as _FakeClock  # noqa: E402
from _suite import _h, _session_card, check, co  # noqa: E402
from chief import repo_hold  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_STATE_DIR = Path(tempfile.mkdtemp(prefix="chief_ops_repo_hold_"))
_HOLDS = _STATE_DIR / repo_hold.HOLD_FILENAME
_REPO = "repo-a"


class _Launcher:
    """A fake launcher: a Board whose listing the test controls, and a start that spawns a lane."""

    def __init__(self, list_on_start: bool = True, start_exc: Exception | None = None) -> None:
        self.cards: list = []
        self.posted: list = []
        self.board_reads = 0
        self.list_on_start = list_on_start
        self.start_exc = start_exc
        self.on_board_read = None  # called once, on the first Board read: the race seam
        self.stale_copy = None  # cards the plain read serves as a 7 s old copy, missing what started since
        self.fresh_stale = False  # the read that asks for a fresh build still misses it
        self.fresh_reads = 0

    def request(self, base_url, path, method="GET", body=None, timeout=10.0):
        if path == "/api/jobs":
            return {"jobs": []}
        if path == co.launcher.FRESH_BOARD_PATH:
            self.fresh_reads += 1
            return {"columns": {"claude_turn": list(self.cards), "your_turn": []},
                    "live_sessions": {"available": True, "error": None},
                    **({"stale": True, "age_seconds": 7.0} if self.fresh_stale else {"stale": False})}
        if path == "/api/board" and self.stale_copy is not None:
            self.board_reads += 1
            return {"columns": {"claude_turn": list(self.stale_copy), "your_turn": []},
                    "stale": True, "age_seconds": 7.0, "live_sessions": {"available": True, "error": None}}
        if path == "/api/board":
            self.board_reads += 1
            payload = {"columns": {"claude_turn": list(self.cards), "your_turn": []},
                       "stale": False, "age_seconds": 0.0,
                       "live_sessions": {"available": True, "error": None}}
            hook, self.on_board_read = self.on_board_read, None
            if hook is not None:
                hook()  # a second caller arrives after this read and before this caller's POST
            return payload
        if path == "/api/board/chief/settings":
            return {"settings": {"worker_cap": 4, "worker_cap_scope": "all"}}
        if path == "/api/board/issues/start":
            self.posted.append(body)
            if self.start_exc is not None:
                raise self.start_exc
            sid = f"spawned-{len(self.posted)}"
            if self.list_on_start:
                self.cards.append(_session_card(project=body["repo"], session_id=sid))
            return {"session": {"session_id": sid}}
        raise AssertionError(f"unexpected path: {path}")


def _args(number: int, repo: str = _REPO) -> argparse.Namespace:
    return argparse.Namespace(
        repo=repo, number=number, mode="start", model=None, effort=None, brief_file=None,
        yolo_confirmed=False, owner_asked=False, allow_during_fleet_job=False,
        base_url=co.DEFAULT_BASE_URL, plan_gate=False,
    )


@contextlib.contextmanager
def _patched(fake: _Launcher, clock: _FakeClock):
    saved = (co.launcher._request, co.launcher.fetch_issue_state, co.chief_managed.mark,
             getattr(co.dispatch, "_wait_clock", None), getattr(co.dispatch, "_wait_sleep", None))
    prior_state = os.environ.get("CLAUDE_HOOKS_STATE_DIR")
    prior_sid = os.environ.pop(co.LAUNCHER_SESSION_ID_ENV_VAR, None)
    os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(_STATE_DIR)
    co.launcher._request = fake.request
    co.launcher.fetch_issue_state = lambda repo, number, owner=None: {"labels": [{"name": "bug"}]}
    co.chief_managed.mark = lambda *a, **k: {}
    co.dispatch._wait_clock, co.dispatch._wait_sleep = clock.monotonic, clock.sleep
    try:
        yield
    finally:
        (co.launcher._request, co.launcher.fetch_issue_state, co.chief_managed.mark,
         co.dispatch._wait_clock, co.dispatch._wait_sleep) = saved
        if prior_state is None:
            os.environ.pop("CLAUDE_HOOKS_STATE_DIR", None)
        else:
            os.environ["CLAUDE_HOOKS_STATE_DIR"] = prior_state
        if prior_sid is not None:
            os.environ[co.LAUNCHER_SESSION_ID_ENV_VAR] = prior_sid


def _dispatch(number: int, repo: str = _REPO):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        rc = co.cmd_dispatch(_args(number, repo))
    return rc, out.getvalue()


def _race(fake: _Launcher, second_repo: str = _REPO):
    """Dispatch #57 with a second dispatch of `second_repo`#58 injected at the race seam."""
    second = {}

    def arrive():
        second["rc"], second["out"] = _dispatch(58, second_repo)

    fake.on_board_read = arrive
    rc, out = _dispatch(57)
    return rc, out, second.get("rc"), second.get("out", "")


def _fresh() -> None:
    _HOLDS.unlink(missing_ok=True)


# ---- AC: two concurrent dispatches for one repo yield one session and one clear skip line ----------
_fresh()
fake, clock = _Launcher(), _FakeClock()
with _patched(fake, clock):
    rc1, out1, rc2, out2 = _race(fake)
check(len(fake.posted) == 1,
      f"race: a second dispatch inside the first one's occupancy-to-spawn window starts no second lane "
      f"(posted {len(fake.posted)})")
check(rc1 == 0 and "DISPATCHED session=spawned-1" in out1, "race: the first caller's lane starts")
check(rc2 == 1 and out2.count("DISPATCH=skipped reason=repo-dispatch-in-flight") == 1
      and "REFUSED=repo busy: another dispatch for repo-a is in flight" in out2,
      "race: the second caller prints one distinct skip line naming the repo")
check(not json.loads(_HOLDS.read_text(encoding="utf-8")) if _HOLDS.exists() else False,
      "race: the first caller drops its hold once the Board lists its lane")

# A different repo in the same window is not held back.
_fresh()
fake = _Launcher()
with _patched(fake, _FakeClock()):
    rc1, _, rc2, out2 = _race(fake, second_repo="repo-b")
check(rc1 == 0 and rc2 == 0 and len(fake.posted) == 2, "race: the hold is per repo; another repo dispatches")

# After the hold is released, the live-lane rail answers: still one lane, refused as occupied.
_fresh()
fake = _Launcher()
with _patched(fake, _FakeClock()):
    _dispatch(57)
    rc, out = _dispatch(58)
check(rc == 1 and len(fake.posted) == 1 and "repo-dispatch-in-flight" not in out,
      "after listing: a later dispatch is refused by occupancy, not by a leftover hold")

# ---- the hold outlives a lane the Board does not list yet -------------------------------------------
_fresh()
fake, clock = _Launcher(list_on_start=False), _FakeClock()
with _patched(fake, clock):
    rc1, out1 = _dispatch(57)
    rc2, out2 = _dispatch(58)
check(rc1 == 0 and "REPO_HOLD=kept" in out1, "unlisted: the first caller says its hold stays")
check(clock.sleeps > 0 and clock.now >= repo_hold.LIST_WAIT_SECONDS,
      "unlisted: the wait for the listing runs on the injected clock, bounded by LIST_WAIT_SECONDS")
check(rc2 == 1 and len(fake.posted) == 1 and "session spawned" in out2,
      "unlisted: a second dispatch is skipped while the first lane is not on the Board yet")

# An expired hold no longer blocks.
rows = json.loads(_HOLDS.read_text(encoding="utf-8")) if _HOLDS.exists() else {}
if _REPO in rows:
    rows[_REPO]["at"] = time.time() - repo_hold.HOLD_SECONDS - 1
    _HOLDS.write_text(json.dumps(rows), encoding="utf-8")
with _patched(fake, _FakeClock()):
    rc, _ = _dispatch(58)
check(_REPO in rows and rc == 0 and len(fake.posted) == 2, "expired: a hold past HOLD_SECONDS frees the repo")

# A lane the chief stopped frees its hold at once.
_fresh()
fake = _Launcher(list_on_start=False)
with _patched(fake, _FakeClock()):
    _dispatch(57)
    inbox = repo_hold.mailbox.chief_inbox_dir()
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / repo_hold.stop_mark.STOPPED_STAMP.format(sid="spawned-1")).write_text("", encoding="utf-8")
    rc, _ = _dispatch(58)
check(rc == 0 and len(fake.posted) == 2, "stopped: a stopped lane's hold no longer blocks")

# ---- an unconfirmed start keeps the hold; a rejected one releases it ---------------------------------
_fresh()
fake = _Launcher(start_exc=urllib.error.URLError(TimeoutError("timed out")))
with _patched(fake, _FakeClock()):
    rc1, out1 = _dispatch(57)
    fake.start_exc = None
    rc2, out2 = _dispatch(58)
check(rc1 == 1 and "DISPATCH=unconfirmed" in out1 and rc2 == 1 and len(fake.posted) == 1
      and "session not confirmed yet" in out2,
      "unconfirmed: a start that may still spawn keeps the repo held; no blind second start")

_fresh()
fake = _Launcher(start_exc=urllib.error.HTTPError("u", 400, "bad", {}, None))
with _patched(fake, _FakeClock()):
    try:
        _dispatch(57)
    except urllib.error.HTTPError:
        pass
    fake.start_exc = None
    rc, _ = _dispatch(58)
check(rc == 0 and len(fake.posted) == 2, "rejected: a 4xx start spawned nothing, so the hold is released")

# A refusal before the POST releases the hold too (the occupied-repo rail here).
_fresh()
fake = _Launcher()
fake.cards.append(_session_card(project=_REPO, session_id="already-there"))
with _patched(fake, _FakeClock()):
    rc1, _ = _dispatch(57)
    fake.cards.clear()
    rc2, _ = _dispatch(58)
check(rc1 == 1 and rc2 == 0 and len(fake.posted) == 1, "refused: a rail refusal leaves no hold behind")

# ---- unknown is never free -------------------------------------------------------------------------
_fresh()
_HOLDS.write_text("{not json", encoding="utf-8")
fake = _Launcher()
with _patched(fake, _FakeClock()):
    rc, out = _dispatch(57)
check(rc == 1 and not fake.posted and "repo dispatch hold not confirmed" in out
      and "repo-dispatch-in-flight" not in out and fake.board_reads == 0,
      "unreadable: a hold file that cannot be read refuses before any Board read, never reads as free")
check(_HOLDS.read_text(encoding="utf-8") == "{not json", "unreadable: the bad hold file is not written over")

_HOLDS.write_text(json.dumps({_REPO: {"ref": "x#1"}}), encoding="utf-8")
fake = _Launcher()
with _patched(fake, _FakeClock()):
    rc, out = _dispatch(57)
check(rc == 1 and not fake.posted and "repo dispatch hold not confirmed" in out and "repo-dispatch-in-flight" not in out,
      "malformed: a hold row with no start time is not confirmed, neither busy nor free")

# ---- a stale Board copy: one fresh re-read, never a second lane (fleet-config#2689) ------------------
# On a slower machine the plain Board read keeps missing its deadline and serves its last good copy, so
# dispatch reads once more asking for a fresh build before the rails decide.
_fresh()
fake = _Launcher()
fake.stale_copy = []
with _patched(fake, _FakeClock()):
    rc, out = _dispatch(57)
check(rc == 0 and len(fake.posted) == 1 and fake.fresh_reads == 1,
      f"stale copy: one fresh read that answers fresh dispatches once (rc={rc}, {len(fake.posted)} starts, "
      f"{fake.fresh_reads} fresh reads)")

# A retry after that start: the stale copy still misses the new lane, the fresh read shows it.
with _patched(fake, _FakeClock()):
    retries = [_dispatch(57) for _ in range(3)]
check(len(fake.posted) == 1 and all(rc == 1 and "REFUSED=repo already has a live session: spawned-1" in out
                                    for rc, out in retries),
      f"stale copy: repeated retries open no second lane for the same row (got {[o for _, o in retries]!r})")

_fresh()
fake = _Launcher()
fake.stale_copy, fake.fresh_stale = [], True
with _patched(fake, _FakeClock()):
    rc, out = _dispatch(57)
check(rc == 1 and not fake.posted and fake.fresh_reads == 1 and "REFUSED=sessions stale: " in out,
      f"stale copy: a fresh read still stale refuses after exactly one extra read (got {out!r})")

_fresh()
fake = _Launcher()
with _patched(fake, _FakeClock()):
    _dispatch(57)
check(fake.fresh_reads == 0, "fresh copy: a first answer marked fresh makes no extra read")

_fresh()
remove_dir(_STATE_DIR)
_h.report_and_exit("test_dispatch_repo_hold")
