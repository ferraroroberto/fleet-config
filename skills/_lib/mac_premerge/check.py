"""`/issue-finish`'s pre-merge Mac WebKit check: decide whether it applies, then run it.

Windows WebKit passes tests the Mac's WebKit fails, so a branch whose `/e2e`
routing runs browser tests in a Mac nightly adopter runs those tests on the Mac
before it merges. The check itself is project-scaffolding's
``scripts/ci/mac_premerge.py``; this decides the two conditions and passes the
routed tests, so neither is re-derived by eye.

    mac_premerge/check.py [<repo-root>] [--branch <pushed branch>] [--scaffold <path>]

The last stdout line is the verdict, the only line fit for public text:

* ``MAC_PREMERGE=pass ...`` (exit 0): proceed; ``flaky=N`` is reported.
* ``MAC_PREMERGE=fail ...`` (exit 1): blocks the merge like a red gate.
* ``MAC_PREMERGE=unknown reason=...`` (exit 3): does not block; recorded, never
  a pass.
* ``MAC_PREMERGE=not-applicable reason=...`` (exit 0): not an adopter, or the
  routing runs no browser tests. Nothing was checked.

The Mac's SSH destination is ``MAC_PREMERGE_HOST``, machine-local. A missing one
is the scaffold script's ``unknown``, never a skip.

stdlib only.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import e2e_route  # noqa: E402
from fleet_core import fleet_toml  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from git_run import current_branch, run_git  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402

HOST_ENV = "MAC_PREMERGE_HOST"
SCRIPT_REL = Path("scripts/ci/mac_premerge.py")
# Above the scaffold script's worst case (tests 600 s, cold venv install 900 s,
# busy-Mac wait 900 s, SSH setup 300 s, up to 256 s sending a private bundle),
# so its verdict is what ends a slow run, not this timeout.
RUN_TIMEOUT_SECONDS = 3100
EXITS = {"pass": 0, "fail": 1, "unknown": 3}
_VERDICT = re.compile(r"^MAC_PREMERGE=(pass|fail|unknown)\b.*$")
_REPO_URL = re.compile(r"[/:]([A-Za-z0-9._-]+?)(?:\.git)?/?$")

Runner = Callable[[List[str], Dict[str, str]], Tuple[Optional[int], str]]


def adopter(repo: Path) -> Tuple[str, str]:
    """``(yes|no|unknown, reason)``: does ``.fleet.toml`` put this repo's e2e on the Mac nightly?"""
    data, error = fleet_toml.load_checked(repo)
    if error:
        return "unknown", ".fleet.toml could not be read"
    ci = fleet_toml.table(data or {}, "ci") or {}
    nightly = ci.get("nightly")
    if not isinstance(nightly, dict):
        return "no", "no [ci.nightly] table"
    if "skip_reason" in nightly:
        return "no", "[ci.nightly] opts out of the Mac"
    if not nightly.get("e2e"):
        return "no", "[ci.nightly] declares no e2e leg"
    return "yes", ""


def routed_tests(route_lines: List[str]) -> Tuple[Optional[List[str]], str]:
    """``(tests, tier)`` from `e2e_route.py route` output; ``None`` tests = no browser run.

    An empty list is the whole suite. Anything the routing could not settle
    (no classifier, an error) is the whole suite too: uncertainty never narrows.
    """
    kv = dict(line.split("=", 1) for line in route_lines if "=" in line)
    tier = kv.get("E2E_TIER", "")
    if tier in ("skip", "static"):
        return None, tier
    if tier == "surface":
        return kv.get("E2E_PYTEST_TARGET", "").split(), tier
    return [], "full"


