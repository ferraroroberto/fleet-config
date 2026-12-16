"""Always-on port burst sampler. stdlib only, no elevation.

An ephemeral-port warning is over before anyone looks, so this keeps the last 24 hours: once a
minute, one JSON line with the TIME_WAIT count grouped by owning process and remote port.
TIME_WAIT lasts about two minutes, so a per-minute sample sees every burst.

Windows reports no owner for a TIME_WAIT socket (owner PID 0), so the TCP table is also read
every `POLL_S` and each connection's owner is remembered while it is still live. A connection
that opened and closed between two reads stays `unknown`, never guessed.

Report-only: it opens no socket, changes no machine setting and stops no process.

    python port_sampler/cli.py run [--state-dir DIR]     # foreground
    python port_sampler/cli.py start                     # background, no window
    python port_sampler/cli.py status                    # is it running, and how fresh
    python port_sampler/cli.py report [--at UTC] [--window MIN]
    python port_sampler/cli.py install-logon             # Startup-folder launcher, no admin
    python port_sampler/cli.py uninstall-logon
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fleet_core import logon_process, runtime_files  # noqa: E402
from fleet_core.hooks_state import state_dir  # noqa: E402

from port_sampler.windows import (  # noqa: E402
    Row,
    bound_pids,
    command_line,
    image_names,
    process_label,
    tcp_rows,
    udp_pids,
)

POLL_S = 0.5            # how often live connections are read, so their owner is known once they close
SAMPLE_S = 60.0         # one record a minute; below TIME_WAIT's ~120 s, so no burst falls between two
KEEP_HOURS = 24
STALE_S = 180.0         # `status`: three missed samples
TOP_GROUPS = 25
TOP_HOLDERS = 10
TOP_CALLERS = 5
STARTUP_BAT_NAME = "FleetPortSampler.bat"
UNKNOWN = "unknown"
EPHEMERAL_START = 49152  # Windows' default dynamic range; a service's own port is below it

LISTEN, TIME_WAIT = 2, 11
STATE_NAMES = {1: "closed", 2: "listen", 3: "syn_sent", 4: "syn_received", 5: "established", 6: "fin_wait_1",
               7: "fin_wait_2", 8: "close_wait", 9: "closing", 10: "last_ack", 11: "time_wait", 12: "delete_tcb"}


class Labels:
    """PID to label, cached until `clear()` so a reused PID is renamed within a minute."""

    def __init__(self) -> None:
        self._cache: Dict[int, str] = {}
        self._images: Dict[int, str] = {}

    def __call__(self, pid: int) -> str:
        if pid not in self._cache:
            if pid not in self._images:
                self._images = image_names()
            image = self._images.get(pid)
            self._cache[pid] = process_label(image, command_line(pid)) if image else f"pid {pid} (gone or unreadable)"
        return self._cache[pid]

    def clear(self) -> None:
        self._cache, self._images = {}, {}


# ---- sampling -----------------------------------------------------------------

def is_local(raddr: bytes, laddr: bytes) -> bool:
    """True when the far end is this machine: loopback, or the same address as the near end."""
    if len(raddr) == 4:
        loopback = raddr[0] == 127
    else:  # ::1, or an IPv4 loopback address mapped into IPv6
        loopback = raddr == bytes(15) + b"\x01" or raddr[:13] == bytes(10) + b"\xff\xff\x7f"
    return loopback or raddr == laddr


def listeners(rows: Iterable[Row]) -> Dict[int, int]:
    return {r.lport: r.pid for r in rows if r.state == LISTEN}


def service_of(r: Row, listening: Dict[int, int]) -> Tuple[str, int]:
    """(side, port) that names the service at one end of a connection.

    `server`: this end owns the port. `client`: the far end does. `pair`: both ports are ephemeral,
    both ends are local and no listener is left -- the throwaway loopback pair a new asyncio loop
    builds on Windows -- so the port names nothing and every such connection shares one group (port 0)."""
    if r.lport in listening:
        return "server", r.lport
    if r.rport not in listening and r.rport >= EPHEMERAL_START:
        if r.lport < EPHEMERAL_START:
            return "server", r.lport  # its listener has closed
        if is_local(r.raddr, r.laddr):
            return "pair", 0
    return "client", r.rport


def utc(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


class Sampler:
    """Remembers who held each live connection, and turns one table read into a minute's record."""

    def __init__(self, label: Callable[[int], str]) -> None:
        self.label = label
        self.owners: Dict[Tuple[bytes, int, bytes, int], str] = {}
        self.callers: Dict[int, Dict[str, Set[tuple]]] = {}  # remote port -> process -> connections seen live
        self.polls = 0

    def observe(self, rows: List[Row]) -> None:
        listening = listeners(rows)
        present = set()
        for r in rows:
            if r.state == LISTEN:
                continue
            key = (r.laddr, r.lport, r.raddr, r.rport)
            present.add(key)
            if r.state != TIME_WAIT and r.pid:
                owner = self.owners[key] = self.label(r.pid)
                side, port = service_of(r, listening)
                if side != "server":
                    self.callers.setdefault(port, {}).setdefault(owner, set()).add(key)
        # A tuple that left the table may be reused by another process, so its owner is dropped.
        for key in self.owners.keys() - present:
            del self.owners[key]
        self.polls += 1

    def _time_wait_groups(self, rows: List[Row], listening: Dict[int, int]) -> Counter:
        groups: Counter = Counter()
        for r in rows:
            if r.state != TIME_WAIT:
                continue
            side, port = service_of(r, listening)
            local = is_local(r.raddr, r.laddr)
            if side == "server" and port in listening:  # the listener owns the port
                owner = self.label(listening[port])
            else:
                owner = self.owners.get((r.laddr, r.lport, r.raddr, r.rport), UNKNOWN)
            target = self.label(listening[port]) if side == "client" and local and port in listening else None
            groups[(side, port, owner, local, target)] += 1
        return groups

    def _holders(self, pids: Iterable[int]) -> Dict[str, Any]:
        by_process = Counter(self.label(pid) for pid in pids)
        return {"total": sum(by_process.values()), "top": by_process.most_common(TOP_HOLDERS)}

    def sample(self, rows: List[Row], sources: Dict[str, Callable[[], List[int]]], now: datetime) -> Dict[str, Any]:
        """One record. `sources` maps `bound` and `udp` to their PID lists; one that fails is
        recorded as an error, never as zero."""
        listening = listeners(rows)
        ranked = self._time_wait_groups(rows, listening).most_common()
        top = ranked[:TOP_GROUPS]
        record: Dict[str, Any] = {
            "utc": utc(now), "polls": self.polls,
            "states": dict(Counter(STATE_NAMES.get(r.state, str(r.state)) for r in rows)),
            "time_wait": sum(count for _, count in ranked),
            "groups": [{"side": side, "port": port, "owner": owner, "local": local, "target": target, "count": count}
                       for (side, port, owner, local, target), count in top],
            "other": sum(count for _, count in ranked[TOP_GROUPS:]),
            "callers": {str(port): [[owner, len(keys)] for owner, keys in
                                    sorted(self.callers[port].items(), key=lambda item: -len(item[1]))[:TOP_CALLERS]]
                        for port in sorted({key[1] for key, _ in top if key[0] != "server"}) if port in self.callers},
            "held": self._holders(r.pid for r in rows if r.pid and r.state not in (LISTEN, TIME_WAIT)),
        }
        for name, read in sources.items():
            try:
                record[name] = self._holders(read())
            except Exception as exc:  # noqa: BLE001 -- one failed source is recorded, never fatal
                record[name] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        self.callers, self.polls = {}, 0
        return record


