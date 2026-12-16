"""A per-user background process: one instance per state folder, started detached, started again at logon.

Shared by the always-on host watchers (`stall_probe.py`, `port_sampler.py`). The logon start is a
plain file in the user's Startup folder: no admin rights and no Task Scheduler.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import IO, List, Optional, Tuple

from no_window import NO_WINDOW

from . import runtime_files

REPO_ROOT = Path(__file__).resolve().parents[3]
VENV_PYTHON = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def single_instance(folder: Path, lock_name: str = "probe.lock") -> Optional[IO[bytes]]:
    """An exclusive byte lock held for the process's life, or None when another process holds it."""
    import msvcrt  # Windows-only; imported here so the module still loads elsewhere
    handle = runtime_files.open_for_write(folder / lock_name, "a+b")
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def start_detached(args: List[str]) -> Optional[Tuple[int, bool]]:
    """Run `args` (a script path and its arguments) under `pythonw`, detached from this session.
    Returns (pid, broke away from the job), or None when it could not be started."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    cmd = [str(pythonw if pythonw.exists() else sys.executable), *args]
    # Outlive the starting session's job when it allows breakaway, else start plain.
    for extra in (subprocess.CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB, subprocess.CREATE_NEW_PROCESS_GROUP):
        try:
            proc = subprocess.Popen(cmd, creationflags=NO_WINDOW | extra, close_fds=True, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            continue
        return proc.pid, bool(extra & CREATE_BREAKAWAY_FROM_JOB)
    return None


def startup_dir() -> Path:
    """The per-user Startup folder."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise RuntimeError("APPDATA environment variable is not set")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _logon_bat_content(python: Path, script: Path, log: Path) -> bytes:
    """`start` is idempotent (ALREADY_RUNNING when one holds the lock), so a logon that races a
    process started by hand is safe. Its output lands in `log`: a logon launch that dies
    silently is otherwise undiagnosable."""
    return (
        "@echo off\r\n"
        f'cd /d "{REPO_ROOT}"\r\n'
        f'>>"{log}" echo [%date% %time%] logon start\r\n'
        f'"{python}" "{script}" start >>"{log}" 2>&1\r\n'
        f'>>"{log}" echo [%date% %time%] start returned errorlevel %ERRORLEVEL%\r\n'
    ).encode("utf-8")


def install_logon(bat_name: str, script: Path, log: Path, target_dir: Optional[Path] = None,
                  python: Path = VENV_PYTHON) -> Tuple[int, str]:
    """Write the Startup wrapper and read it back. Distinct outcomes: INSTALLED, UPDATED,
    ALREADY_INSTALLED (exit 0) and WRITE_FAILED (exit 1). Returns the exit code and the line to print."""
    path = (target_dir if target_dir is not None else startup_dir()) / bat_name
    if not python.is_file():
        return 1, f"WRITE_FAILED: the venv interpreter is missing at {python} (create the repo .venv first)"
    data = _logon_bat_content(python, script, log)
    try:
        existing = path.read_bytes() if path.is_file() else None
        if existing == data:
            return 0, f"ALREADY_INSTALLED {path}"
        runtime_files.make_dirs(path.parent, parents=True, exist_ok=True)
        runtime_files.save_bytes(path, data)  # bytes: text mode would turn our CRLF into CRCRLF
        if path.read_bytes() != data:
            raise OSError("read-back differs from what was written")
    except OSError as exc:
        return 1, f"WRITE_FAILED: {path}: {exc}"
    return 0, f"{'UPDATED' if existing is not None else 'INSTALLED'} {path}"


def uninstall_logon(bat_name: str, target_dir: Optional[Path] = None) -> Tuple[int, str]:
    path = (target_dir if target_dir is not None else startup_dir()) / bat_name
    try:
        path.unlink()
    except FileNotFoundError:
        return 0, f"NOT_INSTALLED {path}"
    except OSError as exc:
        return 1, f"REMOVE_FAILED: {path}: {exc}"
    return 0, f"UNINSTALLED {path}"
