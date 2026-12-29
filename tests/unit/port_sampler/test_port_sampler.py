"""Unit tests for skills/_lib/port_sampler/ (fleet-config#2574).

Grouping and owner memory are driven with synthetic table rows; one real loopback
connection proves the Windows table is read with the right layout, byte order and owner.
The gate's port guard (guard.py) is driven with fake holders, an injected port reading and a
fake clock, so no wait takes real time.

Run: `.venv/Scripts/python.exe tests/unit/port_sampler/test_port_sampler.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import contextlib
import io
import os
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import box_lock  # noqa: E402
import gate_evidence  # noqa: E402
from port_sampler import cli as ps  # noqa: E402
from port_sampler import guard, windows

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

LOOP, FAR = bytes([127, 0, 0, 1]), bytes([203, 0, 113, 7])
EST, TW, LISTEN = 5, ps.TIME_WAIT, ps.LISTEN
NOW = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)


def row(state: int, lport: int, rport: int = 0, pid: int = 0, raddr: bytes = LOOP) -> windows.Row:
    return windows.Row(state, LOOP, lport, bytes(4) if state == LISTEN else raddr, rport, pid)


def run_cmd(fn, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = fn(*args)
    return code, out.getvalue()


def broken_source() -> list:
    raise OSError("table unavailable")


HOLDER_PIDS = (900_001, 900_002, 900_003)
FREE = guard.Reading(10.0, "free")
FULL = guard.Reading(80.0, "13107 of 16384 dynamic TCP ports in use")
UNREAD = guard.Reading(None, "table unavailable")


def queue_gate(folder: Path, reading, on_sleep=lambda n: None, dead=()):
    """Take a slot in `folder`; (lines said, fake seconds waited, slot env, holders during the body)."""
    now, sleeps, lines = [0.0], [0], []

    def sleep(seconds: float) -> None:
        now[0] += seconds
        sleeps[0] += 1
        on_sleep(sleeps[0])

    def alive(pid: int) -> bool:
        return pid not in dead

    with mock.patch.dict(os.environ):
        os.environ.pop(guard.SLOT_ENV, None)  # this suite itself runs inside a gate
        with guard.slot("lane", reading, folder, alive, lines.append, lambda: now[0], sleep) as env:
            during = box_lock.holders(folder, alive)
    return lines, now[0], env, during


def slots(root: Path, name: str, pids=()) -> Path:
    folder = root / name
    folder.mkdir()
    for pid in pids:
        (folder / f"{box_lock.SHARED}.{pid}.fake.json").write_text(f'{{"repo": "holder-{pid}"}}', encoding="utf-8")
    return folder


def queue_checks(root: Path) -> None:
    """What makes a gate wait, and in which order."""
    one, two, three = HOLDER_PIDS

    # ---- the concurrency bound: a gate waits, names the holders, and starts when one ends ----
    lines, waited, env, during = queue_gate(slots(root, "under", (one,)), lambda: FREE)
    check(waited == 0 and len(during) == 2 and len(lines) == 1 and lines[0].startswith("PORT_GUARD=ok"),
          f"under the bound a gate starts at once and holds a slot -- {lines}")
    folder = slots(root, "bound", (one, two))

    def first_ends(sleeps: int) -> None:
        if sleeps == 2:
            (folder / f"{box_lock.SHARED}.{one}.fake.json").unlink()

    lines, waited, env, during = queue_gate(folder, lambda: FREE, first_ends)
    check(waited > 0 and f"holder-{one}" in lines[0] and "waiting" in lines[0],
          f"at the bound a gate waits and names the holders -- {lines}")
    check(lines[-1].startswith("PORT_GUARD=ok") and len(during) == guard.MAX_GATES,
          f"it starts once a holder ends, never over the bound -- {lines} {during}")
    check([p.name for p in folder.iterdir()] == [f"{box_lock.SHARED}.{two}.fake.json"],
          "its slot and its queue ticket are gone afterwards")

    # ---- arrival order: an older ticket goes first even when a slot is free ----
    folder = slots(root, "order")
    ticket = f"{box_lock.QUEUE}.{box_lock.SHARED}.{three}.1.older.json"
    (folder / ticket).write_text('{"repo": "older-lane"}', encoding="utf-8")
    lines, waited, _, _ = queue_gate(folder, lambda: FREE, lambda n: (folder / ticket).unlink(missing_ok=True))
    check(waited > 0 and "queued gate" in lines[0] and "older-lane" in lines[0],
          f"a newcomer lets an older queued gate go first -- {lines}")

    # ---- a gate that left the queue and comes back keeps its place and what is left of its wait ----
    folder = slots(root, "back", (one, two))
    (folder / ticket).write_text('{"repo": "older-lane"}', encoding="utf-8")

    def leave() -> None:
        queue = box_lock._scan(folder, lambda pid: True)[1]
        raise LookupError([t["name"] == ticket for t in queue])

    with mock.patch.dict(os.environ):
        os.environ.pop(guard.SLOT_ENV, None)
        for since, order in ((0, [False, True]), (None, [True, False])):
            try:
                with guard.slot("lane", lambda: FREE, folder, lambda pid: True, lambda line: None, waiting=leave, since_ns=since):
                    check(False, "a full PC gives no slot")
            except LookupError as left:
                check(left.args[0] == order, f"arrived at {since}: its place in the queue -- {left}")
        check([p.name for p in folder.iterdir() if p.name.startswith(box_lock.QUEUE)] == [ticket], "leaving drops its ticket")
        lines = []
        with guard.slot("lane", lambda: FREE, folder, lambda pid: True, lines.append, waited_s=guard.MAX_WAIT_MINUTES * 60):
            pass
        check("PORT_GUARD=timeout" in lines[-1], f"the bound covers the wait before it left -- {lines}")

    # ---- port use over the threshold: the gate waits, then starts when it drains ----
    readings = [FULL, FULL, FREE]
    folder = slots(root, "ports")
    seen = []
    lines, waited, _, _ = queue_gate(folder, lambda: readings.pop(0),
                                     lambda n: seen.append((len(box_lock.holders(folder)), len(list(folder.iterdir())))))
    check(waited > 0 and "port use 80%" in lines[0] and lines[-1].startswith("PORT_GUARD=ok") and not readings,
          f"port use over the limit makes a gate wait and prints the reading -- {lines}")
    check(seen == [(0, 1), (0, 1)], f"a gate waiting for ports keeps its ticket and holds no slot -- {seen}")
    limit = guard.Reading(guard.PORT_LIMIT_PERCENT, "at the limit")
    check(queue_gate(slots(root, "limit"), lambda: limit)[1] == 0, "use at the limit, not over it, does not wait")

    # ---- a dead holder or waiter never blocks ----
    folder = slots(root, "dead", (one, two))
    (folder / ticket).write_text("{}", encoding="utf-8")
    lines, waited, _, during = queue_gate(folder, lambda: FREE, dead=HOLDER_PIDS)
    check(waited == 0 and len(during) == 1, f"dead holders and tickets are dropped on the first look -- {lines}")


def outcome_checks(root: Path) -> None:
    """How a wait ends, and what it reports."""
    one, two, _ = HOLDER_PIDS

    # ---- timeout and unknown are their own states, and the gate still starts ----
    lines, waited, env, during = queue_gate(slots(root, "timeout", (one, two)), lambda: FREE)
    last = lines[-1]
    check("PORT_GUARD=timeout" in last and f"holder-{one}" in last and waited >= guard.MAX_WAIT_MINUTES * 60,
          f"past the overall bound the gate starts and says timeout -- {last}")
    check(len(during) == 3 and guard.SLOT_ENV in env, "a gate started on timeout still counts as running")
    check(len(lines) > 10, f"a long wait keeps printing, so it never looks like a hang -- {len(lines)} lines")
    lines = queue_gate(slots(root, "timeout_ports"), lambda: FULL)[0]
    check("PORT_GUARD=timeout" in lines[-1] and "port use 80%" in lines[-1], f"a port timeout names the reading -- {lines[-1]}")
    lines, waited, _, _ = queue_gate(slots(root, "unknown"), lambda: UNREAD)
    check(waited == 0 and len(lines) == 1 and "PORT_GUARD=unknown" in lines[0] and "table unavailable" in lines[0],
          f"an unread port use is unknown and does not wait -- {lines}")
    lines, waited, _, _ = queue_gate(slots(root, "unknown_bound", (one, two)), lambda: UNREAD)
    check(waited > 0 and "PORT_GUARD=timeout" in lines[-1], "with port use unknown the concurrency bound still applies")
    check(not any("PORT_GUARD=ok" in line for line in lines), f"neither state is reported as ok -- {lines[-1]}")

    # ---- a gate inside a gate never waits for its own parent ----
    folder = slots(root, "nested", (one, two))
    said = []
    for name, probe, nested in (("live", lambda pid: True, True), ("dead", lambda pid: pid != one, False)):
        with mock.patch.dict(os.environ, {guard.SLOT_ENV: str(folder / f"{box_lock.SHARED}.{one}.fake.json")}):
            said.clear()
            with guard.slot("lane", lambda: FREE, folder, probe, said.append):
                pass
        check(("PORT_GUARD=nested" in said[0]) is nested, f"a {name} parent slot: nested is {nested} -- {said}")


def reading_checks() -> None:
    """The dynamic range and the port table become one percentage, or unknown."""
    netsh = "Bereich\n-----\nStartport      : 50000\nAnzahl Ports   : 100\n"
    check(guard.parse_range(netsh) == range(50000, 50100), "the range is read by shape, whatever the language")
    with contextlib.suppress(OSError):
        guard.parse_range("no numbers here")
        check(False, "netsh output with no range is an error, not a default")
    table = [row(TW, 50001, 443), row(EST, 50001, 80), row(LISTEN, 50002), row(TW, 8000, 50003), row(TW, 50100, 443)]
    with mock.patch.object(guard.sys, "platform", "win32"):
        reading = guard.port_use(lambda: table, lambda: range(50000, 50100))
        check(reading.percent == 2.0, f"each dynamic local port in use counts once -- {reading}")
        broken = guard.port_use(broken_source, lambda: range(50000, 50100))
        check(broken.percent is None and "table unavailable" in broken.detail, f"a failed read is unknown, not 0% -- {broken}")
    if sys.platform == "win32":
        live = guard.port_use()
        check(live.percent is not None and 0 < live.percent <= 100, f"the real range and table are read -- {live}")


def gate_wiring_checks(root: Path) -> None:
    """gate_evidence.run takes the slot before it hashes the tree or starts the command."""
    order = []

    @contextlib.contextmanager
    def fake_slot(repo: str, say, limit=0, **_queue):
        order.append(f"slot {repo}")
        yield {guard.SLOT_ENV: "mine"}
        order.append("released")

    def fake_gate(argv, repo, env, timeout_s):
        order.append(f"gate {env.get(guard.SLOT_ENV)} {'PATH' in {k.upper() for k in env}}")
        return 0, [], True

    with mock.patch.object(guard, "slot", fake_slot), mock.patch.object(gate_evidence, "_run_gate", fake_gate), \
            mock.patch.object(gate_evidence, "tree_hash", lambda repo: (order.append("hash"), (None, "x"))[1]), \
            mock.patch.object(gate_evidence, "git_path", lambda repo, name: None), \
            mock.patch.object(gate_evidence.gate_settings, "read", lambda: gate_evidence.gate_settings.defaults("test")), \
            mock.patch.dict(os.environ, {"CLAUDE_HOOKS_STATE_DIR": str(root / "state")}):
        gate_evidence.run(root / "some-repo", "gate", ["x"])
    check(order == ["slot some-repo", "hash", "gate mine True", "released"],
          f"the slot is held from before the hash until the gate ends -- {order}")


tmp = Path(tempfile.mkdtemp(prefix="port_sampler_"))
try:
    queue_checks(tmp)
    outcome_checks(tmp)
    reading_checks()
    gate_wiring_checks(tmp)

    # ---- an owner seen while live survives into TIME_WAIT; one never seen stays unknown ----
    names = {10: "server.exe", 20: "client.exe", 30: "other.exe"}
    listener = row(LISTEN, 8000, pid=10)
    sampler = ps.Sampler(names.__getitem__)
    sampler.observe([listener, row(EST, 50001, 8000, pid=20), row(EST, 8000, 50001, pid=10)])
    rows = [listener, row(TW, 50001, 8000), row(TW, 50002, 8000), row(TW, 8000, 50003),
            row(TW, 50004, 443, raddr=FAR)]
    sampler.observe(rows)
    record = sampler.sample(rows, {"bound": lambda: [20, 20], "udp": broken_source}, NOW)
    groups = {(g["side"], g["port"], g["owner"]): g for g in record["groups"]}
    check(record["time_wait"] == 4 and set(groups) == {("client", 8000, "client.exe"), ("client", 8000, ps.UNKNOWN),
                                                        ("server", 8000, "server.exe"), ("client", 443, ps.UNKNOWN)},
          f"TIME_WAIT is grouped by owner and service port, unseen owners stay unknown -- {record['groups']}")
    check(groups.get(("client", 8000, ps.UNKNOWN), {}).get("target") == "server.exe"
          and groups.get(("client", 443, ps.UNKNOWN), {}).get("local") is False,
          f"a local target is named by its listener; a network one is not -- {record['groups']}")
    check(record["callers"].get("8000") == [["client.exe", 1]],
          f"the processes seen live on an unattributed port are listed -- {record['callers']}")
    check(record["bound"] == {"total": 2, "top": [("client.exe", 2)]} and "error" in record["udp"],
          f"a source that fails is recorded as an error, never as zero -- {record['bound']} {record['udp']}")

    # ---- a tuple that left the table may be reused, so its old owner is forgotten ----
    sampler.observe([listener])
    sampler.observe([listener, row(TW, 50001, 8000)])
    reused = sampler.sample([listener, row(TW, 50001, 8000)], {}, NOW)
    check([g["owner"] for g in reused["groups"]] == [ps.UNKNOWN] and reused["callers"] == {},
          f"a reused 4-tuple does not inherit the previous owner, and callers reset each sample -- {reused}")

    # ---- throwaway loopback pairs (both ports ephemeral, no listener) share one group ----
    pairs = ps.Sampler(lambda pid: "churn.exe")
    pairs.observe([row(EST, 50100, 50101, pid=30), row(EST, 50101, 50100, pid=30)])
    left = [row(TW, 50200 + n, 60200 + n) for n in range(40)] + [row(TW, 9000, 50300)]
    pairs.observe(left)
    swept = pairs.sample(left, {}, NOW)
    by_side = {(g["side"], g["port"]): g["count"] for g in swept["groups"]}
    check(by_side == {("pair", 0): 40, ("server", 9000): 1},
          f"ephemeral pairs collapse into one group; a closed listener keeps its own port -- {by_side}")
    check(swept["callers"].get("0") == [["churn.exe", 2]], f"who held pairs live is recorded -- {swept['callers']}")
    text = "\n".join(ps.format_sample({**swept, "bound": {"total": 0, "top": []}, "udp": {"total": 0, "top": []}}))
    check("local ephemeral pairs" in text and "seen live there: churn.exe 2" in text, f"the report names the pairs -- {text}")

    # ---- a label carries the venv's repo and script, never paths or arguments ----
    label = windows.process_label("pythonw.exe", r'"D:\apps\demo-app\.venv\Scripts\pythonw.exe" D:\apps\demo-app\launcher.py --token s3cret')
    check(label == "pythonw.exe [demo-app] launcher.py", f"venv repo and script name only -- {label!r}")
    label = windows.process_label("python.exe", r'python.exe -m src.server --key=s3cret D:\x\y.txt')
    check(label == "python.exe -m src.server" and windows.process_label("a.exe", None) == "a.exe",
          f"module name only; the image name when the command line can't be read -- {label!r}")

    # ---- the real tables: a closed loopback connection keeps this process as its owner ----
    labels = ps.Labels()
    live = ps.Sampler(labels)
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    client = socket.create_connection(("127.0.0.1", port))
    accepted, _ = server.accept()
    # A table read on a busy box can lag the connect, so the live pair is awaited, never assumed.
    loopback = socket.inet_aton("127.0.0.1")
    live_key = (loopback, client.getsockname()[1], loopback, port)
    deadline = time.monotonic() + 5.0
    while True:
        live.observe(windows.tcp_rows())
        if live_key in live.owners or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    check(live_key in live.owners, f"the live loopback pair is read from the table within 5 s -- port {live_key[1]}")
    client.close()
    time.sleep(0.2)
    accepted.close()
    time.sleep(0.2)
    after = windows.tcp_rows()
    live.observe(after)
    ps.TOP_GROUPS = len(after)  # a busy box has more groups than the cap; this one connection must not be cut
    real = live.sample(after, {"udp": windows.udp_pids}, datetime.now(timezone.utc))
    server.close()
    mine = [g for g in real["groups"] if g["side"] == "client" and g["port"] == port]
    me = labels(os.getpid())
    # Another TIME_WAIT pair on a reused port is a separate, unowned group; only this connection's must name us.
    check(any(g["owner"] == me and g["local"] and g["target"] == me for g in mine)
          and "test_port_sampler.py" in me,
          f"the closed connection is attributed to this process by port {port} -- {mine} me={me!r}")
    check(real["udp"].get("total", 0) > 0 and real["states"].get("listen", 0) > 0, f"UDP and listener rows read -- {real['states']}")
    bound = socket.socket()
    bound.bind(("127.0.0.1", 0))
    pids = windows.bound_pids(set(ps.listeners(windows.tcp_rows())))
    bound.close()
    check(os.getpid() in pids, "a bound-only socket, which the TCP table omits, is counted from netstat -anoq")

    # ---- 24 h retention ----
    store = ps.sampler_dir(tmp / "keep")
    store.mkdir(parents=True)
    for hours in (30, 25, 24, 1, 0):
        when = NOW - timedelta(hours=hours)
        ps.append(store, {"utc": ps.utc(when), "time_wait": hours}, when)
    ps.append(store, {"utc": ps.utc(NOW), "time_wait": 0}, NOW)
    kept = sorted({s["time_wait"] for s in ps.read_samples(store)})
    check(kept == [0, 1, 24], f"hours older than 24 h are deleted, the rest kept -- {kept}")

    # ---- report: the asked window, and NO_DATA when nothing is known ----
    store = ps.sampler_dir(tmp / "report")
    store.mkdir(parents=True)
    for minute, total in ((0, 5), (20, 900)):
        ps.append(store, {**swept, "utc": ps.utc(NOW + timedelta(minutes=minute)), "time_wait": total,
                          "bound": {"total": 0, "top": []}, "udp": {"error": "x"}}, NOW)
    code, text = run_cmd(ps.report, store, ps.parse_utc("2026-01-02T12:20:00Z"), 5.0)
    check(code == 0 and "TIME_WAIT 900" in text and "TIME_WAIT 5 " not in text and "not read (x)" in text,
          f"--at prints only the samples in its window -- {text}")
    check(ps.parse_utc("2026-01-02T14:20:00+02:00") == ps.parse_utc("2026-01-02T12:20:00"),
          "an offset is converted; a bare time is UTC")
    code, text = run_cmd(ps.report, store, NOW + timedelta(hours=3), 5.0)
    check(code == 1 and text.startswith("NO_DATA"), f"a window with no sample is NO_DATA, not an empty success -- {code} {text!r}")

    # ---- status and start ----
    code, text = run_cmd(ps.status, store)
    check(code == 1 and '"NOT_RUNNING"' in text, f"no lock holder is NOT_RUNNING -- {text!r}")
    held = ps.logon_process.single_instance(store)
    code, text = run_cmd(ps.status, store)
    check(code == 1 and '"STALE"' in text, f"a lock holder with old samples is STALE -- {text!r}")
    started = subprocess.run([sys.executable, str(REPO / "skills" / "_lib" / "port_sampler" / "cli.py"), "start",
                              "--state-dir", str(tmp / "report")], capture_output=True, text=True, timeout=30)
    check(held is not None and started.returncode == 0 and started.stdout.strip() == "ALREADY_RUNNING",
          f"start spawns nothing while one is running -- {started.stdout!r} {started.stderr!r}")
    held.close()

    # ---- the run loop writes a sample from the real tables ----
    store = ps.sampler_dir(tmp / "run")
    store.mkdir(parents=True)
    ps.run(store, duration_s=2.0, sample_s=1.0)
    samples = ps.read_samples(store)
    check(samples and "error" not in samples[0]["bound"] and samples[0]["polls"] >= 1
          and samples[0]["held"]["total"] > 0, f"a sample is recorded -- {samples[:1]}")
finally:
    remove_dir(tmp)

_h.report_and_exit("test_port_sampler")
