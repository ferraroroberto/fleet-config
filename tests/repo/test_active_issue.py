"""Unit tests for the active-issue marker helper and workflow wiring."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "skills" / "_lib"))
import active_issue as ai  # noqa: E402
from fleet_core import state_rows  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_lib"))
from check_harness import CheckHarness  # noqa: E402

_h = CheckHarness()
check = _h.check
NOW = datetime(2026, 7, 17, 12, 0, 0, tzinfo=timezone.utc)


def _row(repo: str, number: int, age_hours: int = 0) -> dict:
    stamp = NOW - timedelta(hours=age_hours)
    return {
        "repo": repo,
        "number": number,
        "branch": f"feat/{number}-x",
        "started_at": state_rows.iso_z(stamp),
    }


tmp = Path(tempfile.mkdtemp(prefix="active_issue_"))
try:
    target = tmp / ai.STATE_FILENAME

    check(state_rows.read_rows(target) == {}, "missing state file -> empty mapping")
    target.write_text("{not json", encoding="utf-8")
    check(state_rows.read_rows(target) == {}, "corrupt state file -> empty mapping")

    original_resolver = ai.resolve_repo_name
    ai.resolve_repo_name = lambda repo: Path(repo).name.replace("-wt-7", "")
    try:
        first = ai.add_marker(tmp / "app-launcher", 528, "feat/528-active", now=NOW, path=target)
        check(first["repo"] == "app-launcher", "add: canonical repo recorded")
        check(set(state_rows.read_rows(target)) == {"app-launcher#528"}, "add: keyed by repo#number")

        ai.add_marker(tmp / "photo-ocr-wt-7", 73, "fix/73-x", now=NOW, path=target)
        check(set(state_rows.read_rows(target)) == {"app-launcher#528", "photo-ocr#73"},
              "add: unrelated rows preserved")

        removed = ai.remove_marker(tmp / "app-launcher", 528, now=NOW, path=target)
        check(removed is not None and set(state_rows.read_rows(target)) == {"photo-ocr#73"},
              "remove: target cleared, unrelated row preserved")
        check(ai.remove_marker(tmp / "app-launcher", 999, now=NOW, path=target) is None,
              "remove: absent marker is idempotent")

        target.write_text(json.dumps({
            "old#1": _row("old", 1, age_hours=25),
            "fresh#2": _row("fresh", 2, age_hours=23),
            "bad#3": {"repo": "bad", "number": 3, "started_at": "garbage"},
        }), encoding="utf-8")
        ai.add_marker(tmp / "new", 4, "feat/4-new", now=NOW, path=target)
        check(set(state_rows.read_rows(target)) == {"fresh#2", "new#4"},
              "mutation prunes stale and malformed rows")

        # Force many overlapping read-modify-write transactions. The state
        # lock must preserve every independently-added marker.
        target.unlink()
        threads = [
            threading.Thread(
                target=ai.add_marker,
                args=(tmp / f"repo-{number}", number, f"feat/{number}"),
                kwargs={"now": NOW, "path": target},
            )
            for number in range(1, 13)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        check(all(not thread.is_alive() for thread in threads),
              "concurrent writers finish without deadlock")
        check(len(state_rows.read_rows(target)) == 12,
              "concurrent writers preserve all unrelated markers")
    finally:
        ai.resolve_repo_name = original_resolver

    # state_lock() stale-reclaim correctness (#469): age alone must never
    # displace a still-live holder, a genuinely abandoned lock must still be
    # reclaimable, and release must never delete a lock some other reclaimer
    # is now holding.
    slow_target = tmp / "slow-lock.json"
    order = []

    def _slow_holder() -> None:
        with state_rows.state_lock(slow_target, stale_after_seconds=0.05, timeout_seconds=5.0):
            order.append("A-enter")
            time.sleep(0.3)
            order.append("A-exit")

    def _contender() -> None:
        time.sleep(0.1)  # let A hold well past stale_after_seconds first
        with state_rows.state_lock(slow_target, stale_after_seconds=0.05, timeout_seconds=5.0):
            order.append("B-enter")

    t_a = threading.Thread(target=_slow_holder)
    t_b = threading.Thread(target=_contender)
    t_a.start()
    t_b.start()
    t_a.join(timeout=10)
    t_b.join(timeout=10)
    check(not t_a.is_alive() and not t_b.is_alive(), "slow-holder test threads finish")
    check(order == ["A-enter", "A-exit", "B-enter"],
          "slow-but-alive holder is never displaced by stale-reclaim")

    dead_target = tmp / "dead-lock.json"
    dead_lock_dir = dead_target.with_name(dead_target.name + ".lock")
    dead_proc = subprocess.Popen(
        [sys.executable, "-c", "pass"], creationflags=NO_WINDOW
    )
    dead_proc.wait(timeout=10)
    dead_lock_dir.mkdir(parents=True)
    (dead_lock_dir / f"owner.{dead_proc.pid}.abandoned").touch()
    old_stamp = time.time() - 60
    os.utime(dead_lock_dir, (old_stamp, old_stamp))
    entered = False
    with state_rows.state_lock(dead_target, stale_after_seconds=0.05, timeout_seconds=5.0):
        entered = True
    check(entered, "a genuinely abandoned lock (dead pid) is still reclaimed")

    tamper_target = tmp / "tamper-lock.json"
    tamper_lock_dir = tamper_target.with_name(tamper_target.name + ".lock")
    cm = state_rows.state_lock(tamper_target, stale_after_seconds=30.0, timeout_seconds=5.0)
    cm.__enter__()
    # Simulate a reclaimer that decided we were dead: it wipes our marker and
    # writes its own, exactly as the stale-reclaim path does.
    for entry in tamper_lock_dir.iterdir():
        entry.unlink()
    reclaimer_owner = {"pid": os.getpid(), "token": "reclaimers-token"}
    (tamper_lock_dir / f"owner.{reclaimer_owner['pid']}.{reclaimer_owner['token']}").touch()
    cm.__exit__(None, None, None)
    check(tamper_lock_dir.exists(),
          "release never deletes a lock a reclaimer took over while held")
    check(state_rows.read_lock_owner(tamper_lock_dir) == reclaimer_owner,
          "the reclaimer's own owner record survives our release")
    shutil.rmtree(tamper_lock_dir, ignore_errors=True)

    # A stale lock, by what the pid probe says of its holder: probe and clock
    # are faked, so no real pid and no real wait.
    def _contend(name: str, alive, pid=4242):
        """Take a 120 s old lock; return (taken, warnings logged, lock dir)."""
        probe_target = tmp / f"{name}.json"
        lock_dir = probe_target.with_name(probe_target.name + ".lock")
        lock_dir.mkdir()
        if pid is not None:
            (lock_dir / f"owner.{pid}.abandoned").touch()
        os.utime(lock_dir, (1_000_000, 1_000_000))
        ticks = [0.0]
        clock = SimpleNamespace(
            time=lambda: 1_000_120.0,
            monotonic=lambda: ticks[0],
            sleep=lambda seconds: ticks.__setitem__(0, ticks[0] + seconds),
        )
        records = []
        handler = logging.Handler(level=logging.WARNING)
        handler.emit = records.append
        logger = logging.getLogger(state_rows.__name__)
        logger.addHandler(handler)
        taken = False
        try:
            with mock.patch.object(state_rows, "time", clock), \
                    mock.patch.object(state_rows, "pid_state", lambda _pid: alive):
                with state_rows.state_lock(probe_target):
                    taken = True
        except TimeoutError:
            pass
        finally:
            logger.removeHandler(handler)
        return taken, [record.getMessage() for record in records], lock_dir

    taken, warnings, lock_dir = _contend("unknown-holder", None)
    check(taken, "a stale lock with an unknown holder is reclaimed")
    check(len(warnings) == 1 and str(lock_dir) in warnings[0]
          and "age=120s" in warnings[0] and "pid=4242" in warnings[0],
          "reclaiming an unknown holder logs one warning with path, age and pid")

    taken, warnings, _ = _contend("ownerless", None, pid=None)
    check(taken and len(warnings) == 1 and "pid=none" in warnings[0],
          "reclaiming a lock with no recorded holder logs that its liveness is unknown")

    taken, warnings, _ = _contend("dead-holder", False)
    check(taken and warnings == [], "a confirmed-dead holder is reclaimed without a warning")

    taken, warnings, lock_dir = _contend("live-holder", True)
    check(not taken and warnings == [] and lock_dir.exists(),
          "a live holder is never reclaimed, however old its lock")

    # An OS error on the stale-lock path still backs off and times out. The
    # clock is fake, and its time() calls are capped so a loop that never
    # sleeps fails here instead of spinning.
    class _Spinning(Exception):
        pass

    def _contend_erroring(name: str, broken: str, failures=None):
        """Contend for a stale dead-holder lock while `broken` raises
        PermissionError (`failures` times, else always); return
        (outcome, sleeps, seconds waited, error text)."""
        probe_target = tmp / f"{name}.json"
        lock_dir = probe_target.with_name(probe_target.name + ".lock")
        if broken != "mkdir":  # a refused mkdir leaves no directory to stat
            lock_dir.mkdir()
            (lock_dir / "owner.4242.abandoned").touch()
            os.utime(lock_dir, (1_000_000, 1_000_000))
        ticks, sleeps, passes, raised = [0.0], [], [], []

        def _time() -> float:
            passes.append(1)
            if len(passes) > 500:
                raise _Spinning()
            return 1_000_120.0

        def _sleep(seconds: float) -> None:
            sleeps.append(seconds)
            ticks[0] += seconds

        def _failing(operation: str, real):
            def _call(target, *args, **kwargs):
                if (operation == broken and str(target).endswith(".lock")
                        and (failures is None or len(raised) < failures)):
                    raised.append(1)
                    raise PermissionError(f"{operation} denied")
                return real(target, *args, **kwargs)
            return _call

        files = SimpleNamespace(
            make_dirs=_failing("mkdir", state_rows.runtime_files.make_dirs),
            touch_file=state_rows.runtime_files.touch_file,
        )
        outcome, message = "acquired", ""
        with mock.patch.object(state_rows, "time", SimpleNamespace(
                    time=_time, monotonic=lambda: ticks[0], sleep=_sleep)), \
                mock.patch.object(state_rows, "pid_state", lambda _pid: False), \
                mock.patch.object(state_rows, "runtime_files", files), \
                mock.patch.object(state_rows, "shutil", SimpleNamespace(
                    rmtree=_failing("rmtree", shutil.rmtree))), \
                mock.patch.object(Path, "stat", _failing("stat", Path.stat)):
            try:
                with state_rows.state_lock(probe_target, timeout_seconds=1.0):
                    pass
            except TimeoutError as exc:
                outcome, message = "timeout", str(exc)
            except _Spinning:
                outcome = "spinning"
        shutil.rmtree(lock_dir, ignore_errors=True)
        return outcome, sleeps, ticks[0], message

    for broken in ("stat", "rmtree", "mkdir"):
        outcome, sleeps, waited, message = _contend_erroring(f"always-{broken}", broken)
        check(outcome == "timeout" and 1.0 <= waited < 1.05,
              f"a {broken} that always fails ends in TimeoutError ({outcome}, {waited:.3f}s)")
        check(len(sleeps) >= 39 and set(sleeps) == {0.025},
              f"a {broken} that always fails sleeps between tries ({len(sleeps)} sleeps)")
        check("PermissionError" in message,
              f"the timeout names the repeating {broken} error ({message})")

    outcome, sleeps, _, _ = _contend_erroring("once-rmtree", "rmtree", failures=1)
    check(outcome == "acquired" and sleeps == [0.025],
          f"one transient PermissionError retries after a sleep and acquires ({outcome}, {sleeps})")

    # Claim owner fields + live/dead/unknown classifier (fleet-config#852).
    host = ai.current_host()
    check(isinstance(host, str) and bool(host), "current_host resolves on this machine")
    check(ai.owner_fields({}) == {}, "owner: no launcher session and no agent pid -> no fields")
    check(ai.owner_fields({"CLAUDE_PID": "abc"}) == {}
          and ai.owner_fields({"CLAUDE_PID": "0"}) == {}
          and ai.owner_fields({"APP_LAUNCHER_SESSION_ID": "  "}) == {},
          "owner: malformed pid / blank session id are omitted, never guessed")
    check(ai.owner_fields({"APP_LAUNCHER_SESSION_ID": "sid-1", "CLAUDE_PID": "4321"}) == {
        "owner_session_id": "sid-1", "owner_pid": 4321, "owner_host": host,
    }, "owner: session id, agent pid and host recorded")
    check(ai.owner_fields({"CLAUDE_PID": "4321"}) == {"owner_pid": 4321, "owner_host": host},
          "owner: a non-launcher agent session records pid + host only")

    owner_target = tmp / "owner-active-issues.json"
    ai.resolve_repo_name = lambda repo: Path(repo).name
    try:
        legacy = ai.add_marker(tmp / "legacy", 1, "feat/1-x", now=NOW, path=owner_target,
                               environ={})
        check(set(legacy) == {"repo", "number", "branch", "started_at", "checkout_key"},
              "add without an owner writes no owner field")
        owned = ai.add_marker(tmp / "owned", 2, "feat/2-x", now=NOW, path=owner_target,
                              environ={"APP_LAUNCHER_SESSION_ID": "sid-2", "CLAUDE_PID": "99"})
        stored = state_rows.read_rows(owner_target)
        check(stored.get("owned#2") == owned and owned.get("owner_session_id") == "sid-2"
              and owned.get("owner_pid") == 99 and owned.get("owner_host") == host,
              "add persists the owner fields on the new row")
        check(set(state_rows.prune_rows(stored, stamp_field=ai.STAMP_FIELD, now=NOW)) == {"legacy#1", "owned#2"},
              "old owner-less rows still parse and survive prune beside new rows")
        check(ai.remove_marker(tmp / "owned", 2, now=NOW, path=owner_target) is not None
              and set(state_rows.read_rows(owner_target)) == {"legacy#1"},
              "remove clears an owner-carrying row exactly as before")
    finally:
        ai.resolve_repo_name = original_resolver

    def _classify(row, sessions=frozenset(), probe=lambda pid: None, at_host="HOST-A"):
        return ai.classify_owner(row, live_session_ids=sessions, pid_probe=probe, host=at_host)

    base = _row("r", 1)
    s_row = {**base, "owner_session_id": "sid", "owner_host": "HOST-A"}
    p_row = {**base, "owner_pid": 42, "owner_host": "HOST-A"}
    sp_row = {**s_row, "owner_pid": 42}

    def _boom(pid):
        raise OSError("probe failed")

    check(_classify("not a row") == "unknown", "classify: non-dict row -> unknown")
    check(_classify(base, sessions=None, probe=lambda pid: False) == "unknown"
          and _classify(base) == "unknown", "classify: legacy owner-less row -> unknown")
    check(_classify(s_row, sessions={"sid"}) == "live", "classify: session in live list -> live")
    check(_classify(s_row, sessions={"other"}) == "dead",
          "classify: session absent from a readable list -> dead")
    check(_classify(s_row, sessions=None) == "unknown",
          "classify: unreadable session list -> unknown, never dead")
    check(_classify(p_row, probe=lambda pid: True) == "live", "classify: pid alive -> live")
    check(_classify(p_row, probe=lambda pid: False) == "dead", "classify: pid confirmed gone -> dead")
    check(_classify(p_row, probe=lambda pid: None) == "unknown",
          "classify: unresolvable pid probe -> unknown")
    check(_classify(p_row, probe=_boom) == "unknown", "classify: raising pid probe -> unknown")
    check(_classify(sp_row, sessions={"other"}, probe=lambda pid: True) == "live",
          "classify: any evidence of life beats a missing session")
    check(_classify(sp_row, sessions=None, probe=lambda pid: False) == "dead",
          "classify: confirmed-dead pid is positive evidence despite an unreadable list")
    check(_classify(sp_row, sessions=None, probe=lambda pid: None) == "unknown",
          "classify: every axis unreadable -> unknown")
    check(_classify(sp_row, sessions={"other"}, probe=lambda pid: False, at_host="HOST-B")
          == "unknown", "classify: a row from another host -> unknown")
    check(_classify(sp_row, sessions={"other"}, at_host=None) == "unknown",
          "classify: unresolvable current host -> unknown")
    check(_classify({**base, "owner_session_id": "sid"}, sessions={"other"}) == "unknown",
          "classify: owner fields without a host -> unknown")
    check(_classify({**p_row, "owner_pid": True}, probe=lambda pid: False) == "unknown",
          "classify: a non-int pid is ignored, not probed")
    check(_classify(s_row, sessions={"other"}, at_host="host-a") == "dead",
          "classify: host comparison is case-insensitive")
    check(base == _row("r", 1), "classify never mutates the row")

    check(state_rows.pid_state(os.getpid()) is True, "pid_state: this process is alive")
    gone = subprocess.Popen([sys.executable, "-c", "pass"], creationflags=NO_WINDOW)
    gone.wait(timeout=10)
    check(state_rows.pid_state(gone.pid) is False, "pid_state: an exited child is confirmed gone")
    check(state_rows.pid_state(0) is None and state_rows.pid_state(-5) is None and state_rows.pid_state(True) is None,
          "pid_state: invalid pids are unknown, not dead")
    check(ai.classify_owner({**p_row, "owner_pid": gone.pid, "owner_host": host},
                            live_session_ids=None, pid_probe=state_rows.pid_state, host=host) == "dead",
          "classify with the real probe: an exited owner pid -> dead")
    check(ai.classify_owner({**p_row, "owner_pid": os.getpid(), "owner_host": host},
                            live_session_ids=None, pid_probe=state_rows.pid_state, host=host) == "live",
          "classify with the real probe: a live owner pid -> live")

    # CLI end to end, hermetic state dir: the real `add` records the owner.
    cli_state = tmp / "cli-state"
    cli_env = {**os.environ, "CLAUDE_HOOKS_STATE_DIR": str(cli_state),
               "APP_LAUNCHER_SESSION_ID": "cli-sid", "CLAUDE_PID": str(os.getpid())}
    cli = subprocess.run(
        [sys.executable, str(ROOT / "skills" / "_lib" / "active_issue.py"), "add",
         str(ROOT), "852", "feat/852-cli"],
        capture_output=True, text=True, env=cli_env, creationflags=NO_WINDOW, timeout=60,
    )
    cli_rows = state_rows.read_rows(cli_state / ai.STATE_FILENAME)
    cli_row = next(iter(cli_rows.values()), {})
    check(cli.returncode == 0 and len(cli_rows) == 1
          and cli_row.get("owner_session_id") == "cli-sid"
          and cli_row.get("owner_pid") == os.getpid() and cli_row.get("owner_host") == host,
          f"CLI add records the owner in the state file ({cli.stdout.strip()} {cli.stderr.strip()})")

    # The checked-in skills are the executable lifecycle contract; pin every
    # branch that bypasses another workflow instead of relying on prose review.
    start_skill = (ROOT / "skills" / "issue-start" / "SKILL.md").read_text(encoding="utf-8")
    finish_skill = (ROOT / "skills" / "issue-finish" / "SKILL.md").read_text(encoding="utf-8")
    yolo_skill = (ROOT / "skills" / "issue-yolo" / "SKILL.md").read_text(encoding="utf-8")
    batch_skill = (ROOT / "skills" / "issue-batch" / "SKILL.md").read_text(encoding="utf-8")
    check("active_issue.py add" in start_skill, "issue-start writes the marker")
    check("active_issue.py remove" in finish_skill, "issue-finish clears the marker")
    # issue-yolo's Phase 4 delegates its ship steps to `/issue-finish` verbatim
    # (fleet-config#728) rather than restating them, so the marker-clear command
    # now lives only in finish_skill's text -- confirm yolo actually delegates
    # there rather than checking for a since-removed literal restatement.
    check("run the full **`/issue-finish` skill**" in yolo_skill,
          "issue-yolo Phase 4 delegates to issue-finish (which clears the marker)")
    check("active_issue.py add" in batch_skill, "issue-batch worktree setup writes the marker")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

_h.report_and_exit("test_active_issue")
