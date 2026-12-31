"""Clone or fast-forward every fleet repo, and keep each `.venv` in step with its requirements."""
from __future__ import annotations

import hashlib
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, List, Sequence, Tuple

import git_run
import untrack_guard
from fleet_core import runtime_files
from no_window import NO_WINDOW

from standby.config import Project, State, Step

#: Written inside the `.venv` after a good install, so a half-installed one is never taken for current.
STAMP = ".standby-requirements.sha256"
GIT_WORKERS = 6
GIT_TIMEOUT_S = 900
PIP_TIMEOUT_S = 3600

Runner = Callable[[Sequence[str], Path], Tuple[int, str]]


def run_command(argv: Sequence[str], cwd: Path) -> Tuple[int, str]:
    """(exit code, last output line) of a long tool; a tool that cannot start or finish is exit -1."""
    try:
        done = subprocess.run(list(argv), cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, timeout=PIP_TIMEOUT_S,
                              creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, str(exc)
    lines = (done.stdout + done.stderr).strip().splitlines()
    return done.returncode, lines[-1] if lines else ""


def _sync_one(project: Project, url_base: str) -> Tuple[str, str]:
    """(`cloned` | `updated` | `current` | `failed`, detail) for one repo."""
    try:
        if not project.path.exists():
            done = git_run.run_git(["clone", "--quiet", f"{url_base}/{project.name}.git", str(project.path)],
                                   timeout=GIT_TIMEOUT_S)
            return ("cloned", "") if done.returncode == 0 else ("failed", done.stderr.strip()[-200:])
        fetched = git_run.run_git(["-C", str(project.path), "fetch", "--quiet"], timeout=GIT_TIMEOUT_S)
        if fetched.returncode != 0:
            return "failed", f"fetch: {fetched.stderr.strip()[-200:]}"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "failed", str(exc)
    landed = untrack_guard.guarded_fast_forward(project.path, "@{u}")
    if not landed.ok:
        return "failed", landed.detail
    if landed.kept_aside:
        return "failed", f"files kept aside in {landed.stash}: {', '.join(landed.kept_aside)}"
    return ("current" if landed.before == landed.after else "updated"), ""


def sync_repos(projects: List[Project], url_base: str) -> Step:
    with ThreadPoolExecutor(max_workers=GIT_WORKERS) as pool:
        outcomes = list(pool.map(lambda project: _sync_one(project, url_base), projects))
    failed = [f"{p.name} ({why})" for p, (what, why) in zip(projects, outcomes) if what == "failed"]
    counts = ", ".join(f"{sum(what == kind for what, _ in outcomes)} {kind}" for kind in ("cloned", "updated", "current"))
    if failed:
        return Step("repos", State.FAIL, f"{counts}; failed: {'; '.join(failed)}")
    return Step("repos", State.PASS, counts)


def _sync_venv(project: Project, run: Runner) -> Tuple[str, str]:
    requirements = project.path / "requirements.txt"
    if not requirements.is_file():
        return "none", ""
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
    venv = project.path / ".venv"
    python = venv / "Scripts" / "python.exe"
    stamp = venv / STAMP
    if python.is_file() and stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == digest:
        return "current", ""
    if not python.is_file():
        code, last = run([sys.executable, "-m", "venv", str(venv)], project.path)
        if code != 0:
            return "failed", f"venv: {last}"
    code, last = run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(requirements)],
                     project.path)
    if code != 0:
        return "failed", f"pip: {last}"
    runtime_files.save_text(stamp, digest + "\n", encoding="utf-8")
    return "installed", ""


def sync_venvs(projects: List[Project], run: Runner = run_command) -> Step:
    """One at a time: pip shares one download cache and the machine may be a small one."""
    outcomes = [(project.name, *_sync_venv(project, run)) for project in projects if project.path.is_dir()]
    failed = [f"{name} ({why})" for name, what, why in outcomes if what == "failed"]
    counts = ", ".join(f"{sum(what == kind for _, what, _ in outcomes)} {kind}" for kind in ("installed", "current"))
    if failed:
        return Step("venvs", State.FAIL, f"{counts}; failed: {'; '.join(failed)}")
    return Step("venvs", State.PASS, counts)
