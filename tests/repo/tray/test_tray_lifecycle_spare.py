"""tray_lifecycle.ps1 ``-SpareMatch``: a restart can keep named child servers (fleet-config#2393).

``launch -Restart`` runs against a throwaway tree, tray -> hub -> {server -> model, helper},
under a temp ``.venv`` so no real tray can be selected:

* without ``-SpareMatch`` the whole tree is stopped;
* with it the matching grandchild and what it started keep their PIDs, and the rest is stopped;
* a pattern that does not parse refuses the restart before anything is stopped.

Windows PowerShell 5.1 only; elsewhere the suite records a skip.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402
from tray_fixture import (  # noqa: E402
    NW,
    POWERSHELL,
    STUB,
    blind_script,
    free_port,
    init_repo,
    kill_under,
    pid_running,
    process_started,
    run_ps,
)

_h = CheckHarness()
check = _h.check

# The tray starts the hub, the hub a server and a helper, the server a model. Every process
# carries this file's folder in its command line, so ``kill_under`` reaches all of them.
TREE = textwrap.dedent('''
    import json, os, subprocess, sys, time
    from pathlib import Path

    here = Path(__file__).parent
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
    role = sys.argv[1]

    def spawn(child):
        return subprocess.Popen([sys._base_executable, __file__, child], **quiet)

    def record(name):
        (here / (name + ".tmp")).write_text(str(os.getpid()))
        (here / (name + ".tmp")).replace(here / (name + ".pid"))

    record(role)
    if role == "tray":
        spawn("hub")
    elif role == "hub":
        spawn("kept-server")
        spawn("helper")
    elif role == "kept-server":
        spawn("model")
    time.sleep(180)
''')

ROLES = ("tray", "hub", "kept-server", "model", "helper")
SPARE = r"tree\.py[\"']?\s+kept-server(\s|$)"


def tree_pids(venv: Path) -> dict[str, int]:
    end = time.time() + 60
    while time.time() < end:
        found = {role: venv / f"{role}.pid" for role in ROLES}
        if all(path.exists() for path in found.values()):
            pids = {role: int(path.read_text()) for role, path in found.items()}
            # Each role's creation time, read while it surely runs: a PID Windows hands to a new
            # process after the role's stop must not read as the role still running.
            STARTED.update({pid: process_started(pid) for pid in pids.values()})
            return pids
        time.sleep(0.2)
    return {}


STARTED: dict[int, Optional[int]] = {}


def alive(pids: dict[str, int]) -> set[str]:
    return {role for role, pid in pids.items() if pid_running(pid, STARTED.get(pid))}


def settled(pids: dict[str, int], gone: set[str], timeout: float = 30.0) -> set[str]:
    """The roles still running once every role in ``gone`` has had time to exit.

    A forced stop returns before the process has exited, and a slow
    teardown (a box running several gates) keeps it running past the end of the
    restart. One probe straight after ``launch`` would read such a role as running,
    so the probe repeats while a role that should be gone still runs. It asks the OS,
    so a poll spawns nothing and the unit's spawn count does not follow box load. The wait
    is bounded: a role that never leaves is a real failure and stays in the result.
    """
    end = time.time() + timeout
    left = alive(pids)
    while left & gone and time.time() < end:
        time.sleep(0.2)
        left = alive(pids)
    return left


def build_app(base: Path) -> str:
    """The throwaway app every case restarts: a repo and a ``.venv`` holding the two scripts."""
    head = init_repo(base / "repo")
    venv = base / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, creationflags=NW)
    (venv / "tree.py").write_text(TREE, encoding="utf-8")
    (venv / "stub_server.py").write_text(STUB, encoding="utf-8")
    return head


def restart(base: Path, head: str, extra: list[str], gone: set[str]) -> tuple[subprocess.CompletedProcess, dict[str, int], set[str]]:
    """Start a tree, restart it with ``extra`` arguments, report which roles survived, then clear it.

    ``gone`` names the roles the restart is meant to stop; they are given time to exit before the survivors are read.
    """
    venv = base / ".venv"
    for stale in venv.glob("*.pid"):
        stale.unlink()
    port = free_port()
    subprocess.Popen([str(venv / "Scripts" / "python.exe"), str(venv / "tree.py"), "tray"], cwd=base,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    pids = tree_pids(venv)
    if not pids:
        check(False, "the throwaway tree came up")
        kill_under(base)
        return subprocess.CompletedProcess([], 1, "", ""), pids, set()
    res = run_ps([
        "-File", str(blind_script(base)), "launch", "-AppName", "stub", "-ScriptDir", str(base / "repo"),
        "-VenvDir", str(venv), "-TrayMatch", r"tree\.py[\"']?\s+tray", "-Ports", str(port),
        "-TrayLaunch", f"{venv / 'stub_server.py'} {port} {head}",
        "-VersionUrl", f"http://127.0.0.1:{port}/api/version", "-VerifyTimeoutSeconds", "30", "-Restart", *extra,
    ])
    left = settled(pids, gone)
    kill_under(base)
    return res, pids, left


if sys.platform != "win32" or not Path(POWERSHELL).exists():
    _h.skip("tray_lifecycle -SpareMatch: needs Windows PowerShell 5.1")
    _h.report_and_exit("test_tray_lifecycle_spare")

# A PID now held by another process than the one recorded (another creation time) is not that
# process: under load Windows reuses a stopped role's PID within the settle wait.
me, born = os.getpid(), process_started(os.getpid())
check(born is not None and pid_running(me, born) and not pid_running(me, born + 1),
      f"a live PID with another creation time reads as not running (born={born})")

tmp = Path(tempfile.mkdtemp(prefix="trayspare_"))
try:
    base = tmp / "app"
    head = build_app(base)
    res, _pids, left = restart(base, head, [], set(ROLES))
    detail = f"rc={res.returncode} left={sorted(left)} out={res.stdout[-300:]!r} err={res.stderr[-300:]!r}"
    check(res.returncode == 0 and not left, f"without -SpareMatch the whole tray tree is stopped ({detail})")

    res, pids, left = restart(base, head, ["-SpareMatch", SPARE], {"tray", "hub", "helper"})
    detail = f"rc={res.returncode} left={sorted(left)} out={res.stdout[-300:]!r} err={res.stderr[-300:]!r}"
    check(res.returncode == 0 and "from a new process" in res.stdout, f"a restart with -SpareMatch passes ({detail})")
    check("kept-server" in left, f"the matching grandchild keeps its PID across the restart ({detail})")
    check("model" in left, f"what the matching process started keeps its PID too ({detail})")
    check(not left & {"tray", "hub", "helper"}, f"the rest of the tray tree is stopped ({detail})")
    check(f"(PID {pids.get('kept-server')}) running" in res.stdout, f"the restart names what it left running ({detail})")

    res, _pids, left = restart(base, head, ["-SpareMatch", "(unclosed"], set())
    detail = f"rc={res.returncode} left={sorted(left)} err={res.stderr[-300:]!r}"
    # PowerShell wraps a thrown message at the console width, so whitespace is dropped before the match.
    said = "".join((res.stdout + res.stderr).split())
    check(res.returncode != 0 and "notavalidregex" in said, f"an unparsable -SpareMatch fails the restart ({detail})")
    check(left == set(ROLES), f"an unparsable -SpareMatch stops nothing ({detail})")
finally:
    kill_under(tmp)
    remove_dir(tmp)

_h.report_and_exit("test_tray_lifecycle_spare")
