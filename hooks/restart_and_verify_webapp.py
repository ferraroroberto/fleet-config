"""Project-aware: kill the webapp PID, bring the webapp back, verify the new build.

Looks up the project from the current working directory (matched against
`projects.toml`), kills only the app's own listener on that project's
`webapp_port` (a wildcard or loopback bind; a proxy publishing the same port
number elsewhere is left alone), brings the webapp back from the checkout's
real path, then polls `<api_version_path>` until `git_sha` matches
`git rev-parse HEAD`. Reports the new `asset_hash`.

`never_kill_ports` is not consulted: it guards against another session's
port-scoped kill, so a project whose own `webapp_port` is listed there
(local-llm-hub, :8000) is still restarted.

Two restart strategies, chosen per project:

* **`restart_cmd` (tray-owned apps).** The restart the repo itself documents
  (its restart check, or `tray.bat --restart`), so the app comes back with its
  saved settings and listens where the tray and its launcher put it. A recipe
  that builds the app's manager with no configuration does not: the defaults
  can move it to loopback over plain HTTP. A just-killed port can linger in
  `TIME_WAIT` and make the respawn race-fail to bind, so the respawn is retried
  with a settle between attempts.

* **`tray_cmd` (everything else, e.g. local-llm-hub).** Relaunch the tray and
  wait for the port. Unchanged default.

The scheme that answers and the addresses the app listens on are read before
the restart and again after it: a matching build on another scheme or address
is not live for whoever used the old one.

Replaces the manual ritual from `feedback_restart_webapp_after_changes.md`.

Usage (called by the /restart-webapp slash command, but runnable directly).
Invoke the resolved Python path directly — a bare ``py``/``python`` is not
reliably on ``PATH`` on this machine (see ``_lib.find_python_executable``):

    E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/hooks/restart_and_verify_webapp.py [--cwd <path>]

Exit codes:
    0 on success — the live build's `git_sha` was read and matches HEAD
    1 if the project isn't in projects.toml or has no webapp_port
    2 on kill / restart failure, or the live build never converged to HEAD
    3 the webapp is up but its build identity is **unconfirmed** — HEAD could
      not be read, or `<api_version_path>` reported no `git_sha`. Distinct from
      both 0 and 2 on purpose: a check that could not establish the fact must
      say so rather than fold into the passing state. Also when the app was
      listening before and its scheme could not be read on both sides.
    4 the app came back on another scheme or listening address
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import NamedTuple, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib  # noqa: E402

KILL_TIMEOUT_S       = 8
START_TIMEOUT_S      = 25
VERIFY_TIMEOUT_S     = 25
POLL_INTERVAL_S      = 0.5

# A force-killed listening socket lingers in TIME_WAIT; a fresh uvicorn can lose
# the bind race and exit before binding. Settle, and retry the respawn.
TIME_WAIT_SETTLE_S   = 3
RESTART_ATTEMPTS     = 3
# A recipe may be a full `tray.bat --restart`: stop the tray, start it, verify.
RESTART_CMD_TIMEOUT_S = 180
PER_ATTEMPT_WAIT_S   = 4
# The app binds a wildcard or loopback address. A proxy publishing the same port
# number on another address (Tailscale serve) is not the app.
# security-exempt: addresses matched against netstat listener rows; nothing binds here
APP_ADDRESSES        = ("0.0.0.0", "127.0.0.1", "::", "::1")


def _run_ps(
    command: str,
    *,
    cwd: Optional[Path] = None,
    timeout: Optional[int] = 15,
    env: Optional[dict] = None,
) -> subprocess.CompletedProcess:
    """Run a PowerShell one-liner via the absolute Windows PowerShell 5.1 path.

    Resolution is `_lib.powershell_exe()`: this used to
    hardcode the literal with no existence check, so a machine without Windows
    PowerShell 5.1 hard-failed `/restart-webapp` where the sibling copy in
    `context_filter_cli` degraded through `shutil.which`.
    """
    return subprocess.run(
        [_lib.powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        cwd=str(cwd) if cwd else None,
        env=env,
        creationflags=_lib.NO_WINDOW,
    )


def _first_line(text: Optional[str]) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _listeners(port: int) -> list[tuple[str, int]]:
    """`(address, pid)` for each of the app's own listeners on `port` (`APP_ADDRESSES`)."""
    res = _run_ps(
        "Get-NetTCPConnection -LocalPort " + str(port) + " -State Listen -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.LocalAddress) $($_.OwningProcess)\" }"
    )
    rows = []
    for line in (res.stdout or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] in APP_ADDRESSES and parts[1].isdigit():
            rows.append((parts[0], int(parts[1])))
    return rows


