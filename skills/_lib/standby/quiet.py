"""Is any fleet service, Job or bot able to act on this machine?

Four places can start or hold one: Task Scheduler, the user's Startup folder, a listening fleet port
and a process running from a fleet repo's `.venv`. fleet-config's own `.venv` is left out: this check,
every agent hook and the local host probes run from it, and none of them reaches a shared endpoint.
"""
from __future__ import annotations

import json
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from fleet_core import logon_process
from no_window import NO_WINDOW

from standby.config import Project, State, Step

#: Not the checkout folder's name, which differs in a linked worktree.
OWN_REPO = "fleet-config"
#: Findings named in the report line; the rest are counted.
SHOWN = 12
TASK_FOLDER = "\\FleetStandby\\"
LAUNCHER_FOLDERS = ("\\applauncher\\", "\\applauncherlite\\")
POWERSHELL = "C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
_FACTS = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$tasks = @(Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\\Microsoft\\*' } | ForEach-Object {
  @{ path = $_.TaskPath; name = $_.TaskName; state = [string]$_.State
     action = [string](($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments) $($_.WorkingDirectory)" }) -join ' ') } })
$processes = @(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -or $_.ExecutablePath } | ForEach-Object {
  @{ pid = $_.ProcessId; text = "$($_.ExecutablePath) $($_.CommandLine)" } })
@{ tasks = $tasks; processes = $processes } | ConvertTo-Json -Depth 4 -Compress
"""


def _plain(text: str) -> str:
    return text.replace("\\", "/").lower()


def fleet_roots(projects: Iterable[Project]) -> List[str]:
    """Every spelling of the fleet folder a task, shortcut or command line may use."""
    roots = set()
    for project in projects:
        for folder in (project.path.parent, project.path.parent.resolve(), Path(project.table["cwd_prefix"]).parent):
            roots.add(_plain(str(folder)).rstrip("/") + "/")
    return sorted(roots)


def read_windows() -> Optional[Dict[str, Any]]:
    """Scheduled tasks and processes, or None when Windows would not say."""
    try:
        done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", _FACTS], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120,
                              creationflags=NO_WINDOW)
        return json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def task_findings(tasks: List[Dict[str, Any]], roots: List[str]) -> List[str]:
    found = []
    for task in tasks:
        folder = task["path"].lower()
        if folder == TASK_FOLDER.lower() or task["state"] == "Disabled":
            continue
        if folder in LAUNCHER_FOLDERS or any(root in _plain(task["action"]) for root in roots):
            found.append(f"scheduled task {task['path']}{task['name']}")
    return found


def process_findings(processes: List[Dict[str, Any]], roots: List[str]) -> List[str]:
    found = []
    for process in processes:
        text = _plain(process["text"])
        for root in roots:
            repo, sep, _ = text.partition(root)[2].partition("/.venv/")
            if sep and "/" not in repo and " " not in repo and repo != OWN_REPO:
                found.append(f"process {process['pid']} from {repo}")
                break
    return found


def startup_findings(folder: Path, roots: List[str]) -> List[str]:
    """Startup entries that name the fleet folder. A shortcut holds its target as ANSI or UTF-16 text."""
    found = []
    for entry in sorted(folder.iterdir()) if folder.is_dir() else []:
        if not entry.is_file():
            continue
        raw = entry.read_bytes()
        texts = [_plain(raw.decode(codec, errors="ignore")) for codec in ("latin-1", "utf-16-le")]
        texts.append(_plain(raw[1:].decode("utf-16-le", errors="ignore")))
        if any(root in text for root in roots for text in texts) and OWN_REPO not in texts[0]:
            found.append(f"startup entry {entry.name}")
    return found


def port_answers(port: int, host: str = "127.0.0.1", timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _port_findings(projects: List[Project]) -> List[str]:
    wanted: List[Tuple[str, int]] = [(project.name, port) for project in projects for port in project.ports]
    with ThreadPoolExecutor(max_workers=16) as pool:
        answers = list(pool.map(lambda row: port_answers(row[1]), wanted))
    return [f"port {port} ({name})" for (name, port), answered in zip(wanted, answers) if answered]


def check(projects: List[Project]) -> Step:
    roots = fleet_roots(projects)
    found = _port_findings(projects)
    unread = []
    facts = read_windows()
    if facts is None:
        unread.append("scheduled tasks and processes")
    else:
        found += task_findings(facts["tasks"], roots) + process_findings(facts["processes"], roots)
    try:
        found += startup_findings(logon_process.startup_dir(), roots)
    except (OSError, RuntimeError) as exc:
        unread.append(f"the Startup folder ({exc})")
    if found:
        more = f"; and {len(found) - SHOWN} more" if len(found) > SHOWN else ""
        return Step("quiet", State.FAIL, f"{len(found)} fleet entries can act here: {'; '.join(found[:SHOWN])}{more}")
    if unread:
        return Step("quiet", State.UNKNOWN, f"could not read {' or '.join(unread)}")
    return Step("quiet", State.PASS, "no fleet task, startup entry, port or process")
