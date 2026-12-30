"""Decide where a gate runs, and run it on a gate host when that is the answer.

`send` returns a `Result` only for a pass or a fail a host gave for exactly this tree. Every other
outcome (mode off, repo not adopted, no host free, any `unknown`) returns `None`, and the caller runs
the gate here. Each decision is one `GATE_ROUTE=` line.

The work on the host is project-scaffolding's `scripts/ci/remote_gate.py`, which runs the commands of
the repo's `[ci.remote_gate]` table, not the command given to `gate_evidence.py`. Two things the table
leaves to this PC are run here after a host's pass, so that pass never hides them:

- a ratchet listed in `not_run` (the personal data ratchet's private terms never leave the PC);
- the probe fake ratchet, whose `MAC_NIGHTLY` line is read from the gate's output and stays in the
  host's log.

One that does not pass here ends in the whole gate running here.

A gate that no host took, and that then queues for a local slot, asks again: `Queued.look` runs while
it waits and raises `HostFree` once a host says it is idle, and the caller sends the gate there. The
question is one short ssh command, so a busy host costs no bundle.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

import e2e_route
from fleet_core import fleet_toml
from fleet_core.process_tree import end_tree
from mac_premerge.check import native_ssh_first
from no_window import NO_WINDOW

from gate_remote.settings import ALWAYS, OFF, Host, Settings

LOCAL = "local"
GATE_LABEL = "gate"
RUNNER_REL = Path("scripts/ci/remote_gate.py")
HOSTS_ENV = "REMOTE_GATE_HOSTS"
# Above the runner's own caps (a 38 minute host hold, ssh setup, the transfer), so its verdict ends a slow run.
RUN_TIMEOUT_S = 3000
STAGE_TIMEOUT_S = 900
# A remote run prints nothing until its verdict; this keeps it from looking like a hang.
REPORT_EVERY_S = 60
# How often a queued gate asks whether a host is idle. The wait it can save is minutes long.
RETRY_EVERY_S = 30
PROBE_CONNECT_S = 5
PROBE_TIMEOUT_S = 15
# The host half takes this folder as its lock and refuses while the Actions runner has a job
# (project-scaffolding's remote_gate_host.py). It checks both again itself, so a race only costs a "busy".
# The [.] keeps pgrep from finding this command's own line.
PROBE = 'if [ -d "$HOME/.mac-ci-lock" ] || pgrep -f "Runner[.]Worker" >/dev/null 2>&1; then echo held; else echo idle; fi'
LOG_LINES = 80
EXITS = {"pass": 0, "fail": 1, "unknown": 3}
# The host never started on the gate, so the next one is worth asking. Any other unknown is about
# the repo or a run already spent, and goes to this PC.
NEXT_HOST_REASONS = {"busy", "unreachable", "no-host", "bad-host", "no-python", "lock-unknown", "runner-state-unknown"}

_VERDICT = re.compile(r"^REMOTE_GATE=(?P<word>pass|fail|unknown) reason=(?P<reason>[a-z-]+) host=\S+ "
                      r"tree=(?P<tree>\S+) skipped=(?P<skipped>\d+|unknown) seconds=\d+(?: detail=(?P<detail>.*))?$")
_SKIP_MARK = "REMOTE_GATE_SKIP="
_RATCHET_SCRIPT = re.compile(r"^scripts/(?:ratchets/)?\w+_ratchet\.py$")
_RATCHET_MODULE = re.compile(r"^fleet_ratchets\.\w+_ratchet$")
PROBE_TABLE = "probe_fake_ratchet"

Say = Callable[[str], None]
Run = Callable[[List[str], Dict[str, str], Say], Tuple[Optional[int], str]]


class Verdict(NamedTuple):
    word: str
    reason: str
    tree: str = "none"
    skipped: str = "unknown"
    detail: str = ""
    skips: Tuple[str, ...] = ()


class Stage(NamedTuple):
    """A stage run on this PC; `entry` is its `not_run` line, empty when the host ran it too."""
    entry: str
    argv: List[str]
    probe: bool = False


class HostFree(Exception):
    """A host is idle while the gate waits here: leave the queue and send it to `host`."""

    def __init__(self, host: Host) -> None:
        super().__init__(host.alias)
        self.host = host


class Result(NamedTuple):
    code: int
    where: str
    # What the host did not run and this PC did not make up for: `<stage|skipped|deselected> <what> <why>`.
    not_run: List[str]
    # The host's own count, `unknown` when no pytest run reported there.
    skipped: str
    ran_here: List[str]
    # What the stages run here printed, and whether the probe fake ratchet was one of them.
    output: str
    probe_read: bool


def table_of(repo: Path) -> Tuple[Optional[Dict[str, Any]], str]:
    """`([ci.remote_gate], "")`, or `(None, why the repo is never sent)`."""
    data, error = fleet_toml.load_checked(repo)
    if error:
        return None, ".fleet.toml could not be read"
    found = (fleet_toml.table(data, "ci") or {}).get("remote_gate")
    if isinstance(found, dict) and "skip_reason" in found:
        return None, f"the repo keeps its gate here: {found['skip_reason']}"
    return (found, "") if isinstance(found, dict) else (None, "repo not adopted ([ci.remote_gate])")


def uncovered(repo: Path, table: Dict[str, Any]) -> List[str]:
    """The ratchets `repo` enables that its table neither runs on the host nor lists in `not_run`.

    Without this a ratchet added to the repo later would be missing from every remote pass, and nothing would say so.
    The probe fake ratchet is left out: this PC always runs it (see the module doc).
    """
    commands = table.get("commands")
    rows = [" ".join(_strings(row)) for row in commands] if isinstance(commands, list) else []
    named = "\n".join([*rows, *_strings(table.get("not_run"))])
    if "run_ratchets" in named:
        return []
    return [name for name, block in (fleet_toml.load(repo) or {}).items()
            if name.endswith("_ratchet") and isinstance(block, dict) and block.get("enabled") is True
            and name != PROBE_TABLE and not re.search(rf"(?<![a-z_]){name}(?![a-z])", named)]


def _strings(value: Any) -> List[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _probe_enabled(repo: Path) -> bool:
    return (fleet_toml.table(fleet_toml.load(repo), PROBE_TABLE) or {}).get("enabled") is True


def repo_python(repo: Path) -> Path:
    """The repo's venv interpreter. A repo without one keeps its ratchets as scripts, which this one can run."""
    return next((p for p in (repo / ".venv/Scripts/python.exe", repo / ".venv/bin/python") if p.is_file()),
                Path(sys.executable))


