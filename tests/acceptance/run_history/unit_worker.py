"""One worker process of a parallel gate: runs the units it is told to, one at a time.

`run_acceptance.py --worker N` ends up here with the same `Plan` the parent built. A unit name arrives per line on
stdin and one reply line goes back, so each unit runs through the same `Tally` calls as in a serial run. A process
per worker, because the checks patch `os.environ`, `sys.stdout` and `subprocess` in place, and the spawn and
coverage probes attribute by the process's one running unit.

The worker has its own temp root and hooks-state dir. What a unit and its children print is caught at the file
descriptors and returned with the result; the parent prints it whole.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
from typing import IO, Callable, Mapping

from unit_history import ledger

from acceptance.run_env.temp_dir import isolated_temp_dir, unit_leaks
from acceptance.run_history.tally import Tally
from acceptance.runtime_write.runtime_write_ratchet_gate import state_dir_redirected

# Starts every reply line, so a line an import printed before stdout was taken over is never read as one.
REPLY = "@unit-worker "


def _take(stream: IO[bytes]) -> str:
    """Everything in `stream`, which is emptied for the next unit."""
    stream.seek(0)
    data = stream.read()
    stream.seek(0)
    stream.truncate()
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n")


def _run_one(step: Callable[[Tally], None], name: str) -> dict:
    tally = Tally()
    try:
        step(tally)
    except Exception:  # noqa: BLE001 -- reported as this unit's failure, the worker goes on
        traceback.print_exc()
        tally = Tally()
        tally.add(1, 1, unit=name)
    return {"unit": name, "result": [tally.failures, tally.total, tally.skipped, len(tally.partly_units)]}


def _point(fd: int, flags: int) -> None:
    """Point the standard descriptor `fd` at the null device."""
    null = os.open(os.devnull, flags)
    os.dup2(null, fd)
    os.close(null)


def serve(steps: Mapping[str, Callable[[Tally], None]], number: int) -> int:
    """Answer unit names from stdin until it closes, which it also does when the parent dies."""
    sys.stdout.flush()
    commands = os.fdopen(os.dup(0), "r", encoding="utf-8")
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
    _point(0, os.O_RDONLY)  # no unit may read the command pipe
    with (tempfile.TemporaryFile(buffering=0) as printed,
          tempfile.TemporaryDirectory(prefix="fc-gate-worker-") as own):
        os.dup2(printed.fileno(), 1)
        os.dup2(printed.fileno(), 2)
        report = os.path.join(own, "units.jsonl")
        if os.environ.get(ledger.UNIT_REPORT_ENV):
            os.environ[ledger.UNIT_REPORT_ENV] = report
        with state_dir_redirected(f"w{number}"), isolated_temp_dir():
            replies.write(REPLY + "{}\n")
            replies.flush()
            for line in commands:
                name = line.strip()
                answer = _run_one(steps[name], name)
                sys.stdout.flush()
                sys.stderr.flush()
                answer.update(output=_take(printed), leaks=unit_leaks(name), rows="")
                if os.path.exists(report):
                    with open(report, "r+b") as rows:
                        answer["rows"] = _take(rows)
                replies.write(REPLY + json.dumps(answer) + "\n")
                replies.flush()
        _point(1, os.O_WRONLY)  # the capture file closes before the interpreter's own exit handlers print
        _point(2, os.O_WRONLY)
    return 0