def _pid_on_port(port: int) -> Optional[int]:
    """The PID of the app's own listener on `port`, else None."""
    rows = _listeners(port)
    return rows[0][1] if rows else None


def _kill_pid(pid: int) -> None:
    _run_ps("Stop-Process -Id " + str(pid) + " -Force")


def _wait_port_free(port: int, deadline: float) -> bool:
    while time.time() < deadline:
        if _pid_on_port(port) is None:
            return True
        time.sleep(POLL_INTERVAL_S)
    return False


def _wait_port_listening(port: int, deadline: float) -> bool:
    while time.time() < deadline:
        if _pid_on_port(port) is not None:
            return True
        time.sleep(POLL_INTERVAL_S)
    return False


def _git_head(cwd: Path) -> Optional[str]:
    """HEAD sha for the checkout at ``cwd``, or None when it can't be read.

    Via :func:`_lib.run_git` so this inherits
    ``GIT_OPTIONAL_LOCKS=0`` like every other git read in the tree — a raw
    ``subprocess.run(["git", …])`` here would quietly opt back out of the
    stranded-``index.lock`` fix.
    """
    try:
        res = _lib.run_git(["-C", str(cwd), "rev-parse", "HEAD"], timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if res.returncode != 0:
        return None
    return (res.stdout or "").strip() or None


def sha_matches(expected: str, got: str) -> bool:
    """True only when **both** shas are non-empty and one prefixes the other.

    The emptiness guard is the whole point: the predicate
    must not be a bare `got.startswith(expected[:7]) or expected.startswith(
    got[:7])`, and `"anything".startswith("")` is unconditionally True — so a
    `/api/version` payload with no `git_sha` (missing key, `null`, `""`) would be
    reported as `OK  git_sha= (matches HEAD)`. A restart that proved nothing
    about which build is live must never read as a verified match.
    """
    if not expected or not got:
        return False
    return got.startswith(expected[:7]) or expected.startswith(got[:7])


# security-exempt: used only for https://127.0.0.1 probes; fleet apps serve loopback with a self-signed certificate
_INSECURE_CTX = ssl._create_unverified_context()


def _fetch_version(port: int, path: str, timeout: float = 2.0) -> Optional[dict]:
    # Most fleet apps serve HTTPS with a self-signed cert on the same port,
    # but a few (e.g. local-llm-hub) serve plain HTTP. Try HTTPS first, then HTTP.
    for scheme in ("https", "http"):
        url = scheme + "://127.0.0.1:" + str(port) + path
        try:
            ctx = _INSECURE_CTX if scheme == "https" else None
            # security-exempt: URL built here from a fixed 127.0.0.1 host and a port the repo's own recipe names
            with urllib.request.urlopen(url, timeout=timeout, context=ctx) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, ConnectionError, OSError):
            continue
    return None


def _scheme_of(port: int, path: str, timeout: float = 2.0) -> Optional[str]:
    """The scheme that answers HTTP on the loopback port, None when neither does.

    An error status is still an answer: the scheme is what is asked, not the page.
    """
    for scheme in ("https", "http"):
        url = scheme + "://127.0.0.1:" + str(port) + path
        try:
            ctx = _INSECURE_CTX if scheme == "https" else None
            # security-exempt: URL built here from a fixed 127.0.0.1 host and a port the repo's own recipe names
            with urllib.request.urlopen(url, timeout=timeout, context=ctx):
                return scheme
        except urllib.error.HTTPError:
            return scheme
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            continue
    return None


class Listening(NamedTuple):
    addresses: tuple[str, ...]
    scheme: Optional[str]


def _observe(port: int, path: str) -> Optional[Listening]:
    """How the app listens on `port` right now; None when nothing of it does."""
    addresses = tuple(sorted({address for address, _pid in _listeners(port)}))
    return Listening(addresses, _scheme_of(port, path)) if addresses else None


def _describe(state: Listening) -> str:
    return (state.scheme or "unknown scheme") + " on " + ", ".join(state.addresses)