def local_stages(repo: Path, table: Dict[str, Any]) -> List[Stage]:
    """The stages this PC runs beside a host's pass (see the module doc). A ratchet takes no arguments."""
    python = repo_python(repo)
    stages = []
    for entry in _strings(table.get("not_run")):
        name = entry.partition(":")[0].strip()
        if _RATCHET_SCRIPT.match(name) and (repo / name).is_file():
            stages.append(Stage(entry, [str(python), name]))
        elif _RATCHET_MODULE.match(name):
            stages.append(Stage(entry, [str(python), "-m", name]))
    if _probe_enabled(repo):
        script = f"scripts/ratchets/{PROBE_TABLE}.py"
        vendored = [script] if (repo / script).is_file() else ["-m", f"fleet_ratchets.{PROBE_TABLE}"]
        stages.append(Stage("", [str(python), *vendored], probe=True))
    return stages


def parse(code: Optional[int], output: str, tree: str) -> Verdict:
    """The runner's verdict; anything not established for exactly `tree` is unknown."""
    if code is None:
        return Verdict("unknown", "runner-not-finished")
    lines = [line.strip() for line in output.splitlines()]
    found = [m for m in map(_VERDICT.match, lines) if m]
    if len(found) != 1:
        return Verdict("unknown", "no-verdict")
    row = found[0]
    if EXITS[row["word"]] != code:
        return Verdict("unknown", "exit-contradicts-verdict")
    if row["word"] != "unknown" and row["tree"] != tree:
        return Verdict("unknown", "tree-mismatch")
    skips = tuple(line[len(_SKIP_MARK):] for line in lines if line.startswith(_SKIP_MARK))
    return Verdict(row["word"], row["reason"], row["tree"], row["skipped"], row["detail"] or "", skips)


