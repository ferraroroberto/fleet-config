"""pytest plugin: a gate's ``pytest -n`` runs only as many xdist workers as it holds shared tokens.

``gate_workers.env_for`` names it in ``PYTEST_PLUGINS``. The count is settled once, when the run starts: xdist cannot
add or drop workers later. The tokens are held until the process ends. A serial run has no workers and takes none.
"""
from __future__ import annotations

import os
import sys
import time

import fleet_gate_tokens
import pytest

# How long a run waits for its share before it starts with the tokens it has: most units of a gate that is over its
# share end sooner. It never starts with none.
SETTLE_SECONDS = 15.0

_tokens = fleet_gate_tokens.from_env(os.environ)
# A pytest that a test starts belongs to this run, and may not have this folder on its path.
_others = [name for name in os.environ.pop("PYTEST_PLUGINS", "").split(",") if name and name != __name__]
if _others:
    os.environ["PYTEST_PLUGINS"] = ",".join(_others)
_held = []


def _say(line: str) -> None:
    """One line on stderr: pytest has not set up its logging yet when this runs."""
    sys.stderr.write(line + "\n")
    sys.stderr.flush()


def _take(asked: int) -> int:
    deadline = time.monotonic() + SETTLE_SECONDS
    while len(_held) < asked:
        if not _held:
            wait = None
        elif len(_held) < _tokens.share:
            wait = max(0.0, deadline - time.monotonic())
        else:
            wait = 0.0
        token = _tokens.take(wait)
        if token is None:
            break
        _held.append(token)
    return len(_held)


@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config: pytest.Config) -> None:
    option = config.option
    asked = getattr(option, "numprocesses", None)
    if _tokens is None or not asked or option.collectonly or option.usepdb:
        return
    # "auto" and "logical" are resolved by xdist after this hook, and then capped by maxprocesses too.
    asked = min(asked if isinstance(asked, int) else _tokens.limit, option.maxprocesses or _tokens.limit, _tokens.limit)
    started = time.monotonic()
    try:
        option.maxprocesses = _take(asked)
    except OSError as exc:
        _say(f"GATE_WORKERS=unknown the shared limit could not be read ({type(exc).__name__}); running {asked}")
        return
    _say(f"GATE_WORKERS={option.maxprocesses} asked={asked} limit={_tokens.limit} "
         f"waited={time.monotonic() - started:.0f}s")