def _compare_listening(before: Optional[Listening], port: int, path: str, code: int) -> int:
    """`code` from the build check, or 4 / 3 when the app no longer listens the way it did.

    Nothing was listening before -> nothing to compare. The line goes to stdout
    and is printed last, which is what `primaries.py` quotes.
    """
    if before is None:
        return code
    after = _observe(port, path)
    if after is None or before.scheme is None or after.scheme is None:
        print(
            "[restart-webapp] UNCONFIRMED: could not compare how the app listens on :" + str(port)
            + " (before: " + _describe(before) + "; after: "
            + (_describe(after) if after else "nothing listening") + ")"
        )
        return code or 3
    if after == before:
        return code
    print(
        "[restart-webapp] CHANGED: the app on :" + str(port) + " answered " + _describe(before)
        + " before the restart and " + _describe(after) + " after it"
    )
    return code if code == 2 else 4


def _start_tray(tray_cmd: str, cwd: Path) -> None:
    # Use cmd /c start so the tray runs detached; we don't want to block on it.
    # Quote the tray_cmd for safety; assume it's a relative bat path.
    subprocess.Popen(
        ["cmd", "/c", "start", "", tray_cmd],
        cwd=str(cwd),
        # NEW_PROCESS_GROUP so the tray survives this hook's own console going
        # away; NO_WINDOW so a console-less parent doesn't flash one.
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | _lib.NO_WINDOW,
    )


def _restart_via_cmd(restart_cmd: str, cwd: Path, port: int) -> bool:
    """Run the project's `restart_cmd` until the port is listening. What it
    starts is detached and survives this call. Retried because a just-killed port can linger in
    TIME_WAIT and make the first bind race-fail; never after a timeout, where a
    second run of a tray restart would stop what the first one is starting.
    Returns True once listening.
    """
    # Force UTF-8 so a manager traceback (its messages carry emoji) can't itself
    # die with UnicodeEncodeError under captured stdout (the Windows gotcha).
    env = {**os.environ, "PYTHONUTF8": "1"}
    timed_out = False
    for attempt in range(1, RESTART_ATTEMPTS + 1):
        print(f"[restart-webapp] respawn attempt {attempt}/{RESTART_ATTEMPTS}: {restart_cmd} (cwd={cwd})")
        try:
            res = _run_ps(restart_cmd, cwd=cwd, timeout=RESTART_CMD_TIMEOUT_S, env=env)
            if res.returncode != 0:
                reason = _first_line(res.stderr) or _first_line(res.stdout) or f"exit {res.returncode}"
                print(f"[restart-webapp]   respawn reported: {reason}")
        except subprocess.TimeoutExpired:
            timed_out = True
            print(f"[restart-webapp]   respawn timed out after {RESTART_CMD_TIMEOUT_S}s; not running it again")

        if _wait_port_listening(port, time.time() + PER_ATTEMPT_WAIT_S):
            return True
        if timed_out:
            break
        if attempt < RESTART_ATTEMPTS:
            print(f"[restart-webapp]   :{port} still down — settling {TIME_WAIT_SETTLE_S}s for TIME_WAIT, then retrying")
            time.sleep(TIME_WAIT_SETTLE_S)
    return False