def _git_value(repo: Path, args: List[str]) -> Optional[str]:
    try:
        res = run_git(["-C", str(repo), *args], timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return (res.stdout.strip() or None) if res.returncode == 0 else None


def mac_host() -> Optional[str]:
    """``MAC_PREMERGE_HOST`` from this process, else from the user's Windows environment.

    A session started before the variable was set never inherits it, so the
    stored value is read directly.
    """
    value = os.environ.get(HOST_ENV)
    if value or sys.platform != "win32":
        return value or None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            stored, _kind = winreg.QueryValueEx(key, HOST_ENV)
    except OSError:
        return None
    return str(stored) or None


def native_ssh_first(env: Dict[str, str]) -> Dict[str, str]:
    """``env`` with Windows' own OpenSSH ahead on PATH.

    Git Bash puts its MSYS ``ssh`` first, which drops the empty arguments a
    whole-suite run sends, and the Mac script then ends without a verdict.
    """
    system = env.get("SystemRoot") or env.get("SYSTEMROOT")
    if system:
        folder = Path(system) / "System32" / "OpenSSH"
        if (folder / "ssh.exe").is_file():
            key = next((k for k in env if k.upper() == "PATH"), "PATH")
            env = {**env, key: f"{folder}{os.pathsep}{env.get(key, '')}"}
    return env


def _route(repo: Path) -> List[str]:
    """The routing lines for the branch diff, from the same helper `/e2e` uses."""
    argv = [sys.executable, str(Path(e2e_route.__file__)), "route", str(repo)]
    try:
        res = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=180, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return res.stdout.splitlines()


def _stderr_fd() -> Optional[int]:
    """This process's stderr descriptor; ``None`` when it is not a real file."""
    try:
        return sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        return None


def _run(argv: List[str], env: Dict[str, str]) -> Tuple[Optional[int], str]:
    """``(exit code, stdout)``; stderr (the Mac's log) passes through. ``None`` when it did not finish."""
    try:
        res = subprocess.run(argv, stdout=subprocess.PIPE, stderr=_stderr_fd(), env=env, text=True,
                             encoding="utf-8", errors="replace", timeout=RUN_TIMEOUT_SECONDS,
                             creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return res.returncode, res.stdout


def check(
    repo: Path, branch: Optional[str], scaffold: Path, *,
    route: Callable[[Path], List[str]] = _route, run: Runner = _run,
    host: Callable[[], Optional[str]] = mac_host,
    git: Callable[[Path, List[str]], Optional[str]] = _git_value,
    branch_of: Callable[[Path], Optional[str]] = current_branch,
) -> Tuple[int, str]:
    """``(exit code, verdict line)`` for the pre-merge check of ``repo``'s pushed ``branch``."""
    def unknown(reason: str) -> Tuple[int, str]:
        return EXITS["unknown"], f"MAC_PREMERGE=unknown reason={reason}"

    adopts, why = adopter(repo)
    if adopts == "unknown":
        return unknown(why)
    if adopts == "no":
        return 0, f"MAC_PREMERGE=not-applicable reason={why}"
    tests, tier = routed_tests(route(repo))
    if tests is None:
        return 0, f"MAC_PREMERGE=not-applicable reason=e2e routed {tier}"

    url = git(repo, ["remote", "get-url", "origin"])
    name = _REPO_URL.search(url) if url else None
    if not name:
        return unknown("could not tell the repo name from origin")
    branch = branch or branch_of(repo)
    if not branch:
        return unknown("no branch checked out (pass --branch)")
    script = scaffold / SCRIPT_REL
    if not script.is_file():
        return unknown("the scaffold checkout has no mac_premerge.py")

    argv = [sys.executable, str(script), "--repo", name.group(1), "--branch", branch]
    for test in tests:
        argv += ["--test", test]
    env = native_ssh_first(dict(os.environ))
    destination = host()
    if destination:
        env[HOST_ENV] = destination
    code, output = run(argv, env)
    if code is None:
        return unknown("the check did not run to its end")
    for line in reversed(output.splitlines()):
        found = _VERDICT.match(line.strip())
        if not found:
            continue
        word = found.group(1)
        # A verdict its own exit code contradicts is not trusted as a pass.
        if word == "pass" and code != 0:
            return unknown(f"a pass line with exit {code}")
        return EXITS[word], found.group(0)
    return unknown(f"the check printed no verdict (exit {code})")


def main(argv: Optional[List[str]] = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Pre-merge Mac WebKit check for /issue-finish.")
    parser.add_argument("repo", type=Path, nargs="?", default=Path.cwd())
    parser.add_argument("--branch", help="the pushed branch to test; default: the checked-out one")
    parser.add_argument("--scaffold", type=Path, default=e2e_route.DEFAULT_SCAFFOLD)
    args = parser.parse_args(argv)
    code, line = check(args.repo.resolve(), args.branch, args.scaffold)
    sys.stderr.flush()
    print(line, flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
