"""No step is silent long enough for the launcher to kill the job, and every exit says why.

A fake clock advances on each filesystem call, so a slow disk is simulated
deterministically: whole runs take simulated days, and the longest gap between
two log lines must stay inside the watchdog window.
"""

from __future__ import annotations

import contextlib
import logging
import os
import time
from pathlib import Path

from _suite import _cfg, _make_junction, _write, check, skip, tmp

# isort: split
import backup as bp
import runtime_files

#: app-launcher's default `no_output_seconds`, which the backup Job runs under.
WATCHDOG_WINDOW = 3600.0
#: Simulated seconds per filesystem call: over this many files, any one step
#: that stays quiet for its whole length blows the window.
CALL_COST = 120.0
FILES = 100


class _Lines(logging.Handler):
    """Every backup log line with the clock reading it was written at."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.lines: list = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append((time.monotonic(), record.getMessage()))


@contextlib.contextmanager
def _captured():
    handler = _Lines()
    prior = bp.logger.level
    bp.logger.addHandler(handler)
    bp.logger.setLevel(logging.INFO)
    try:
        yield handler
    finally:
        bp.logger.removeHandler(handler)
        bp.logger.setLevel(prior)


@contextlib.contextmanager
def _slow_disk():
    """Fake `time.monotonic`, advanced by each patched filesystem call."""
    now = [0.0]
    targets = [(os, "link"), (os, "unlink"), (os, "rmdir"), (os, "scandir"),
               (Path, "open"), (Path, "stat"), (Path, "is_file"),
               (runtime_files, "copy_with_metadata")]
    originals = [(owner, name, getattr(owner, name)) for owner, name in targets]

    def slowed(real):
        def call(*args, **kwargs):
            now[0] += CALL_COST
            return real(*args, **kwargs)
        return call

    real_monotonic = time.monotonic
    time.monotonic = lambda: now[0]
    for owner, name, real in originals:
        setattr(owner, name, slowed(real))
    try:
        yield now
    finally:
        for owner, name, real in originals:
            setattr(owner, name, real)
        time.monotonic = real_monotonic


slow_cfg = _cfg(tmp, source_root=tmp / "slow-fleet", dest=tmp / "slow-dest",
                transcripts_src=tmp / "slow-transcripts", transcripts_dest=tmp / "slow-tdest",
                codex_sessions_src=tmp / "slow-no-codex", keep_daily=1, keep_weekly=0)
slow_cfg.source_root.mkdir()
for number in range(FILES):
    _write(slow_cfg.transcripts_src / f"p{number}" / f"{number:08d}-0000-0000-0000-000000000000.jsonl",
           f"line {number}\n")

original_preflight = bp.cli._preflight
bp.cli._preflight = lambda source, dest: None  # temp dirs share a volume by construction
try:
    for day, label in (("2026-08-10", "first run (full copy, latest/ rebuild)"),
                       ("2026-08-11", "next run (hardlinks, incremental latest/, prune)")):
        with _captured() as log, _slow_disk() as clock:
            code, _ = bp.run(slow_cfg, today=day, notify=False)
            stamps = [at for at, _ in log.lines] + [clock[0]]
        longest = max(later - earlier for earlier, later in zip(stamps, stamps[1:]))
        check(code == bp.EXIT_OK, f"silence: the slow {label} still passes, got {code}")
        check(clock[0] > 10 * WATCHDOG_WINDOW,
              f"silence: the simulated {label} far outlasts the window ({clock[0]:.0f}s)")
        check(longest <= WATCHDOG_WINDOW,
              f"silence: {label} is never quiet past the watchdog window, "
              f"longest gap {longest:.0f}s")
    check(not (slow_cfg.transcripts_dest / "2026-08-10").exists(),
          "silence: the second run really pruned the first snapshot")
finally:
    bp.cli._preflight = original_preflight


# ---- every exit path ends on a line naming its reason ------------------
def _last_line_of_main(run_stub):
    """`main()`'s exit code and final log line, with the run itself replaced."""
    real_run, real_load = bp.cli.run, bp.cli.load_backup_config
    real_priority = bp.cli.background_priority
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    # Keeps this process out of Windows background mode (`background_priority.py` covers it).
    bp.cli.run, bp.cli.load_backup_config = run_stub, lambda path: slow_cfg
    bp.cli.background_priority = lambda: contextlib.nullcontext(False)
    try:
        with _captured() as log:
            code = bp.main(["--no-notify"])
        return code, log.lines[-1][1]
    finally:
        bp.cli.run, bp.cli.load_backup_config = real_run, real_load
        bp.cli.background_priority = real_priority
        root.handlers[:] = handlers
        root.setLevel(level)


def _raise(exc):
    def stub(*args, **kwargs):
        raise exc
    return stub


code, line = _last_line_of_main(lambda *a, **k: (bp.EXIT_OK, []))
check(code == bp.EXIT_OK and "exit 0: ok" in line, f"exit line: success names itself, got {line!r}")
code, line = _last_line_of_main(lambda *a, **k: (bp.EXIT_VERIFY_FAILED, []))
check(code == bp.EXIT_VERIFY_FAILED and "session-archive check failed" in line,
      f"exit line: a failed check names its reason, got {line!r}")
for error in (MemoryError(), KeyboardInterrupt()):
    name = type(error).__name__
    code, line = _last_line_of_main(_raise(error))
    check(code == bp.EXIT_CRASHED and f"unhandled error: {name}" in line,
          f"exit line: {name} still ends on a final line, got {code} {line!r}")


# ---- the reporting delete never enters a junction ----------------------
outside = _write(tmp / "keep-outside" / "precious.md", "keep")
doomed = tmp / "doomed"
_write(doomed / "sub" / "a.md", "a")
if _make_junction(doomed / "sub" / "link", outside.parent):
    from backup.tree import iter_files, remove_tree

    listed = sorted(rel for rel, _ in iter_files(doomed, "test"))
    check(listed == ["sub/a.md"], f"tree: a walk does not follow a junction, got {listed}")
    remove_tree(doomed, "test")
    check(not doomed.exists(), "tree: the whole tree is removed, junction included")
    check(outside.read_text(encoding="utf-8") == "keep",
          "tree: the junction's target is left untouched")
else:
    skip("tree: junction safety (cannot create a junction here)")
