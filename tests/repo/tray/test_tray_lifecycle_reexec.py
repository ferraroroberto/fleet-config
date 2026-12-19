"""tray_lifecycle.ps1 owns a venv re-exec whose command line names no checkout (project-scaffolding#1194).

The venv launcher of a base Python before 3.14 starts the base interpreter with its own
arguments but the base exe as argv[0], so the process that listens names no checkout; only its
parent, the launcher, does. ``reexec_stub`` stands in for that launcher on any Python: run
from this checkout's ``.venv``, it starts the base interpreter with the same arguments and waits.

* the ownership rule (``Test-IsVenvReexec``) is lifted out of the script by its AST and driven
  through a table: a re-exec of this checkout's process is owned; a parent that started after
  its child (a reused PID), a child with other arguments, or a parent from no checkout is not;
* ``launch -Restart`` end to end: a fresh start, a restart over a running pair and a reclaim of
  a re-exec listener the tray match does not find all pass; a child of ours with other arguments
  still fails as not confirmed, and the failure prints the command line it judged.

Windows PowerShell 5.1 only; elsewhere the suite records a skip.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402
from tray_fixture import (  # noqa: E402
    NW,
    POWERSHELL,
    SCRIPT,
    STUB,
    blind_script,
    free_port,
    init_repo,
    kill_under,
    run_ps,
    wait_answering,
)

_h = CheckHarness()
check = _h.check

# Run as `python -m reexec_stub <port> <head> [unrelated]` from the checkout root, outside .venv,
# so no argument names the checkout. With `unrelated` the child gets one argument more: a child
# of ours that is not the launcher's re-exec.
REEXEC = '''
import os, subprocess, sys

if os.environ.get("REEXEC_STUB_CHILD") != "1":
    argv = list(sys.orig_argv[1:])
    if "unrelated" in argv:
        argv.append("--other")
    env = dict(os.environ, REEXEC_STUB_CHILD="1")
    sys.exit(subprocess.call([sys._base_executable, *argv], env=env,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
''' + STUB

RULE_HARNESS = r'''
param([string] $Script, [string] $Cases, [string] $Venv)
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Script, [ref] $null, [ref] $null)
foreach ($name in 'Get-PathPattern', 'Test-PathPattern', 'Test-UnderVenv', 'Get-RepoRoot', 'Test-IsRepoSessionHost',
                  'Test-OwnsProcess', 'Get-CommandLineArguments', 'Test-IsVenvReexec') {
    $fn = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true)
    if (-not $fn) { "missing:$name"; exit 0 }
    Invoke-Expression $fn.Extent.Text
}
$VenvDir = $Venv
$ScriptDir = Split-Path -Parent $Venv
$t0 = [datetime] '2026-01-01T00:00:00'
function ConvertTo-Record($o) {
    if (-not $o) { return $null }
    return [pscustomobject]@{ CommandLine = $o.cmd; CreationDate = $t0.AddSeconds($o.t) }
}
$out = @()
foreach ($c in (Get-Content -Raw $Cases | ConvertFrom-Json)) {
    $out += [string] (Test-IsVenvReexec -Process (ConvertTo-Record $c.child) -Parent (ConvertTo-Record $c.parent))
}
$out -join ','
'''


def rule_cases(venv: str) -> list[tuple[str, dict | None, dict | None, str]]:
    base = r"C:\Program Files\Python312\python.exe"
    ours = f'"{venv}\\Scripts\\pythonw.exe" -m app.webapp.serve --port 8448 '
    child = f'"{base}" -m app.webapp.serve --port 8448'
    return [
        ("the launcher's re-exec", {"cmd": ours, "t": 0}, {"cmd": child, "t": 1}, "True"),
        ("an unquoted base argv[0]", {"cmd": ours, "t": 0},
         {"cmd": r"C:\Py312\python.exe -m app.webapp.serve --port 8448", "t": 1}, "True"),
        ("a parent that started after its child (reused PID)", {"cmd": ours, "t": 5}, {"cmd": child, "t": 1}, "False"),
        ("a child with other arguments", {"cmd": ours, "t": 0}, {"cmd": child + " --other", "t": 1}, "False"),
        ("a parent from no checkout", {"cmd": f'"{base}" -m app.webapp.serve --port 8448', "t": 0},
         {"cmd": child, "t": 1}, "False"),
        ("no parent", None, {"cmd": child, "t": 1}, "False"),
    ]


def launch(root: Path, port: int, tray_match: str, extra: str, verify_seconds: int) -> subprocess.CompletedProcess:
    return run_ps([
        "-File", str(blind_script(root.parent)), "launch", "-AppName", "stub", "-ScriptDir", str(root),
        "-VenvDir", str(root / ".venv"), "-TrayMatch", tray_match, "-Ports", str(port),
        "-TrayLaunch", f"-m reexec_stub {port} {HEAD}{extra}",
        "-VersionUrl", f"http://127.0.0.1:{port}/api/version", "-VerifyTimeoutSeconds", str(verify_seconds), "-Restart",
    ])


def start_pair(python: Path, root: Path, port: int) -> subprocess.Popen:
    return subprocess.Popen([str(python), "-m", "reexec_stub", str(port), HEAD], cwd=root, creationflags=NW)


def stop_listener(port: int) -> None:
    """Stop the stub serving ``port``: the re-exec child names no checkout, so ``kill_under`` misses it."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/version", timeout=3) as res:
            pid = int(json.load(res)["pid"])
    except OSError:
        return
    subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=30, creationflags=NW)


