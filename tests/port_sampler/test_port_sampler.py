"""Unit tests for skills/_lib/port_sampler/ (fleet-config#2574).

Grouping and owner memory are driven with synthetic table rows; one real loopback
connection proves the Windows table is read with the right layout, byte order and owner.

Run: `.venv/Scripts/python.exe tests/port_sampler/test_port_sampler.py`  (also invoked by tests/run_acceptance.py)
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

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from port_sampler import cli as ps  # noqa: E402
from port_sampler import windows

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


tmp = Path(tempfile.mkdtemp(prefix="port_sampler_"))
try:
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