def recovery_hint(name: str, port: int, root: Path, restart_cmd: Optional[str], tray_cmd: Optional[str]) -> str:
    """Actionable manual-recovery text shown when the webapp can't be revived —
    so the user isn't left with a bare `nothing listening on :<port>`."""
    lines = [
        f"[restart-webapp] Could not bring {name} back on :{port} automatically.",
        f"[restart-webapp] Manual recovery (run in {root}):",
    ]
    n = 1
    if restart_cmd:
        lines.append(f"[restart-webapp]   {n}) The repo's restart recipe:")
        lines.append(f"[restart-webapp]        {restart_cmd}")
        n += 1
    if tray_cmd:
        lines.append(f"[restart-webapp]   {n}) Full tray restart:")
        lines.append(f"[restart-webapp]        .\\{tray_cmd} --restart")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Restart and verify a project's webapp.")
    parser.add_argument("--cwd", help="Override the working directory (defaults to $PWD).")
    args = parser.parse_args()

    cwd = Path(args.cwd) if args.cwd else Path(os.getcwd())

    project = _lib.detect_project(cwd)
    if project is None:
        print(
            "No project matches cwd=" + str(cwd) + " in projects.toml. "
            "Add a [project] table with cwd_prefix to register it.",
            file=sys.stderr,
        )
        return 1
    if project.webapp_port is None:
        print(
            "Project " + project.name + " has no webapp_port in projects.toml.",
            file=sys.stderr,
        )
        return 1
    if not project.tray_cmd:
        print(
            "Project " + project.name + " has no tray_cmd in projects.toml.",
            file=sys.stderr,
        )
        return 1

    port      = project.webapp_port
    api_path  = project.api_version_path or "/api/version"
    # The real checkout, not a junction spelling of it: a tray started from there
    # is not recognised through the alias, so a restart would leave it running.
    project_root = Path(os.path.realpath(project.cwd_prefix))
    restart_cmd = project.restart_cmd

    print(f"[restart-webapp] project={project.name} port={port} root={project_root}")

    before = _observe(port, api_path)

    # 1) Kill the running PID, if any. We only ever target this project's own
    #    webapp_port — the tray and the :8446 session-host are never touched.
    pid = _pid_on_port(port)
    if pid is None:
        print(f"[restart-webapp] no PID listening on :{port} — will just (re)start it")
    else:
        print(f"[restart-webapp] killing PID {pid} on :{port}")
        _kill_pid(pid)
        if not _wait_port_free(port, time.time() + KILL_TIMEOUT_S):
            print(f"[restart-webapp] ERROR: port :{port} still occupied after {KILL_TIMEOUT_S}s", file=sys.stderr)
            return 2
        # The closed socket lingers in TIME_WAIT; give the OS a beat to release
        # it so the respawn below can rebind instead of losing the race.
        time.sleep(TIME_WAIT_SETTLE_S)

    # 2) Bring the webapp back — respawn-through-manager for tray-owned apps,
    #    else relaunch the tray.
    if restart_cmd:
        came_up = _restart_via_cmd(restart_cmd, project_root, port)
    else:
        print(f"[restart-webapp] launching {project.tray_cmd} (cwd={project_root})")
        try:
            _start_tray(project.tray_cmd, project_root)
        except OSError as exc:
            print(f"[restart-webapp] ERROR: failed to launch tray: {exc}", file=sys.stderr)
            return 2
        came_up = _wait_port_listening(port, time.time() + START_TIMEOUT_S)

    # 3) Confirm something is listening; otherwise hand back an actionable hint.
    if not came_up:
        print(f"[restart-webapp] ERROR: nothing listening on :{port}", file=sys.stderr)
        print(recovery_hint(project.name, port, project_root, restart_cmd, project.tray_cmd), file=sys.stderr)
        return 2

    return _compare_listening(before, port, api_path, _verify_build(port, api_path, project_root))


def _verify_build(port: int, api_path: str, project_root: Path) -> int:
    """0 when the live build is HEAD, 3 when it cannot be identified, 2 when it never converged."""
    # 4) Verify the new build via /api/version. Three outcomes, never two:
    #    matched (0), answered-but-unidentifiable (3), never converged (2).
    expected_sha = _git_head(project_root)
    if expected_sha is None:
        print(
            "[restart-webapp] UNCONFIRMED: could not read HEAD in " + str(project_root)
            + " — the webapp is listening on :" + str(port) + ", but there is nothing to "
            "compare the live build against. Build identity NOT verified.",
            file=sys.stderr,
        )
        return 3

    deadline = time.time() + VERIFY_TIMEOUT_S
    last_payload: Optional[dict] = None
    while time.time() < deadline:
        payload = _fetch_version(port, api_path)
        if payload is not None:
            last_payload = payload
            got_sha = str(payload.get("git_sha") or "")
            if sha_matches(expected_sha, got_sha):
                print(
                    "[restart-webapp] OK  git_sha=" + got_sha[:7] + " (matches HEAD)"
                    + "  asset_hash=" + str(payload.get("asset_hash") or "?")
                )
                return 0
        time.sleep(POLL_INTERVAL_S)

    # The endpoint answered but never named a build: `unknown`, not success and
    # not a mismatch — the caller must be able to tell those apart.
    if last_payload is not None and not str(last_payload.get("git_sha") or ""):
        print(
            "[restart-webapp] UNCONFIRMED: " + api_path + " reported no git_sha within "
            + str(VERIFY_TIMEOUT_S) + "s — the webapp is listening on :" + str(port)
            + ", but which build is live could not be established. Have it expose "
            "`git_sha` in its version payload. last payload: " + json.dumps(last_payload),
            file=sys.stderr,
        )
        return 3

    print(
        "[restart-webapp] ERROR: " + api_path + " did not converge to HEAD within "
        + str(VERIFY_TIMEOUT_S) + "s. last payload: " + json.dumps(last_payload),
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
