"""Unit tests for skills/_lib/standby/: restore, quiet check, main-machine check, promote and the CLI's refusals.

Every path is a throwaway directory and every service answer is scripted, so no real backup, task or tray is touched.

Run: `.venv/Scripts/python.exe tests/unit/standby/test_standby.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Tuple
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from git_run import run_git  # noqa: E402
from standby import cli, config, promote, quiet, repos, restore  # noqa: E402
from standby.config import Project, State, Step  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

_h = CheckHarness()
check = _h.check
#: Runs bootstrap.ps1 with every tool replaced: nothing is installed, signed in to or cloned. The first `gh auth status`
#: writes to stderr and exits 1, as it does on a clean machine.
BOOTSTRAP_DRIVER = r"""
param([string]$Script, [string]$Scratch)
$global:calls = @(); $global:signedIn = $false; $global:Scratch = $Scratch
function global:winget { $global:calls += "winget $args"; $global:LASTEXITCODE = 0 }
function global:gh {
    $global:calls += "gh $args"
    if ("$args" -like 'auth status*' -and -not $global:signedIn) { cmd.exe /c "echo not logged in 1>&2 & exit 1" }
    else { if ("$args" -like 'auth login*') { $global:signedIn = $true }; cmd.exe /c "exit 0" }
}
function global:git {
    $global:calls += "git $args"
    New-Item -ItemType Directory -Force (Join-Path $global:Scratch 'fleet/fleet-config') | Out-Null
    cmd.exe /c "exit 0"
}
function global:py {
    $global:calls += "py $args"
    $dir = Join-Path $global:Scratch 'fleet/fleet-config/.venv/Scripts'
    New-Item -ItemType Directory -Force $dir | Out-Null
    Copy-Item "$env:WINDIR/System32/where.exe" (Join-Path $dir 'python.exe')
    cmd.exe /c "exit 0"
}
foreach ($n in 'node', 'tailscale', 'claude', 'codex', 'copilot') { Set-Item "function:global:$n" { } }
$env:FLEET_STANDBY_HOME = Join-Path $Scratch 'nohome'
try { & $Script -FleetRoot (Join-Path $Scratch 'fleet') -Owner someone *> $null } catch { }
$global:calls | ForEach-Object { "CALL $_" }
"""
NOW = datetime(2030, 1, 10, 12, 0, tzinfo=timezone.utc)
logging.disable(logging.CRITICAL)


def write_leg(root: Path, leg: str, groups: Dict[str, Dict[str, bytes]], source: Path, status: str = "ok",
              hours_old: float = 1.0) -> Path:
    """A backup leg as `hooks/backup_private.py` leaves it: `latest/<group>/<path>` and its manifest."""
    manifest: Dict[str, object] = {"leg": leg, "status": status, "source": str(source), "groups": {},
                                   "finished_at": (NOW - timedelta(hours=hours_old)).isoformat()}
    for group, files in groups.items():
        rows = []
        for rel, data in files.items():
            path = root / "latest" / group / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            rows.append({"path": rel, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
                         "mtime": path.stat().st_mtime})
        manifest["groups"][group] = {"files": rows}  # type: ignore[index]
    (root / "latest" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def commit_all(repo: Path, message: str) -> None:
    """Commit everything, past this machine's global commit hook."""
    run_git(["-C", str(repo), "add", "."], check=True)
    run_git(["-C", str(repo), "-c", f"core.hooksPath={repo / '.git' / 'no-hooks'}", "-c", "user.name=t",
             "-c", "user.email=t@example.com", "commit", "--quiet", "-m", message], check=True)


def git_repo(path: Path) -> Path:
    run_git(["init", "--quiet", "-b", "main", str(path)], check=True)
    (path / ".gitignore").write_text(".env\n", encoding="utf-8")
    (path / "tracked.txt").write_text("from git", encoding="utf-8")
    commit_all(path, "one")
    return path


def project(path: Path, **table: object) -> Project:
    return Project(path.name, path, {"cwd_prefix": path.as_posix(), **table})


