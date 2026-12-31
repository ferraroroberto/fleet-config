"""`standby` command line: bootstrap, drill, status, promote, demote and the drill's own schedule.

    cli.py init                 write the config template (never over an existing file)
    cli.py bootstrap            repos, venvs, restore, install.ps1, then prove nothing is running
    cli.py drill                the same refresh without the installer; the weekly task runs it
    cli.py status               is this machine quiet, and how did the last drill end
    cli.py schedule             register the weekly drill in Task Scheduler
    cli.py promote [--dry-run]  go live; refuses while the main machine answers
    cli.py demote               back to standby, once nothing is running

One line per step: `<state> <step>: <detail>`. Exit 0 every step passed, 1 a step failed,
2 refused before anything changed, 3 a fact could not be established.
Playbook: `docs/operations/standby-machine.md`.
"""
from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Sequence

_LIB = Path(__file__).resolve().parent.parent
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))
import git_run  # noqa: E402
from fleet_core import runtime_files  # noqa: E402
from fleet_core.fleet_dirs import fleet_root  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402

from standby import promote, quiet, repos, restore  # noqa: E402
from standby.config import (  # noqa: E402
    CONFIG_NAME,
    LEGS,
    LIVE_NAME,
    REPO_ROOT,
    REPORT_NAME,
    ConfigError,
    State,
    Step,
    load,
    load_projects,
    path_problem,
    standby_home,
)

log = logging.getLogger("standby")

EXIT_OK, EXIT_FAILED, EXIT_REFUSED, EXIT_UNKNOWN = 0, 1, 2, 3
TASK_NAME = quiet.TASK_FOLDER + "weekly-drill"
TEMPLATE = Path(__file__).with_name("config.sample.toml")
_ICONS = {State.PASS: "✅", State.FAIL: "❌", State.UNKNOWN: "⚠️", State.SKIPPED: "ℹ️"}


def _say(step: Step) -> Step:
    log.info("%s %s %s: %s", _ICONS[step.state], step.state.value, step.name, step.detail)
    return step


def exit_code(steps: Sequence[Step]) -> int:
    states = {step.state for step in steps}
    if State.FAIL in states:
        return EXIT_FAILED
    return EXIT_UNKNOWN if State.UNKNOWN in states else EXIT_OK


def _refuse(reason: str) -> int:
    log.error("❌ refused: %s", reason)
    return EXIT_REFUSED


def _is_live() -> bool:
    return (standby_home() / LIVE_NAME).exists()


def _url_base() -> str:
    slug = git_run.origin_slug(REPO_ROOT)
    if not slug:
        raise ConfigError("this checkout's origin is not a GitHub repo, so the others cannot be cloned")
    return f"https://github.com/{slug.split('/')[0]}"


def _install() -> Step:
    code, last = repos.run_command([quiet.POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                    str(REPO_ROOT / "install.ps1")], REPO_ROOT)
    return Step("install.ps1", State.PASS if code == 0 else State.FAIL, last or f"exit {code}")


def refresh(with_install: bool) -> int:
    """The shared body of `bootstrap` and `drill`."""
    cfg = load()
    if _is_live():
        return _refuse("this machine is live; a restore would overwrite its current state")
    root = fleet_root()
    projects = load_projects(root)
    before = quiet.check(projects)
    if before.state is not State.PASS:
        _say(before)
        return _refuse("fleet services may be running here, and a restore would overwrite their live files")

    steps = [_say(repos.sync_repos(projects, _url_base()))]
    projects = load_projects(root)
    problem = path_problem(projects)
    steps.append(_say(Step("paths", State.FAIL if problem else State.PASS, problem or "same fleet path as the main machine")))
    steps.append(_say(repos.sync_venvs(projects)))
    for leg in LEGS:
        steps.append(_say(restore.restore_leg(leg, cfg.legs[leg], projects, cfg.max_age_hours)))
    if with_install:
        steps.append(_say(_install()))
    steps.append(_say(quiet.check(load_projects(root))))

    code = exit_code(steps)
    report = {"finished_at": datetime.now(timezone.utc).isoformat(), "exit": code,
              "steps": [{"name": s.name, "state": s.state.value, "detail": s.detail} for s in steps]}
    home = standby_home()
    runtime_files.make_dirs(home, parents=True, exist_ok=True)
    runtime_files.save_text(home / REPORT_NAME, json.dumps(report, indent=2), encoding="utf-8")
    log.info("exit %d, report in %s", code, home / REPORT_NAME)
    return code