def exited(proc: subprocess.Popen, seconds: float = 10) -> bool:
    try:
        proc.wait(timeout=seconds)
        return True
    except subprocess.TimeoutExpired:
        proc.kill()
        return False


def cleanup(root: Path, port: int) -> bool:
    stop_listener(port)
    kill_under(root)
    return wait_answering(port, False)


def flat(text: str) -> str:
    # PowerShell wraps a thrown message at the console width, splitting a path mid-word.
    return "".join(text.split())


if sys.platform != "win32" or not Path(POWERSHELL).exists():
    _h.skip("tray_lifecycle venv re-exec: needs Windows PowerShell 5.1")
    _h.report_and_exit("test_tray_lifecycle_reexec")

tmp = Path(tempfile.mkdtemp(prefix="trayreexec_"))
ports: list[int] = []
try:
    root = tmp / "app"
    venv = root / ".venv"

    # ---- the ownership rule, lifted out of the script by its AST -------------
    cases = rule_cases(str(venv))
    (tmp / "rule.ps1").write_text(RULE_HARNESS, encoding="utf-8")
    (tmp / "cases.json").write_text(json.dumps([{"parent": p, "child": c} for _, p, c, _ in cases]), encoding="utf-8")
    res = run_ps(["-File", str(tmp / "rule.ps1"), "-Script", str(SCRIPT), "-Cases", str(tmp / "cases.json"),
                  "-Venv", str(venv)])
    got = res.stdout.strip().split(",") if res.returncode == 0 else []
    check(len(got) == len(cases), f"rule table ran for every case (rc={res.returncode} out={res.stdout[:200]!r} "
                                  f"err={res.stderr[:200]!r})")
    for (label, _p, _c, want), have in zip(cases, got):
        check(have == want, f"Test-IsVenvReexec: {label} -> {want} (got {have})")

    # ---- launch -Restart end to end over a launcher/re-exec pair ---------------
    HEAD = init_repo(root)
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, creationflags=NW)
    (root / "reexec_stub.py").write_text(REEXEC, encoding="utf-8")
    python = venv / "Scripts" / "python.exe"

    port = free_port()
    ports.append(port)
    res = launch(root, port, r"reexec_stub", "", 30)
    out = res.stdout + res.stderr
    check(res.returncode == 0 and "no process was serving" in res.stdout,
          f"a fresh start whose listener is the base re-exec passes (rc={res.returncode} out={out[-500:]!r})")

    res = launch(root, port, r"reexec_stub", "", 30)
    out = res.stdout + res.stderr
    check(res.returncode == 0 and "from a new process" in res.stdout,
          f"a restart over a running launcher/re-exec pair passes (rc={res.returncode} out={out[-500:]!r})")
    check(cleanup(root, port), "pair case cleaned up")

    # The tray match finds nothing, so only the port reclaim can stop the old pair.
    port = free_port()
    ports.append(port)
    old = start_pair(python, root, port)
    check(wait_answering(port, True), "the old pair answers before the restart")
    res = launch(root, port, r"never-matches-a-tray", "", 30)
    out = res.stdout + res.stderr
    check(res.returncode == 0 and f"Reclaiming :{port}" in res.stdout and "from a new process" in res.stdout,
          f"a re-exec listener is reclaimed as this checkout's (rc={res.returncode} out={out[-500:]!r})")
    check(exited(old), "the reclaimed pair's launcher exited with its re-exec")
    check(cleanup(root, port), "reclaim case cleaned up")

    port = free_port()
    ports.append(port)
    res = launch(root, port, r"reexec_stub", " unrelated", 6)
    out = res.stdout + res.stderr
    check(res.returncode != 0 and "restartnotconfirmed" in flat(out) and "Commandlinejudged:" in flat(out)
          and "--other" in flat(out),
          f"a child of ours with other arguments is still not confirmed, and the failure prints its command line "
          f"(rc={res.returncode} out={out[-500:]!r})")
    check(cleanup(root, port), "unrelated case cleaned up")
finally:
    for used in ports:
        stop_listener(used)
    kill_under(tmp)
    remove_dir(tmp)

_h.report_and_exit("test_tray_lifecycle_reexec")
