"""Port guard: a gate waits for a free slot and for free TCP ports before it starts.

Several lanes gating at once can use up the machine's ephemeral ports, and then every local web
app stops answering. ``slot`` queues a gate in arrival order on ``box_lock``'s counted mode until
fewer than ``limit`` run (the launcher's "Max gates at once on this PC" setting, else ``MAX_GATES``)
and dynamic-port use is at most ``PORT_LIMIT_PERCENT``.

The slots are ``box_lock`` markers in their own folder, ``gate-slots/``, not in the burn lock's: a
gate that takes the burn lock itself would otherwise wait on the marker its own wrapper holds.

One state line ends the wait, and the gate starts in every case:

    PORT_GUARD=ok       a slot was free and port use was under the limit
    PORT_GUARD=unknown  a slot was free, port use could not be read: the bound alone applied
    PORT_GUARD=timeout  neither cleared within ``MAX_WAIT_MINUTES``; the gate starts anyway
    PORT_GUARD=nested   started by a gate that already holds a slot, so nothing to wait for

It reads the port table and changes no machine setting.
"""
from __future__ import annotations

import contextlib
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Dict, Iterator, List, NamedTuple, Optional

import box_lock
from fleet_core.hooks_state import state_dir
from fleet_core.state_rows import pid_state
from no_window import NO_WINDOW

from port_sampler.windows import tcp_rows

SLOT_DIRNAME = "gate-slots"
# The bound when the launcher's setting cannot be read. Two gates overlap without filling the range;
# the recorded run-outs had three or more.
MAX_GATES = 2
# Half the range left free is room for the burst of the gate about to start.
PORT_LIMIT_PERCENT = 50.0
# Longer than one full gate on a loaded box (about 30 minutes), and under the hour of silence or
# waiting after which a scheduled run is given up on.
MAX_WAIT_MINUTES = 45.0
# The slot marker of the gate that started this process, so a gate inside a gate never waits for its parent.
SLOT_ENV = "FLEET_GATE_SLOT"
NETSH_TIMEOUT_S = 30

log = logging.getLogger(__name__)


class Reading(NamedTuple):
    """Dynamic TCP port use, or ``percent=None`` with the reason it is unknown."""
    percent: Optional[float]
    detail: str


def parse_range(output: str) -> range:
    """The dynamic range in ``netsh`` output. Read by shape, since netsh localises its words."""
    numbers = [int(n) for n in re.findall(r":\s*(\d+)\s*$", output, re.MULTILINE)]
    if len(numbers) != 2 or numbers[1] <= 0:
        raise OSError("netsh named no dynamic port range")
    return range(numbers[0], numbers[0] + numbers[1])


def dynamic_range() -> range:
    res = subprocess.run(["netsh", "int", "ipv4", "show", "dynamicport", "tcp"], capture_output=True, text=True,
                         encoding="oem", errors="replace", timeout=NETSH_TIMEOUT_S, creationflags=NO_WINDOW)
    if res.returncode != 0:
        raise OSError(f"netsh exit {res.returncode}")
    return parse_range(res.stdout)


def port_use(rows: Callable[[], List] = tcp_rows, dynamic: Callable[[], range] = dynamic_range) -> Reading:
    """Share of the dynamic TCP range in use now. A failed read is unknown, never zero."""
    if sys.platform != "win32":
        return Reading(None, f"no port reader on {sys.platform}")
    try:
        ports = dynamic()
        used = len({r.lport for r in rows() if r.lport in ports})
    except (OSError, AttributeError, subprocess.SubprocessError) as exc:
        return Reading(None, f"{type(exc).__name__}: {str(exc)[:200]}")
    return Reading(100.0 * used / len(ports), f"{used} of {len(ports)} dynamic TCP ports in use")


def nested(probe: Callable[[int], Optional[bool]] = pid_state) -> bool:
    """Did a gate that still holds its slot start this process?"""
    path = os.environ.get(SLOT_ENV)
    if not path or not Path(path).exists():
        return False
    pid = Path(path).name.split(".")[1:2]
    return bool(pid and pid[0].isdigit()) and probe(int(pid[0])) is not False


def _ports_reason(reading: Reading) -> Optional[str]:
    if reading.percent is None or reading.percent <= PORT_LIMIT_PERCENT:
        return None
    return f"port use {reading.percent:.0f}% is over {PORT_LIMIT_PERCENT:g}% ({reading.detail})"


def wait_reason(limit: int, read: Callable[[], Reading] = port_use, folder: Optional[Path] = None,
                probe: Callable[[int], Optional[bool]] = pid_state) -> Optional[str]:
    """Why a gate starting now would wait for a slot, or ``None``. It takes no slot, so two gates asking
    at the same moment can both be told one is free; the second then queues as usual."""
    blockers = box_lock.counted_blockers(limit, folder or state_dir() / SLOT_DIRNAME, probe)
    if blockers != []:
        return f"held by {box_lock.describe_holders(blockers)}"
    return _ports_reason(read())


@contextlib.contextmanager
def slot(repo: str, read: Callable[[], Reading] = port_use, folder: Optional[Path] = None,
         probe: Callable[[int], Optional[bool]] = pid_state, say: Callable[[str], None] = log.info,
         clock: Callable[[], float] = time.monotonic,
         sleep: Callable[[float], None] = time.sleep, limit: int = MAX_GATES,
         waiting: Callable[[], None] = lambda: None, since_ns: Optional[int] = None,
         waited_s: float = 0.0) -> Iterator[Dict[str, str]]:
    """Hold a gate slot for the body; yields the environment the gate's processes need.

    ``waiting`` runs on every look that finds no slot and may raise to leave the queue. A gate that
    comes back passes ``since_ns`` (its first arrival) and ``waited_s`` to keep its place and its deadline.
    """
    if nested(probe):
        say("PORT_GUARD=nested the gate that started this one holds the slot")
        yield {}
        return
    folder = folder or state_dir() / SLOT_DIRNAME
    last = Reading(None, "not read")

    def ports_full() -> Optional[str]:
        nonlocal last
        last = read()
        return _ports_reason(last)

    started = clock()
    with contextlib.ExitStack() as stack:
        try:
            marker = stack.enter_context(box_lock.held(
                box_lock.SHARED, repo, max(0.0, MAX_WAIT_MINUTES - waited_s / 60), folder=folder, probe=probe, report=say, clock=clock,
                sleep=sleep, limit=limit, admit=ports_full, name="port guard",
                waiting=waiting, since_ns=since_ns))
        except box_lock.BoxLockTimeout as exc:
            say(f"⚠️ PORT_GUARD=timeout {exc}; starting the gate anyway")
            # Counted although it is over the bound, so the gates behind it still see it running.
            marker = box_lock.write_marker(box_lock.SHARED, repo, folder)
            if marker is not None:
                stack.callback(box_lock.release, marker)
        else:
            waited = f"waited={waited_s + clock() - started:.0f}s"
            if last.percent is None:
                say(f"⚠️ PORT_GUARD=unknown {waited} port use not read ({last.detail}); "
                    f"only the bound of {limit} gates applied")
            else:
                say(f"PORT_GUARD=ok {waited} port use {last.percent:.0f}% ({last.detail})")
        yield {SLOT_ENV: str(marker)} if marker is not None else {}
