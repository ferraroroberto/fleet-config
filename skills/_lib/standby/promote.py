"""Turn the standby live, only once the main machine is shown to be silent.

A refused connection still proves the main machine is up, so only silence counts. Silence proves
nothing while this machine is itself cut off, so a witness on the same network has to answer first.
"""
from __future__ import annotations

import errno
import json
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Callable, List

import browser_verify
from fleet_core import runtime_files
from no_window import NO_WINDOW

from standby.config import LIVE_NAME, Project, StandbyConfig, State, Step

CONNECT_TIMEOUT_S = 5.0
#: The main machine must stay silent through every round: one lost packet is not a dead machine.
ROUNDS = 3
ROUND_GAP_S = 5.0
START_TIMEOUT_S = 180
READY_POLL_S = 5.0
_REFUSED = {errno.ECONNREFUSED, errno.ECONNRESET, 10061, 10054}

#: Runs in app-launcher's own venv: a restored `jobs.json` creates no Task Scheduler entry by itself.
_JOBS_SCRIPT = """
import json, sys
from src import boot_autostart
from src.jobs import sync_schtasks
from src.jobs.registry.config import load_jobs
dry = "--dry-run" in sys.argv
made, by_hand = 0, []
for job in load_jobs().jobs:
    if job.schedule.type == "none":
        continue
    if job.elevated or job.session_less:
        by_hand.append(job.id)
    elif dry or sync_schtasks(job):
        made += 1
    else:
        raise SystemExit(f"job {job.id} was not registered")
if not dry:
    boot_autostart.enable()
print(json.dumps({"registered": made, "by_hand": by_hand}))
"""


class Answer(StrEnum):
    UP = "up"          # accepted or refused: something is there
    SILENT = "silent"  # no reply in time
    UNKNOWN = "unknown"  # the question itself failed (name lookup, no route)


def probe(host: str, port: int, timeout: float = CONNECT_TIMEOUT_S) -> Answer:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return Answer.UP
    except TimeoutError:
        return Answer.SILENT
    except OSError as exc:
        if exc.errno in _REFUSED:
            return Answer.UP
        return Answer.SILENT if exc.errno in (errno.ETIMEDOUT, 10060) else Answer.UNKNOWN


Prober = Callable[[str, int], Answer]


def check_main(cfg: StandbyConfig, ask: Prober = probe, pause: Callable[[float], None] = time.sleep) -> Step:
    """PASS only when a witness answers and every main address stays silent in every round."""
    name = "main machine is off"
    targets = [(host, port) for host in cfg.main_addresses for port in cfg.main_ports]
    for turn in range(ROUNDS):
        if turn:
            pause(ROUND_GAP_S)
        with ThreadPoolExecutor(max_workers=16) as pool:
            main = list(pool.map(lambda row: ask(*row), targets))
            witnesses = list(pool.map(lambda row: ask(*row), cfg.witnesses))
        up = [f"{host}:{port}" for (host, port), answer in zip(targets, main) if answer is Answer.UP]
        if up:
            return Step(name, State.FAIL, f"it still answers on {', '.join(up)}")
        unknown = [f"{host}:{port}" for (host, port), answer in zip(targets, main) if answer is Answer.UNKNOWN]
        if unknown:
            return Step(name, State.UNKNOWN, f"could not ask {', '.join(unknown)} (name or route)")
        if Answer.UP not in witnesses:
            return Step(name, State.UNKNOWN, "no witness answers, so this machine may be the one that is cut off")
    return Step(name, State.PASS, f"silent on {len(targets)} addresses in {ROUNDS} rounds, and a witness answers")


def register_jobs(launcher: Path, dry_run: bool = False) -> Step:
    argv = [str(launcher / ".venv" / "Scripts" / "python.exe"), "-c", _JOBS_SCRIPT] + (["--dry-run"] if dry_run else [])
    try:
        done = subprocess.run(argv, cwd=launcher, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=600, creationflags=NO_WINDOW)
        if done.returncode != 0:
            return Step("jobs", State.FAIL, (done.stderr.strip().splitlines() or ["no output"])[-1])
        result = json.loads(done.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired) as exc:
        return Step("jobs", State.FAIL, str(exc))
    detail = f"{result['registered']} Jobs {'would be ' if dry_run else ''}registered"
    if result["by_hand"]:
        detail += f"; register from an elevated shell: {', '.join(result['by_hand'])}"
    return Step("jobs", State.PASS, detail)


def start_app(project: Project, timeout: float = START_TIMEOUT_S) -> Step:
    """Start one tray and wait until its web server answers."""
    name = f"start {project.name}"
    keys = ("tray_cmd", "webapp_port", "browser_scheme", "api_version_path")
    missing = [key for key in keys if key not in project.table]
    if missing:
        return Step(name, State.FAIL, f"projects.toml has no {', '.join(missing)} for it")
    try:
        # No captured output: the tray inherits a pipe and would hold it open for its whole life.
        done = subprocess.run([str(project.path / project.table["tray_cmd"])], cwd=project.path, timeout=timeout,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Step(name, State.FAIL, str(exc))
    if done.returncode != 0:
        return Step(name, State.FAIL, f"{project.table['tray_cmd']} exited {done.returncode}")
    url = "{browser_scheme}://127.0.0.1:{webapp_port}{api_version_path}".format(**project.table)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if browser_verify.app_reachable(url):
            return Step(name, State.PASS, f"answers at {url}")
        time.sleep(READY_POLL_S)
    return Step(name, State.FAIL, f"started, but {url} did not answer in {timeout:.0f} s")


def go_live(cfg: StandbyConfig, projects: List[Project], home: Path) -> List[Step]:
    """Mark the machine live, register the Jobs and start the trays.

    The mark comes first: from the moment one tray may be up, the drill must not restore over it.
    """
    by_name = {project.name: project for project in projects}
    unknown = [name for name in (*cfg.start, "app-launcher") if name not in by_name]
    if unknown:
        return [Step("start", State.FAIL, f"not a fleet project: {', '.join(unknown)}")]
    stamp = json.dumps({"since": datetime.now(timezone.utc).isoformat()})
    runtime_files.save_text(home / LIVE_NAME, stamp, encoding="utf-8")
    steps = [Step("role", State.PASS, "this machine is marked live")]
    steps.append(register_jobs(by_name["app-launcher"].path))
    steps += [start_app(by_name[name]) for name in cfg.start]
    return steps