def restore_checks() -> None:
    base = throwaway_dir("standby-restore-")
    app = project(git_repo(base / "root" / "app"))
    leg = write_leg(base / "leg", "repos", {
        "app": {".env": b"KEY=1", "data/a.json": b"{}", "tracked.txt": b"stale copy", "../escape.txt": b"x"},
        "not-cloned": {".env": b"KEY=2"},
    }, base)
    (app.path / "local-only.txt").write_text("mine", encoding="utf-8")

    def run(**kw: object) -> Step:
        return restore.restore_leg("repos", leg, [app], 48, user_home=base, now=NOW, **kw)  # type: ignore[arg-type]

    first = run()
    check(first.state is State.FAIL and "leaves its folder" in first.detail, f"a path outside the repo is refused: {first}")
    check(not (base / "root" / "escape.txt").exists(), "the escaping file is not written")
    check((app.path / ".env").read_bytes() == b"KEY=1", "an ignored file is restored")
    check((app.path / "tracked.txt").read_text(encoding="utf-8") == "from git", "a tracked file is left to git")
    check((app.path / "local-only.txt").exists(), "a file the snapshot does not name is kept")
    check(not (base / "root" / "not-cloned").exists(), "a group with no repo here creates no folder")

    leg = write_leg(base / "leg", "repos", {"app": {".env": b"KEY=1", "data/a.json": b"{}"}}, base)
    check(run().state is State.PASS, "a clean snapshot passes")
    check("0 files to copy, 2 already in place" in run().detail, "a second run copies nothing")

    env = app.path / ".env"
    stamp = env.stat()
    env.write_bytes(b"KEY=9")
    os.utime(env, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    check("other content" in run().detail, "same size and time but other content is caught by the sample")

    (leg / "latest" / "app" / "data" / "a.json").write_bytes(b"[]")
    (app.path / "data" / "a.json").unlink()
    bad = run()
    check(bad.state is State.FAIL and "manifest hash" in bad.detail, "a corrupt backup file is named")
    check(not (app.path / "data" / "a.json").exists(), "and is not put in place")

    env.unlink()
    for status in ("failed", "unknown"):
        write_leg(base / "leg", "repos", {"app": {".env": b"KEY=1"}}, base, status=status)
        check("not restored" in run().detail and not env.exists(), f"a snapshot that ended {status} is not restored")
    write_leg(base / "leg", "repos", {"app": {".env": b"KEY=1"}}, base, hours_old=72)
    old = run()
    check(old.state is State.FAIL and "older than" in old.detail, "a stale snapshot is restored and reported")
    check(restore.restore_leg("runtime_data", leg, [app], 48, now=NOW).state is State.FAIL, "a leg pointed at another leg's folder")
    check(restore.restore_leg("repos", base / "gone", [app], 48, now=NOW).state is State.FAIL, "an unreachable backup folder")
    with mock.patch.object(restore.shutil, "disk_usage", return_value=mock.Mock(free=1)):
        env.unlink()
        full = run()
    check("GB free" in full.detail and not env.exists(), "no room: nothing is copied")


def database_checks() -> None:
    base = throwaway_dir("standby-db-")
    source = base / "saved.sqlite3"
    with sqlite3.connect(source) as db:
        db.execute("create table t (v)")
        db.execute("insert into t values ('from the backup')")
    db.close()
    live = base / "sqlite" / "app" / "app.sqlite3"
    live.parent.mkdir(parents=True)
    live.write_bytes(b"old")
    live.with_name("app.sqlite3-wal").write_bytes(b"orphaned")
    leg = write_leg(base / "leg", "runtime-data", {"sqlite": {"app/app.sqlite3": source.read_bytes()}}, base / "sqlite")
    done = restore.restore_leg("runtime_data", leg, [], 48, now=NOW)
    check(done.state is State.PASS, f"the runtime leg restores to its recorded folder: {done}")
    check(not live.with_name("app.sqlite3-wal").exists(), "the old write-ahead log is not applied to the restored file")
    with sqlite3.connect(live) as db:
        check(db.execute("select v from t").fetchone() == ("from the backup",), "the restored database opens")
    db.close()


def repo_checks() -> None:
    base = throwaway_dir("standby-repos-")
    upstream = git_repo(base / "origin" / "app.git")
    app = project(base / "root" / "app")
    url = (base / "origin").as_posix()
    check(repos.sync_repos([app], url).detail.startswith("1 cloned"), "a missing repo is cloned")
    check("1 current" in repos.sync_repos([app], url).detail, "a second run changes nothing")
    (upstream / "new.txt").write_text("x", encoding="utf-8")
    commit_all(upstream, "two")
    check("1 updated" in repos.sync_repos([app], url).detail and (app.path / "new.txt").exists(), "new work is fast-forwarded")
    lost = repos.sync_repos([app, project(base / "root" / "nope")], url)
    check(lost.state is State.FAIL and "nope" in lost.detail, "a repo that cannot be cloned is named")

    (app.path / "requirements.txt").write_text("one", encoding="utf-8")
    calls: List[str] = []
    exits = {"pip": 1}

    def run(argv, cwd) -> Tuple[int, str]:  # type: ignore[no-untyped-def]
        calls.append(argv[2])
        if argv[2] == "venv":
            python = cwd / ".venv" / "Scripts" / "python.exe"
            python.parent.mkdir(parents=True)
            python.write_bytes(b"")
        return exits.get(argv[2], 0), "last line"

    check(repos.sync_venvs([app], run).state is State.FAIL, "a failed install fails the step")
    exits["pip"] = 0
    check(repos.sync_venvs([app], run).state is State.PASS and calls == ["venv", "pip", "pip"],
          "a half-installed .venv is installed again, not taken for current")
    repos.sync_venvs([app], run)
    check(len(calls) == 3, "unchanged requirements install nothing")
    (app.path / "requirements.txt").write_text("two", encoding="utf-8")
    repos.sync_venvs([app], run)
    check(calls[3:] == ["pip"], "changed requirements install again")


def quiet_checks() -> None:
    base = throwaway_dir("standby-quiet-")
    app = project(base / "app", webapp_port=1)
    roots = quiet.fleet_roots([app])
    in_fleet = str(base / "app" / "tray.bat")

    def task(path: str, action: str = "x.exe", state: str = "Ready") -> Dict[str, str]:
        return {"path": path, "name": "t", "action": action, "state": state}

    check(len(quiet.task_findings([task("\\AppLauncher\\"), task("\\", in_fleet)], roots)) == 2, "launcher and fleet tasks are found")
    check(not quiet.task_findings([task("\\AppLauncher\\", state="Disabled"), task(quiet.TASK_FOLDER, in_fleet),
                                   task("\\Vendor\\")], roots), "disabled, own and foreign tasks are not")

    def process(repo: str) -> Dict[str, object]:
        return {"pid": 7, "text": f"{base / repo / '.venv' / 'Scripts' / 'python.exe'} -m app"}

    check(quiet.process_findings([process("app")], roots) == ["process 7 from app"], "a repo's own Python is found")
    check(not quiet.process_findings([process("fleet-config"), {"pid": 8, "text": "C:/other/python.exe"}], roots),
          "fleet-config's venv and foreign processes are not")

    startup = base / "Startup"
    startup.mkdir()
    check(quiet.startup_findings(startup, roots) == [], "an empty Startup folder")
    (startup / "a.lnk").write_bytes(b"\x01" + in_fleet.encode("utf-16-le"))
    (startup / "b.bat").write_text(in_fleet, encoding="utf-8")
    (startup / "c.bat").write_text("C:/other/x.bat", encoding="utf-8")
    check(quiet.startup_findings(startup, roots) == ["startup entry a.lnk", "startup entry b.bat"], "shortcuts and bat files are read")

    empty = {"tasks": [], "processes": []}
    with mock.patch.object(quiet.logon_process, "startup_dir", return_value=base / "none"), \
            mock.patch.object(quiet, "port_answers", return_value=False):
        for facts, expected in ((empty, State.PASS), (None, State.UNKNOWN)):
            with mock.patch.object(quiet, "read_windows", return_value=facts):
                check(quiet.check([app]).state is expected, f"facts {facts} -> {expected}")
        with mock.patch.object(quiet, "read_windows", return_value=None), mock.patch.object(quiet, "port_answers", return_value=True):
            check(quiet.check([app]).state is State.FAIL, "an open port outranks an unread fact")


def main_machine_checks() -> None:
    cfg = config.StandbyConfig({}, ("main",), (1, 2), (("w", 3),), ("app-launcher",), 48)
    up, silent, unknown = promote.Answer.UP, promote.Answer.SILENT, promote.Answer.UNKNOWN

    def ask(main: promote.Answer, witness: promote.Answer) -> State:
        return promote.check_main(cfg, lambda host, port: witness if host == "w" else main, lambda _s: None).state

    check(ask(silent, up) is State.PASS, "silent main and a live witness: off")
    check(ask(up, up) is State.FAIL, "an answering main refuses")
    check(ask(unknown, up) is State.UNKNOWN, "a failed name lookup is not silence")
    check(ask(silent, silent) is State.UNKNOWN, "no witness: this machine may be the one cut off")
    turns = iter([silent, silent, silent, up])
    late = promote.check_main(cfg, lambda host, port: up if host == "w" else next(turns), lambda _s: None)
    check(late.state is State.FAIL, "a main that answers in a later round refuses")

    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        check(promote.probe("127.0.0.1", port) is up, "an accepted connection is up")
    check(promote.probe("127.0.0.1", port) is up, "a refused connection is up too: the machine replied")
    check(promote.probe("no-such-host.invalid", 1) is unknown, "an unknown name is unknown")
    with mock.patch.object(promote.socket, "create_connection", side_effect=TimeoutError):
        check(promote.probe("main", 1) is silent, "a timeout is silence")


def cli_checks() -> None:
    home = throwaway_dir("standby-cli-")
    passed = Step("x", State.PASS, "")
    with mock.patch.dict(os.environ, {config.HOME_ENV: str(home)}), mock.patch.object(cli, "_url_base", return_value="u"):
        with mock.patch.object(repos, "sync_repos", side_effect=ValueError) as sync, \
                mock.patch.object(promote, "go_live", side_effect=ValueError) as live:
            for command in ("drill", "bootstrap", "promote", "demote", "status", "schedule"):
                check(cli.main([command]) == cli.EXIT_REFUSED, f"{command} refuses on a machine with no standby config")
            check(cli.main(["init"]) == 0 and cli.main(["init"]) == cli.EXIT_REFUSED, "init never overwrites")
            check(cli.main(["drill"]) == cli.EXIT_REFUSED, "an unfilled template is refused")
            legs = "\n".join(f'{key} = "x"' for key in config.LEGS)
            (home / config.CONFIG_NAME).write_text(
                f'[restore]\n{legs}\n[main]\naddresses = ["m"]\nports = [1]\nwitnesses = ["w:2"]\n', encoding="utf-8")
            for state in (State.FAIL, State.UNKNOWN):
                with mock.patch.object(quiet, "check", return_value=Step("quiet", state, "")):
                    check(cli.main(["drill"]) == cli.EXIT_REFUSED, f"quiet={state}: nothing is restored")
                with mock.patch.object(promote, "check_main", return_value=Step("main", state, "")):
                    check(cli.main(["promote"]) == cli.EXIT_REFUSED, f"main off={state}: no promote")
            check(not sync.called and not live.called, "no refusal got as far as a change")

        (home / config.LIVE_NAME).write_text("{}", encoding="utf-8")
        with mock.patch.object(quiet, "check", return_value=passed), \
                mock.patch.object(repos, "sync_repos", side_effect=ValueError) as sync:
            check(cli.main(["drill"]) == cli.EXIT_REFUSED and not sync.called, "a live machine is never restored over")
            check(cli.main(["demote"]) == 0 and not (home / config.LIVE_NAME).exists(), "demote clears the mark once quiet")

        with mock.patch.object(quiet, "check", return_value=passed), mock.patch.object(repos, "sync_repos", return_value=passed), \
                mock.patch.object(repos, "sync_venvs", return_value=passed), mock.patch.object(cli, "path_problem", return_value=""), \
                mock.patch.object(restore, "restore_leg") as leg:
            for state, code in ((State.PASS, 0), (State.UNKNOWN, cli.EXIT_UNKNOWN), (State.FAIL, cli.EXIT_FAILED)):
                leg.return_value = Step("restore", state, "")
                check(cli.main(["drill"]) == code, f"a drill whose restore is {state} exits {code}")
        report = json.loads((home / config.REPORT_NAME).read_text(encoding="utf-8"))
        check([s["state"] for s in report["steps"]].count("fail") == len(config.LEGS), "the report keeps each step's own state")
        check(cli._last_drill().state is State.FAIL, "status repeats a failed drill")


def go_live_checks() -> None:
    home = throwaway_dir("standby-live-")
    cfg = config.StandbyConfig({}, ("m",), (1,), (("w", 2),), ("app-launcher",), 48)
    launcher = project(home / "app-launcher")
    marked = []

    def jobs(_path: Path) -> Step:
        marked.append((home / config.LIVE_NAME).exists())
        return Step("jobs", State.PASS, "")

    with mock.patch.object(promote, "register_jobs", side_effect=jobs), \
            mock.patch.object(promote, "start_app", return_value=Step("start", State.PASS, "")):
        check([s.state for s in promote.go_live(cfg, [launcher], home)] == [State.PASS] * 3 and marked == [True],
              "the machine is marked live before anything starts")
    (home / config.LIVE_NAME).unlink()
    check(promote.go_live(cfg, [], home)[0].state is State.FAIL and not (home / config.LIVE_NAME).exists(),
          "an unknown app name stops before the mark")


def start_app_checks() -> None:
    base = throwaway_dir("standby-start-")
    table = {"tray_cmd": "tray.bat", "webapp_port": 1, "browser_scheme": "https", "api_version_path": "/v"}
    app = project(base / "app", **table)
    app.path.mkdir()
    bat = app.path / "tray.bat"
    with mock.patch.object(promote.browser_verify, "app_reachable", return_value=True) as ready:
        bat.write_text("@echo started> ran.txt\r\n", encoding="ascii")
        check(promote.start_app(app).state is State.PASS and (app.path / "ran.txt").exists(), "the tray runs in its own folder")
        check(ready.call_args.args == ("https://127.0.0.1:1/v",), "and its own address is asked")
        bat.write_text("@exit /b 3\r\n", encoding="ascii")
        check("exited 3" in promote.start_app(app).detail, "a tray that fails to start is reported")
        check(promote.start_app(project(base / "app")).state is State.FAIL, "an app with no tray settings is reported")
        ready.return_value = False
        bat.write_text("@exit /b 0\r\n", encoding="ascii")
        with mock.patch.object(promote, "READY_POLL_S", 0.2):
            check("did not answer" in promote.start_app(app, timeout=1).detail, "a tray whose app never answers is not a pass")


def bootstrap_checks() -> None:
    base = throwaway_dir("standby-bootstrap-")
    driver = base / "driver.ps1"
    driver.write_text(BOOTSTRAP_DRIVER, encoding="ascii")
    argv = [quiet.POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(driver),
            "-Script", str(REPO / "scripts" / "standby" / "bootstrap.ps1"), "-Scratch", str(base)]
    done = subprocess.run(argv, capture_output=True, text=True, encoding="oem", errors="replace", timeout=60,
                          stdin=subprocess.DEVNULL, creationflags=quiet.NO_WINDOW)
    calls = [line.removeprefix("CALL ") for line in done.stdout.splitlines() if line.startswith("CALL ")]
    check([" ".join(call.split()[:2]) for call in calls] == ["gh auth", "gh auth", "gh auth", "git clone", "py -3"],
          f"a signed-out machine is signed in, then fleet-config is cloned and gets its .venv: {calls}")
    check(not any(call.startswith("winget") for call in calls), "a tool that is already here is not installed again")


def config_checks() -> None:
    base = throwaway_dir("standby-config-")
    here = base / "root" / "app"
    here.mkdir(parents=True)
    check(config.path_problem([project(here)]) == "", "the same path is fine")
    moved = Project("app", here, {"cwd_prefix": (base / "elsewhere" / "app").as_posix()})
    check("does not lead to" in config.path_problem([moved]), "a different fleet path is reported")
    listed = config.load_projects(base, REPO)
    check(any(p.name == "app-launcher" and 8445 in p.ports for p in listed), "the fleet list is read from projects.toml")


for part in (restore_checks, database_checks, repo_checks, quiet_checks, main_machine_checks, cli_checks, go_live_checks, start_app_checks,
             bootstrap_checks, config_checks):
    part()
_h.report_and_exit("test_standby")
