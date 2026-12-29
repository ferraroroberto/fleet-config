"""The backup yields the drive: background priority on Windows, never fatal.

The Win32 call is faked, so no test changes this process's real priority.
"""

from __future__ import annotations

import logging
import types

from _suite import _cfg, check, tmp

# isort: split
import backup as bp
from backup import priority

BEGIN, END = priority.PROCESS_MODE_BACKGROUND_BEGIN, priority.PROCESS_MODE_BACKGROUND_END


class _Messages(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.records: list = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class _Fake:
    """Stands in for the Win32 call: records each flag, raises when told to refuse."""

    def __init__(self, refuse: bool = False) -> None:
        self.refuse, self.flags = refuse, []

    def __call__(self, flag: int) -> None:
        self.flags.append(flag)
        if self.refuse:
            raise OSError(5, "Access is denied")


def _run(fake: _Fake, platform: str = "win32"):
    """Enter and leave the mode under `fake`; returns (held, log records)."""
    real_set, real_sys = priority._set_priority_mode, priority.sys
    priority._set_priority_mode = fake
    priority.sys = types.SimpleNamespace(platform=platform)
    handler = _Messages()
    bp.logger.addHandler(handler)
    prior = bp.logger.level
    bp.logger.setLevel(logging.INFO)
    try:
        with priority.background_priority() as held:
            pass
        return held, handler.records
    finally:
        bp.logger.removeHandler(handler)
        bp.logger.setLevel(prior)
        priority._set_priority_mode, priority.sys = real_set, real_sys


fake = _Fake()
held, records = _run(fake)
check(held and fake.flags == [BEGIN, END],
      f"priority: begins background mode and leaves it again, got {fake.flags}")
check(len(records) == 1 and records[0].levelno == logging.INFO
      and "background" in records[0].getMessage(),
      "priority: the entered mode is logged as one info line")

fake = _Fake(refuse=True)
held, records = _run(fake)
check(not held and fake.flags == [BEGIN],
      f"priority: a refused mode is not held and never 'left', got {fake.flags}")
check(len(records) == 1 and records[0].levelno == logging.WARNING
      and "Access is denied" in records[0].getMessage(),
      "priority: a refusal logs one warning naming the error")

fake = _Fake()
held, records = _run(fake, platform="linux")
check(not held and fake.flags == [] and records == [],
      "priority: a no-op off Windows, nothing called and nothing logged")


def _main_code(fake: _Fake) -> int:
    """`main()`'s exit code with the engine stubbed out and the Win32 call faked."""
    real = (bp.cli.run, bp.cli.load_backup_config, priority._set_priority_mode, priority.sys)
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    bp.cli.run = lambda *args, **kwargs: (bp.EXIT_OK, [])
    bp.cli.load_backup_config = lambda path: _cfg(tmp)
    priority._set_priority_mode = fake
    priority.sys = types.SimpleNamespace(platform="win32")
    try:
        return bp.main(["--no-notify"])
    finally:
        bp.cli.run, bp.cli.load_backup_config, priority._set_priority_mode, priority.sys = real
        root.handlers[:] = handlers
        root.setLevel(level)


fake = _Fake()
check(_main_code(fake) == bp.EXIT_OK and fake.flags == [BEGIN, END],
      f"priority: main() holds background mode for the run, got {fake.flags}")
fake = _Fake(refuse=True)
check(_main_code(fake) == bp.EXIT_OK,
      "priority: a refused background mode never fails the backup")