def _stderr_fd() -> Optional[int]:
    try:
        return sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        return None


def run_runner(argv: List[str], env: Dict[str, str], say: Say) -> Tuple[Optional[int], str]:
    """`(exit code, stdout)` of the runner; its stderr, the host's log, passes through. `None`: it did not finish."""
    started = time.monotonic()
    try:
        # subprocess-timeout-exempt: the communicate loop below ends it at RUN_TIMEOUT_S
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=_stderr_fd(), env=env,
                                text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    except OSError:
        return None, ""
    try:
        while True:
            try:
                output, _ = proc.communicate(timeout=REPORT_EVERY_S)
                return proc.returncode, output
            except subprocess.TimeoutExpired:
                waited = time.monotonic() - started
                if waited >= RUN_TIMEOUT_S:
                    return None, ""
                say(f"ℹ️ gate route: still running on the host ({waited:.0f}s)")
    finally:
        if proc.poll() is None:
            # The whole tree: the runner's ssh child would otherwise outlive it.
            why = end_tree(proc)
            if why:
                say(f"⚠️ gate route: the runner may still be running: {why}")


def run_stage(repo: Path, stage: Stage) -> Tuple[Optional[int], str]:
    try:
        done = subprocess.run(stage.argv, cwd=str(repo), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                              env={**os.environ, "PYTHONUTF8": "1"}, timeout=STAGE_TIMEOUT_S, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return done.returncode, done.stdout


def _ask(repo: Path, host: Host, scaffold: Path, tree: str, run: Run, say: Say) -> Verdict:
    # The runner's aliases have no dots. The destination goes by environment, so no process list shows it.
    alias = host.alias.replace(".", "-")
    argv = [sys.executable, str(scaffold / RUNNER_REL), "--host", alias, "--repo-dir", str(repo),
            "--log-lines", str(LOG_LINES)]
    env = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"}
    env.update({"PYTHONUTF8": "1", HOSTS_ENV: f"{alias}={host.destination}"})
    return parse(*run(argv, native_ssh_first(env), say), tree)


def _finish(repo: Path, host: Host, verdict: Verdict, table: Dict[str, Any], say: Say,
            stage_run: Callable[[Path, Stage], Tuple[Optional[int], str]]) -> Optional[Result]:
    """The host's verdict plus this PC's own stages; `None` when one of those did not pass."""
    if verdict.word == "fail":
        return Result(1, host.alias, list(verdict.skips), verdict.skipped, [], "", False)
    stages = local_stages(repo, table)
    with ThreadPoolExecutor(max_workers=max(1, len(stages))) as pool:
        done = list(pool.map(lambda stage: stage_run(repo, stage), stages))
    for stage, (code, _) in zip(stages, done):
        if code != 0:
            say(f"⚠️ GATE_ROUTE={LOCAL} reason={stage.argv[-1]} did not pass on this PC "
                f"({'not finished' if code is None else f'exit {code}'}); running the whole gate here")
            return None
    made_up = {f"stage {stage.entry}".strip() for stage in stages if stage.entry}
    return Result(0, host.alias, [s for s in verdict.skips if s.strip() not in made_up], verdict.skipped,
                  [stage.argv[-1] for stage in stages], "\n".join(out for _, out in done),
                  any(stage.probe for stage in stages))


def host_idle(host: Host) -> bool:
    """Does `host` say it could take a gate now? No answer, or any other one, is not idle."""
    env = native_ssh_first({**os.environ})
    program = shutil.which("ssh", path=next((v for k, v in env.items() if k.upper() == "PATH"), None))
    if program is None:
        return False
    try:
        # security-exempt: no shell here, and `--` keeps the owner's own host setting from being read as an option
        done = subprocess.run([program, "-o", "BatchMode=yes", "-o", f"ConnectTimeout={PROBE_CONNECT_S}", "--",
                               host.destination, PROBE],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=env, timeout=PROBE_TIMEOUT_S, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and done.stdout.strip() == "idle"


class Queued:
    """The hosts a gate waiting for a local slot may still go to; none once `send` ruled hosts out."""

    def __init__(self, idle: Callable[[Host], bool] = host_idle, clock: Callable[[], float] = time.monotonic) -> None:
        self.hosts: Tuple[Host, ...] = ()
        self._idle, self._clock = idle, clock
        self._asked = clock()

    def look(self) -> None:
        """Raise `HostFree` for the first idle host, asking at most every `RETRY_EVERY_S`."""
        if not self.hosts or self._clock() - self._asked < RETRY_EVERY_S:
            return
        host = next((h for h in self.hosts if self._idle(h)), None)
        self._asked = self._clock()
        if host is not None:
            raise HostFree(host)


def send(repo: Path, label: str, settings: Settings, *, own_reason: str, tree_of: Callable[[], Tuple[Optional[str], str]],
         busy: Callable[[], Optional[str]], say: Say, queued: Optional[Queued] = None, scaffold: Path = e2e_route.DEFAULT_SCAFFOLD,
         run: Run = run_runner,
         stage_run: Callable[[Path, Stage], Tuple[Optional[int], str]] = run_stage) -> Optional[Result]:
    """Run the gate on a host when the settings, the repo and a free host allow it; `None` means run it here.

    `own_reason` is the caller's reason to keep this run here, or empty. `busy` says why the gate
    would wait for a local slot, or `None` when one is free. `queued` is given the hosts to ask again
    if this run ends up waiting here: all of them, or none when the run may not leave or a host was spent on it.
    """
    if queued is not None:
        queued.hosts = ()

    def here(reason: str) -> None:
        say(f"GATE_ROUTE={LOCAL} reason={reason}")

    if settings.mode == OFF:
        return here("mode off")
    if label != GATE_LABEL:
        return here(f"label {label} is not the repo's gate")
    if own_reason:
        return here(own_reason)
    table, why = table_of(repo)
    if table is None:
        return here(why)
    missing = uncovered(repo, table)
    if missing:
        return here(f"[ci.remote_gate] does not cover {', '.join(missing)}")
    if not settings.hosts:
        return here("no gate host registered")
    if not (scaffold / RUNNER_REL).is_file():
        return here("the project-scaffolding checkout has no remote_gate.py")
    if queued is not None:
        queued.hosts = settings.hosts
    waiting = busy()
    if settings.mode != ALWAYS and waiting is None:
        return here("a local slot is free")
    tree, why = tree_of()
    if tree is None:
        return here(f"tree hash unknown ({why})")
    for host in settings.hosts:
        say(f"ℹ️ gate route: sending to {host.alias} mode={settings.mode} ({waiting or 'a local slot is free'})")
        verdict = _ask(repo, host, scaffold, tree, run, say)
        if queued is not None and verdict.reason not in NEXT_HOST_REASONS:
            queued.hosts = ()
        if verdict.word != "unknown":
            say(f"GATE_ROUTE={host.alias} verdict={verdict.word} reason={verdict.reason} "
                f"tree={tree[:12]} skipped={verdict.skipped}")
            return _finish(repo, host, verdict, table, say, stage_run)
        say(f"⚠️ gate route: {host.alias} unknown reason={verdict.reason} {verdict.detail}".rstrip())
        if verdict.reason not in NEXT_HOST_REASONS:
            break
    return here("no host gave a verdict")