def _last_drill() -> Step:
    try:
        report = json.loads((standby_home() / REPORT_NAME).read_text(encoding="utf-8"))
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(report["finished_at"])).days
        bad = [s["name"] for s in report["steps"] if s["state"] != State.PASS.value]
    except FileNotFoundError:
        return Step("last drill", State.UNKNOWN, "never run here")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return Step("last drill", State.UNKNOWN, f"its report cannot be read: {exc!r}")
    if bad:
        return Step("last drill", State.FAIL, f"{age} days ago, not passed: {', '.join(bad)}")
    return Step("last drill", State.PASS if age <= 8 else State.FAIL, f"passed, {age} days ago")


def status() -> int:
    load()
    log.info("role: %s", "live" if _is_live() else "standby")
    return exit_code([_say(quiet.check(load_projects(fleet_root()))), _say(_last_drill())])


def go_live(dry_run: bool) -> int:
    cfg = load()
    projects = load_projects(fleet_root())
    # A failed drill is shown and does not stop a promote: after a loss, last week's state is what there is.
    _say(_last_drill())
    main = _say(promote.check_main(cfg))
    if dry_run:
        launcher = next((p.path for p in projects if p.name == "app-launcher"), fleet_root() / "app-launcher")
        return exit_code([main, _say(promote.register_jobs(launcher, dry_run=True))])
    if main.state is not State.PASS:
        return _refuse("the main machine is not shown to be off")
    return exit_code([_say(step) for step in promote.go_live(cfg, projects, standby_home())])


def demote() -> int:
    load()
    if not _is_live():
        return _refuse("this machine is already a standby")
    step = _say(quiet.check(load_projects(fleet_root())))
    if step.state is not State.PASS:
        return _refuse("stop what is listed above first")
    (standby_home() / LIVE_NAME).unlink()
    log.info("✅ this machine is a standby again")
    return EXIT_OK


def init() -> int:
    target = standby_home() / CONFIG_NAME
    if target.exists():
        return _refuse(f"{target} already exists")
    runtime_files.make_dirs(target.parent, parents=True, exist_ok=True)
    runtime_files.save_text(target, TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    log.info("✅ wrote %s; fill in every <value>", target)
    return EXIT_OK


def schedule(day: str, at: str) -> int:
    load()
    python = Path(sys.executable).with_name("pythonw.exe")
    command = f'"{python}" "{Path(__file__).resolve()}" drill --log'
    done = subprocess.run(["schtasks", "/Create", "/F", "/TN", TASK_NAME, "/SC", "WEEKLY", "/D", day, "/ST", at, "/TR", command],
                          capture_output=True, text=True, encoding="oem", errors="replace", creationflags=NO_WINDOW,
                          stdin=subprocess.DEVNULL, timeout=60)
    detail = (done.stdout + done.stderr).strip()
    return exit_code([_say(Step("schedule", State.PASS if done.returncode == 0 else State.FAIL, detail))])


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="The warm-standby machine: bootstrap, drill, promote.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "bootstrap", "status", "demote"):
        commands.add_parser(name)
    commands.add_parser("drill").add_argument("--log", action="store_true", help="write to drill.log, for the scheduled run")
    commands.add_parser("promote").add_argument("--dry-run", action="store_true", help="check only; change nothing")
    timing = commands.add_parser("schedule")
    timing.add_argument("--day", default="SUN")
    timing.add_argument("--at", default="12:00", help="HH:MM, away from the main machine's backup run")
    args = parser.parse_args(argv)
    try:
        if getattr(args, "log", False):
            home = runtime_files.make_dirs(standby_home(), parents=True, exist_ok=True)
            handler: logging.Handler = runtime_files.file_handler(home / "drill.log", encoding="utf-8")
        else:
            ensure_utf8_stdio()
            handler = logging.StreamHandler(sys.stdout)
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=[handler], force=True)
        if args.command in ("bootstrap", "drill"):
            return refresh(with_install=args.command == "bootstrap")
        if args.command == "promote":
            return go_live(args.dry_run)
        if args.command == "schedule":
            return schedule(args.day, args.at)
        return {"init": init, "status": status, "demote": demote}[args.command]()
    except ConfigError as exc:
        return _refuse(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
