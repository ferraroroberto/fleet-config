"""Run gate units side by side in worker processes, slowest first.

`Pool.run` hands the units of one block to its workers and yields each unit's result in the block's listed order, so
the log, the unit report and the tally read the same as a serial run's however the units finished. Units named in
`shared_state.SERIAL_UNITS` run one at a time, beside the others. A worker that dies fails the unit it was running
and is replaced; the rest of the block still runs.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from typing import (
    BinaryIO,
    Container,
    Deque,
    Dict,
    Iterator,
    List,
    Mapping,
    Optional,
    Sequence,
)

from fleet_core import runtime_files
from gate_workers.on_path.fleet_gate_tokens import Tokens
from no_window import NO_WINDOW
from unit_history import ledger

from acceptance.run_history.unit_worker import REPLY

# A worker that got no more commands only removes its temp folder.
STOP_TIMEOUT_S = 60
# How often to say what is running while a unit's lines are waited for: the listed order holds finished ones back.
PROGRESS_SECONDS = 60


class Schedule:
    """Which unit a free worker takes next: the serial lane's when it is free, else the slowest left."""

    def __init__(self, names: Sequence[str], medians: Mapping[str, float], serial: Container[str]) -> None:
        # A unit with no recorded time may be the longest of all, so it never waits for the end.
        ordered = sorted(names, key=lambda name: -medians.get(name, float("inf")))
        self._serial_units = serial
        self._serial: Deque[str] = deque(n for n in ordered if n in serial)
        self._free: Deque[str] = deque(n for n in ordered if n not in serial)
        self._serial_running = False
        self._cond = threading.Condition()

    def take(self) -> Optional[str]:
        """The next unit, or None when none is left for this worker."""
        with self._cond:
            while True:
                if self._serial and not self._serial_running:
                    self._serial_running = True
                    return self._serial.popleft()
                if self._free:
                    return self._free.popleft()
                if not self._serial:
                    return None
                self._cond.wait()

    def done(self, name: str) -> None:
        with self._cond:
            if name in self._serial_units:
                self._serial_running = False
            self._cond.notify_all()


class _Worker:
    """One worker process and the pipe pair to it."""

    def __init__(self, command: Sequence[str], env: Mapping[str, str]) -> None:
        # subprocess-timeout-exempt: lives as long as the run; each suite in it has its own bound
        self._proc = subprocess.Popen(list(command), env=dict(env), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)

    def _reply(self) -> Optional[dict]:
        for line in self._proc.stdout:
            if line.startswith(REPLY):
                return json.loads(line[len(REPLY):])
        return None

    def ready(self) -> bool:
        return self._reply() is not None

    def run(self, name: str) -> Optional[dict]:
        """The unit's result, or None when the worker died under it."""
        try:
            self._proc.stdin.write(name + "\n")
            self._proc.stdin.flush()
        except OSError:
            return None
        return self._reply()

    def close(self) -> Optional[int]:
        try:
            self._proc.stdin.close()
        except OSError:
            pass
        try:
            return self._proc.wait(STOP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            return self._proc.wait()


class Pool:
    """The workers of one run; `env` is what they start with, before the parent's own isolation.

    With `tokens`, a unit starts only once its worker holds one of the tokens all gates on this machine share.
    """

    def __init__(self, command: Sequence[str], count: int, env: Mapping[str, str], serial: Container[str],
                 medians: Mapping[str, float], tokens: Optional[Tokens] = None) -> None:
        self.count = count
        self._tokens = tokens
        self._command, self._env, self._serial, self._medians = list(command), dict(env), serial, medians
        self._workers: List[Optional[_Worker]] = [None] * count

    def __enter__(self) -> "Pool":
        return self

    def __exit__(self, *_exc: object) -> None:
        for worker in self._workers:
            if worker is not None:
                worker.close()

    def _take_token(self) -> Optional[BinaryIO]:
        """A shared worker token; None without a shared limit, or when it cannot be read, which is said once."""
        tokens = self._tokens
        if tokens is None:
            return None
        try:
            return tokens.take()
        except OSError as exc:
            self._tokens = None
            print(f"⚠️ GATE_WORKERS=unknown the shared limit could not be read ({type(exc).__name__}); "
                  "the units left run outside it", file=sys.stderr, flush=True)
            return None

    def _run_on(self, number: int, name: str) -> dict:
        worker = self._workers[number]
        if worker is None:
            worker = _Worker([*self._command, str(number)], self._env)
            self._workers[number] = worker
            if not worker.ready():
                return self._dead(number, name, "could not start")
        started = time.perf_counter()
        return worker.run(name) or self._dead(number, name, "died", time.perf_counter() - started)

    def _dead(self, number: int, name: str, what: str, seconds: float = 0.0) -> dict:
        worker, self._workers[number] = self._workers[number], None
        code = worker.close() if worker is not None else None
        output = f"FAIL  {name}: its gate worker {what} (exit {code}), so the unit has no result\n"
        row = {"unit": name, "status": ledger.FAIL, "seconds": round(seconds, 3), "output": output}
        return {"unit": name, "result": [1, 1, 0], "output": output, "leaks": [], "rows": json.dumps(row) + "\n"}

    def run(self, names: Sequence[str]) -> Iterator[dict]:
        """Run every unit in `names`; yield the results in that order as soon as each can be."""
        schedule, tokens = Schedule(names, self._medians, self._serial), self._tokens
        finished: "queue.Queue[dict]" = queue.Queue()
        running: Dict[int, str] = {}

        def feed(number: int) -> None:
            while (name := schedule.take()) is not None:
                token = None
                try:
                    token = self._take_token()
                    running[number] = name
                    answer = self._run_on(number, name)
                except Exception as exc:  # noqa: BLE001 -- a lost result would leave the run waiting for ever
                    answer = self._dead(number, name, f"could not be used ({type(exc).__name__}: {exc})")
                finally:
                    running.pop(number, None)
                    if token is not None:
                        tokens.release(token)
                    schedule.done(name)
                finished.put(answer)

        for number in range(min(self.count, len(names))):
            threading.Thread(target=feed, args=(number,), daemon=True).start()
        results: Dict[str, dict] = {}
        next_note = time.monotonic() + PROGRESS_SECONDS
        for position, name in enumerate(names):
            while name not in results:
                if time.monotonic() >= next_note:
                    print(f"gate: {position + len(results)} of {len(names)} units finished, running: "
                          f"{', '.join(sorted(running.copy().values()))}", file=sys.stderr, flush=True)
                    next_note = time.monotonic() + PROGRESS_SECONDS
                try:
                    answer = finished.get(timeout=max(0.0, next_note - time.monotonic()))
                except queue.Empty:
                    continue
                results[answer["unit"]] = answer
            yield results.pop(name)


def write_rows(rows: str) -> None:
    """Append a unit's report lines to the run's own report; a run nobody measures has none."""
    path = os.environ.get(ledger.UNIT_REPORT_ENV)
    if path and rows:
        with runtime_files.open_for_write(path, "a", encoding="utf-8") as fh:
            fh.write(rows)