# ---- the 24 h store -----------------------------------------------------------

def sampler_dir(base: Optional[Path] = None) -> Path:
    return (base or state_dir()) / "port-sampler"


def _hour_file(folder: Path, when: datetime) -> Path:
    return folder / f"samples-{when:%Y%m%dT%H}.jsonl"


def append(folder: Path, record: Dict[str, Any], now: datetime) -> None:
    """Add one record to the hour's file and delete the hours older than `KEEP_HOURS`."""
    with runtime_files.open_for_write(_hour_file(folder, now), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, separators=(",", ":")) + "\n")
    oldest = _hour_file(folder, now - timedelta(hours=KEEP_HOURS)).name
    for path in folder.glob("samples-*.jsonl"):
        if path.name < oldest:
            path.unlink()


def read_samples(folder: Path) -> List[Dict[str, Any]]:
    samples = []
    for path in sorted(folder.glob("samples-*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                samples.append(json.loads(line))
            except ValueError:
                continue  # a line cut short by a power loss
    return samples


def run(folder: Path, duration_s: Optional[float] = None, sample_s: float = SAMPLE_S) -> None:
    """Poll until killed (or `duration_s`). A failed read is logged once per distinct error."""
    labels = Labels()
    sampler = Sampler(labels)
    began = time.monotonic()
    next_sample, last_error = began + min(sample_s, 5.0), None
    while duration_s is None or time.monotonic() - began < duration_s:
        try:
            rows = tcp_rows()
            sampler.observe(rows)
            if time.monotonic() >= next_sample:
                next_sample = time.monotonic() + sample_s
                now = datetime.now(timezone.utc)
                bound = partial(bound_pids, set(listeners(rows)))
                append(folder, sampler.sample(rows, {"bound": bound, "udp": udp_pids}, now), now)
                labels.clear()
                last_error = None
        except Exception as exc:  # noqa: BLE001 -- the sampler must outlive one bad read
            error = f"{type(exc).__name__}: {str(exc)[:200]}"
            if error != last_error:
                logging.warning("⚠️ sample failed: %s", error)
                last_error = error
        time.sleep(POLL_S)


# ---- reading it back ----------------------------------------------------------

def parse_utc(text: str) -> datetime:
    """An ISO time; one without an offset is read as UTC, like every stored sample."""
    when = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return when.astimezone(timezone.utc) if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _top(holders: Dict[str, Any]) -> str:
    if "error" in holders:
        return f"not read ({holders['error']})"
    shown = ", ".join(f"{name} {count}" for name, count in holders["top"][:TOP_CALLERS])
    return f"{holders['total']}  {shown}"


def format_sample(sample: Dict[str, Any]) -> List[str]:
    lines = [f"{sample['utc']}  TIME_WAIT {sample['time_wait']}  polls {sample['polls']}"]
    for group in sample["groups"][:TOP_HOLDERS]:
        end = "local" if group["local"] else "network"
        if group["side"] == "server":
            lines.append(f"  {group['count']:>6}  served on :{group['port']} ({end}) by {group['owner']}")
            continue
        target = f", {group['target']}" if group["target"] else ""
        where = "local ephemeral pairs" if group["side"] == "pair" else f"to :{group['port']} ({end}{target})"
        lines.append(f"  {group['count']:>6}  {where}  from {group['owner']}")
        seen = sample["callers"].get(str(group["port"]))
        if group["owner"] == UNKNOWN and seen:
            lines.append("          seen live there: " + ", ".join(f"{name} {count}" for name, count in seen))
    for title, key in (("held", "held"), ("bound", "bound"), ("udp", "udp")):
        lines.append(f"  {title:<6}{_top(sample[key])}")
    return lines


def report(folder: Path, at: Optional[datetime] = None, window_min: float = 5.0) -> int:
    """Print the samples around `at`, or the five with the most TIME_WAIT. NO_DATA (exit 1) means
    nothing is known about that time, not that there was no burst."""
    samples = read_samples(folder)
    if at is None:
        chosen = sorted(sorted(samples, key=lambda s: -s["time_wait"])[:5], key=lambda s: s["utc"])
        where = f"the last {KEEP_HOURS} h"
    else:
        low, high = utc(at - timedelta(minutes=window_min)), utc(at + timedelta(minutes=window_min))
        chosen = [s for s in samples if low <= s["utc"] <= high]
        where = f"{low} .. {high}"
    if not chosen:
        print(f"NO_DATA: no sample in {where} (the sampler was not running then, or the time is older than {KEEP_HOURS} h)")
        return 1
    print(f"{len(chosen)} of {len(samples)} samples, {'busiest in' if at is None else 'within'} {where} (UTC)")
    for sample in chosen:
        print("\n".join(format_sample(sample)))
    return 0


def status(folder: Path) -> int:
    """Exit 0 needs both the lock held and a fresh sample; anything else exits 1."""
    held = logon_process.single_instance(folder)
    if held:
        held.close()
    samples = read_samples(folder)
    last = samples[-1]["utc"] if samples else None
    age = (datetime.now(timezone.utc) - parse_utc(last)).total_seconds() if last else None
    stale = age is None or age > STALE_S
    verdict = "NOT_RUNNING" if held else "STALE" if stale else "RUNNING"
    print(json.dumps({"verdict": verdict, "last_sample_utc": last, "samples": len(samples), "folder": str(folder)}))
    return 1 if held or stale else 0


def say(outcome: Tuple[int, str]) -> int:
    code, line = outcome
    print(line, file=sys.stderr if code else sys.stdout)
    return code


def start(folder: Path, state_override: Optional[str]) -> int:
    held = logon_process.single_instance(folder)
    if held is None:
        print("ALREADY_RUNNING")
        return 0
    held.close()
    started = logon_process.start_detached(
        [str(Path(__file__).resolve()), "run"] + (["--state-dir", state_override] if state_override else []))
    if started is None:
        print("ERROR: the sampler could not be started", file=sys.stderr)
        return 1
    print(f"STARTED pid={started[0]} breakaway={started[1]} folder={folder}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=("run", "start", "status", "report", "install-logon", "uninstall-logon"))
    ap.add_argument("--at", type=parse_utc, default=None, help="report: an ISO time, UTC unless it carries an offset")
    ap.add_argument("--window", type=float, default=5.0, help="report: minutes either side of --at")
    ap.add_argument("--state-dir", default=None, help="override the hooks state dir (tests)")
    ap.add_argument("--startup-dir", default=None, help="override the Startup folder (tests)")
    args = ap.parse_args(argv)
    folder = sampler_dir(Path(args.state_dir) if args.state_dir else None)
    startup = Path(args.startup_dir) if args.startup_dir else None
    if args.command == "uninstall-logon":
        return say(logon_process.uninstall_logon(STARTUP_BAT_NAME, startup))
    runtime_files.make_dirs(folder, parents=True, exist_ok=True)
    if args.command == "install-logon":
        return say(logon_process.install_logon(STARTUP_BAT_NAME, Path(__file__).resolve(), folder / "startup.log", startup))
    if args.command == "status":
        return status(folder)
    if args.command == "report":
        return report(folder, args.at, args.window)
    if args.command == "start":
        return start(folder, args.state_dir)
    lock = logon_process.single_instance(folder)
    if lock is None:
        print("ALREADY_RUNNING")
        return 2
    logging.basicConfig(handlers=[runtime_files.file_handler(folder / "sampler.log", encoding="utf-8")],
                        level=logging.INFO, format="%(asctime)s %(message)s")
    logging.info("ℹ️ sampler started")
    run(folder)
    return 0


if __name__ == "__main__":
    sys.exit(main())
