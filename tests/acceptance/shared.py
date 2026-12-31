"""Shared plumbing for every tests/acceptance/* check module (fleet-config#502).

REPO/HOOKS path resolution, the non-WindowsApps `PYTHON` interpreter probe,
the hook-subprocess `run()` / `assert_exit()` pair, `_Checker` (print+count
one OK/FAIL case -- the shared body every `_x_unit_checks()` function used to
hand-roll as a local closure), and `_subprocess_unit_check` (run a standalone
pure-logic test file as one check). Every other module in this package
depends on at least one of these; centralizing them here is what makes the
per-concern split possible without duplicating the plumbing five times.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent
HOOKS = REPO / "hooks"

def rendered_hook_bytes(path: Path, home: Path, install_root: Path) -> bytes:
    """The bytes install.ps1 writes for a tracked hook file.

    The tracked agy/Copilot hook files hold `{{HOME}}` and `{{REPO}}` where the
    user-profile folder and the installing checkout go. Newline-insensitive:
    git renormalizes the repo copy to CRLF while the installed copy keeps the
    bytes it was installed with.
    """
    text = path.read_bytes().decode("utf-8")
    text = text.replace("{{HOME}}", home.as_posix()).replace("{{REPO}}", install_root.as_posix())
    return text.replace("\r\n", "\n").encode("utf-8")


# Hang guard for every acceptance check that spawns a hook, not a speed assertion: a
# cold interpreter start plus imports takes several seconds when other gates share
# the box, and only a hook that never returns should fail the check.
HOOK_SPAWN_TIMEOUT_S = 120

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
# Imported for the constant rather than re-spelled as a literal here: the env
# var name is the hooks' own contract (fleet-config#835), and a rename must
# break this import instead of silently un-scrubbing the suite's environment.
from _lib import LAUNCHER_SESSION_ID_ENV_VAR, NO_WINDOW, SCHEDULED_RUN_ENV_VAR, run_git  # noqa: E402
from check_harness import PARTLY_EXIT, STACK_DUMP_ENV  # noqa: E402
from throwaway_dir import remove_dir, temp_dir, throwaway_dir  # noqa: E402,F401

# fleet-ratchets 7 leaves some checks to a weekly sweep. No sweep runs over this repo, so the gate and
# every process it starts judge them on each change.
os.environ.setdefault("FLEET_RATCHET_TIER", "weekly")

# The exit code a standalone `tests/test_*.py` suite uses to say "I could not
# establish my facts" -- distinct from 0 (ran, all passed) and from any other
# non-zero (ran, failed). `_subprocess_unit_check` renders it as SKIP and it
# lands in neither Total nor Failed (fleet-config#679). Deliberately not 2:
# 2 is what an unhandled `SystemExit`/argparse error uses, and a crash must
# never be mistaken for an honest skip.
SKIP_EXIT = 3

# The slowest standalone suite has taken almost 40 minutes on a loaded box and still finished; past an
# hour it is stuck, and a stuck suite would otherwise hold the whole gate open with no output.
SUITE_TIMEOUT_S = 3600
# A dump of a few dozen threads is a few hundred lines; the log keeps the head, the file keeps the rest.
STACK_DUMP_LOG_LINES = 300
# What a suite's process tree gets to exit and close its pipes once it has been ended.
SUITE_END_GRACE_S = 30


def _is_windowsapps_alias(path: str) -> bool:
    return "\\windowsapps\\" in path.replace("/", "\\").lower()


def _python_for_hooks() -> str:
    local_appdata = os.environ.get("LOCALAPPDATA")
    candidates: list[str] = []
    if local_appdata:
        candidates.append(str(Path(local_appdata) / "Python" / "bin" / "python.exe"))
    candidates.append(sys.executable)
    for name in ("py", "python"):
        resolved = shutil.which(name)
        if resolved:
            candidates.append(resolved)
    for candidate in candidates:
        if candidate and not _is_windowsapps_alias(candidate) and Path(candidate).exists():
            return candidate
    return sys.executable


# Resolve a Python interpreter that can run the hooks without hitting
# non-interactive WindowsApps aliases.
PYTHON = _python_for_hooks()

# A path that never exists on disk. notify_send._token_from_settings() reads
# ~/.claude/settings.json as a fallback when TELEGRAM_BOT_TOKEN isn't in the env --
# straight off disk via Path.home(), which on Windows resolves through the OS
# profile API and finds the real file even when a test subprocess's env dict
# omits TELEGRAM_BOT_TOKEN (and even USERPROFILE). Without this override, every
# acceptance run posted real Telegram pings to the real attention chat
# (fleet-config#<pending>).
NO_SETTINGS_JSON = str(Path(tempfile.gettempdir()) / "fleet-config-test-no-settings.json")

# The same trick for notify_send._token_from_dotenv(), which reads
# fleet-config's root .env straight off disk via DOTENV_PATH. That source was
# added after the settings.json override above and nothing here closed it, so
# the token kept resolving and every gate run posted four real pings to the
# live attention chat (fleet-config#813).
NO_DOTENV = str(Path(tempfile.gettempdir()) / "fleet-config-test-no-dotenv.env")

# Hook state (sessions-state.json and friends) must never land in the repo's
# real hooks/state/ — that directory is junctioned into ~/.claude/hooks/, so a
# fixture row written there is *live* fleet state, and #813 left a phantom
# "needs-you" row for a session id that only exists in a test payload.
# One temp dir per suite run: individual checks still override it with their
# own via extra_env, this is only the default that was missing.
TEMP_STATE_DIR = str(throwaway_dir("fleet-config-acceptance-state-"))


def gate_projects_toml() -> Path:
    """The fleet list the gate reads: the machine-local file, else the tracked example.

    A fresh clone or a new worktree has only `hooks/projects.toml.example`, and
    the gate must still run there.
    """
    local = REPO / "hooks" / "projects.toml"
    return local if local.is_file() else REPO / "hooks" / "projects.toml.example"


def seed_fleet_list_env() -> None:
    """Point `fleet_repo_scan`'s default reads, child suites included, at `gate_projects_toml()`.

    The suite then exercises the fleet-run code with no local list while the
    runtime keeps failing loudly without it. An override already in the
    environment wins. The hooks' own registry variable is left alone: hooks fall
    back to the example themselves.
    """
    os.environ.setdefault("FLEET_PROJECTS_TOML", str(gate_projects_toml()))


def hook_env(extra_env: Dict[str, str] | None = None) -> Dict[str, str]:
    """The isolated environment every hook subprocess in the suite runs under.

    Closes **every** token source `notify_send._resolve_token` consults, and
    blocks the transport outright so a source added later cannot quietly
    reopen the hole. `checks_notify` asserts both halves still hold and fails
    the suite if either stops — the property this replaced was a comment.
    """
    env = {k: v for k, v in os.environ.items() if k != "TELEGRAM_BOT_TOKEN"}
    # `APP_LAUNCHER_SESSION_ID` decides whether a hook thinks it is running
    # inside a launcher-spawned (and possibly chief-dispatched) session
    # (fleet-config#835). Inheriting it would make the suite's verdicts depend
    # on *how the suite was launched* — green from a plain terminal, and from a
    # chief-dispatched worker a `block_askuserquestion_chief` that blocks and a
    # `notify_on_idle` that tries to reach the live chief. Dropped
    # unconditionally, exactly like the Telegram token; the checks that need it
    # set their own value through `extra_env`.
    env.pop(LAUNCHER_SESSION_ID_ENV_VAR, None)
    # Same hazard one variable over (fleet-config#1281): a suite run from a
    # `claude -p` (a scheduled run, an eval) inherits `sdk-cli`, which makes
    # every launcher-stamped hook treat itself as a nested child.
    env.pop("CLAUDE_CODE_ENTRYPOINT", None)
    # And the scheduled runner's marker: under it a Stop hook allows every turn end
    # and the indexing hooks spawn nothing.
    env.pop(SCHEDULED_RUN_ENV_VAR, None)
    env["CLAUDE_SETTINGS_JSON_PATH"] = NO_SETTINGS_JSON
    env["FLEET_CONFIG_ENV_PATH"] = NO_DOTENV
    env["FLEET_NOTIFY_BLOCK_NETWORK"] = "1"
    # Unconditional, not setdefault: an ambient CLAUDE_HOOKS_STATE_DIR must not
    # be able to point the suite back at live state. Checks that want their own
    # dir pass it through `extra_env`, which still wins below.
    env["CLAUDE_HOOKS_STATE_DIR"] = TEMP_STATE_DIR
    # secret_scan_guard asks which repos are private before any `gh` post; the
    # synthetic listing keeps a real `gh repo list` and real names out of the suite.
    env["FLEET_PRIVATE_REPOS_FILE"] = str(REPO / "tests" / "fixtures" / "private_names" / "listing.json")
    if extra_env:
        env.update(extra_env)
    return env


def run(hook: str, payload: Dict[str, Any], extra_env: Dict[str, str] | None = None) -> Tuple[int, str, str]:
    env = hook_env(extra_env)
    res = subprocess.run(
        [PYTHON, str(HOOKS / f"{hook}.py")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        # Hooks write UTF-8; the console code page cannot decode every byte,
        # and a failed decode leaves stdout/stderr `None` for the caller.
        encoding="utf-8",
        errors="replace",
        timeout=HOOK_SPAWN_TIMEOUT_S,
        env=env,
    )
    return res.returncode, res.stdout, res.stderr


def assert_exit(case: str, expected: int, got: int, stderr: str) -> bool:
    ok = got == expected
    flag = "OK   " if ok else "FAIL "
    extra = "" if ok else f" (got {got}, expected {expected})"
    print(f"{flag} {case}{extra}")
    if not ok and stderr:
        for line in stderr.strip().splitlines():
            print(f"        | {line}")
    return ok


class _Checker:
    """Print + count one OK/FAIL case -- the shared body every
    `_x_unit_checks()` function below used to hand-roll as a local `check()`
    closure plus a `nonlocal failures` counter. Centralizing it means each
    function's own `(failures, total)` return is the real count of checks it
    ran, so `main()` can sum the acceptance-matrix total at call time instead
    of the hand-maintained `_UNIT_CHECK_COUNT` constant (fleet-config#320)."""

    def __init__(self) -> None:
        self.failures = 0
        self.total = 0
        self.skipped = 0

    def __call__(self, case: str, ok: bool, detail: str = "") -> None:
        self.total += 1
        print(f"{'OK   ' if ok else 'FAIL '} {case}")
        if not ok:
            self.failures += 1
            if detail:
                for line in detail.strip().splitlines():
                    print(f"        | {line}")

    def advisory(self, case: str, ok: bool, detail: str = "") -> None:
        """Report a check whose inputs live **outside this repo** — it may not
        gate this repo's own `main`.

        A pass counts normally (it did verify something). A failure is reported
        loudly with `detail`, but lands in `skipped`, never `failures`: nothing
        no commit here controls may turn this gate red and block every
        `/issue-finish`, `/quick`, and `/issue-yolo` until someone else's repo
        is fixed (fleet-config#562). It is also the honest state — the result
        depends on untracked sibling checkouts, so a fresh clone or another
        machine would answer differently. Never fold an unverifiable into a
        pass either: `Skipped: N` is its own column in the summary line.
        """
        if ok:
            self(case, True)
            return
        self.skipped += 1
        print(f"SKIP  {case}")
        for line in (detail or "").strip().splitlines():
            print(f"        | {line}")


def run_ratchet_module(
    module: str, timeout_s: int, classify: Callable[[int], Tuple[bool, str]],
    args: Tuple[str, ...] = (),
    run: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> Tuple[int, int]:
    """Run one ratchet of the pinned `fleet-ratchets` package (`python -m <module>`) as one check.

    `args` are passed through (a mode flag such as `--probe FILE`); `classify`
    maps the exit code to `(ok, label)`. A run that times out or
    cannot start is exit 3 (NOT CONFIRMED), the state the ratchets use for "the
    facts could not be established", so it fails and is never a skip; so does a
    venv the package is missing from, which would otherwise read as exit 1 (a rise).
    `run` stands in for `subprocess.run` for a stage that runs the ratchet in-process.
    """
    check = _Checker()
    name = module.rsplit(".", 1)[-1]
    if importlib.util.find_spec(module.split(".", 1)[0]) is None:
        code, output = 3, "fleet-ratchets is not installed in this venv; run pip install -r requirements.txt"
    else:
        try:
            proc = (run or subprocess.run)(
                [sys.executable, "-m", module, *args],
                cwd=REPO, capture_output=True, text=True, encoding="utf-8",
                errors="replace", stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
                timeout=timeout_s, check=False,
            )
            code, output = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired:
            code, output = 3, f"{name} did not finish in {timeout_s}s"
        except OSError as exc:
            code, output = 3, f"{name} could not start: {exc}"
    ok, label = classify(code)
    check(f"{name}: {label}", ok, output)
    return check.failures, check.total


def make_checkout(root: Path, name: str, files: Dict[str, str], origin: Optional[str] = None) -> Path:
    """A throwaway checkout whose one commit (on `main`) holds exactly `files`.

    `origin` is written into the git config directly: the fixtures only need the
    URL to be there, and a spawn per remote would count against the unit.
    """
    repo = root / name
    repo.mkdir()
    run_git(["-C", str(repo), "init", "-q", "-b", "main"])
    for rel, text in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    if files:
        run_git(["-C", str(repo), "add", "-A"])
    # An empty hooks path: a machine-wide commit hook would refuse the fixture author.
    run_git(["-C", str(repo), "-c", f"core.hooksPath={root / 'no-hooks'}", "-c", "user.name=gate",
             "-c", "user.email=gate@example.invalid", "-c", "commit.gpgsign=false",
             "commit", "-q", "--allow-empty", "-m", "fixture"])
    if origin:
        with (repo / ".git" / "config").open("a", encoding="utf-8") as config:
            config.write(f'[remote "origin"]\n\turl = {origin}\n')
    return repo


def spawns_during(call: Callable[[], object]) -> int:
    """How many processes `call()` starts."""
    started: list[int] = []
    real = subprocess.Popen

    class Counting(real):  # type: ignore[valid-type, misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            started.append(1)
            super().__init__(*args, **kwargs)

    with mock.patch.object(subprocess, "Popen", Counting):
        call()
    return len(started)


def _end_suite_tree(proc: subprocess.Popen) -> None:
    """End a stuck suite and every process it started, which may hold its output pipes open."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                       stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=SUITE_END_GRACE_S, check=False)
    else:
        proc.kill()


def _run_suite(path: Path) -> subprocess.CompletedProcess:
    """Run one suite file; a suite still running after `SUITE_TIMEOUT_S` is ended, `returncode` None.

    The result's `stack_dump` is the file a suite that armed `CheckHarness.arm_stall_dump` wrote its threads'
    stacks to after outliving its threshold, else None. It sits in a temp dir this leaves behind only then, so
    the evidence outlives the tree kill; a run with no dump leaves nothing.
    """
    dump_dir = Path(tempfile.mkdtemp(prefix="suite-stacks-"))
    dump = dump_dir / "stacks.txt"
    # The gate's own interpreter, not the hooks one: a suite imports the dev tools `requirements.txt` installs in
    # this venv (`fleet_ratchets`), which the system interpreter that times the hooks does not have.
    proc = subprocess.Popen([sys.executable, str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace",
                            env={**os.environ, STACK_DUMP_ENV: str(dump)})
    try:
        out, err = proc.communicate(timeout=SUITE_TIMEOUT_S)
        result = subprocess.CompletedProcess(proc.args, proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        try:
            _end_suite_tree(proc)
            out, err = proc.communicate(timeout=SUITE_END_GRACE_S)
        except (OSError, subprocess.SubprocessError):
            out, err = "", "the suite's process tree may still be running"
        result = subprocess.CompletedProcess(proc.args, None, out, err)
    if dump.exists() and dump.stat().st_size:
        result.stack_dump = dump
    else:
        result.stack_dump = None
        remove_dir(dump_dir)
    return result


def _print_stack_dump(label: str, dump: Optional[Path]) -> None:
    """Put a stalled suite's thread stacks in the gate log, where the tree kill cannot take them."""
    if dump is None:
        return
    print(f"        stall dump of {label} ({dump}); every thread's stack when it outlived its threshold:")
    for line in dump.read_text(encoding="utf-8", errors="replace").splitlines()[:STACK_DUMP_LOG_LINES]:
        print(f"        > {line}")


def _subprocess_unit_check(label: str, test_file: str, routed_out: str | None = None) -> Tuple[int, ...]:
    """Run a standalone pure-logic test file as a subprocess and report it as
    one pass/fail/skip check -- the shared body every row of
    `standalone_dispatch._STANDALONE_UNIT_CHECKS` points at one focused file
    under tests/. Returns (failures, total, skipped),
    with a fourth 1 for a partly run suite.

    Exit codes: 0 = the suite ran and every check passed; `SKIP_EXIT` = the
    suite could not establish its facts (a missing interpreter or toolchain,
    never a real failure); anything else = failed. The third state exists
    because exit 0 was previously the only way for a suite to say "I did not
    run", which printed a bare `OK` in the gate output while verifying nothing
    (fleet-config#679). A skipped suite counts toward neither Total nor
    Failed, exactly like `_Checker.advisory`, and its stdout is echoed so the
    reason is visible. `PARTLY_EXIT` = some checks ran and passed, others were
    skipped: counted in Total and reported as partly run, never a bare `OK`.

    A suite still running after `SUITE_TIMEOUT_S` has its process tree ended
    and fails with that reason, so one stuck suite cannot hold the gate open.

    `routed_out` is a reason the gate chose not to run the suite for this diff
    (`gate_routing.routed_out`, fleet-config#1481): reported as SKIP, its own
    state, never as a pass.
    """
    if routed_out:
        print(f"SKIP  {label}: NOT run -- {routed_out}")
        return 0, 0, 1
    proc = _run_suite(REPO / "tests" / test_file)
    if proc.returncode is None:
        print(f"FAIL  {label}: pure-logic unit tests did not finish within {SUITE_TIMEOUT_S} s; process tree ended")
        for line in ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()[-20:]:
            print(f"        | {line}")
        _print_stack_dump(label, proc.stack_dump)
        return 1, 1, 0
    if proc.returncode == SKIP_EXIT:
        print(f"SKIP  {label}: pure-logic unit tests NOT verified")
        for line in (proc.stdout or "").strip().splitlines():
            print(f"        | {line}")
        return 0, 0, 1
    if proc.returncode == PARTLY_EXIT:
        print(f"PARTLY RUN  {label}: some checks were NOT run")
        for line in (proc.stdout or "").strip().splitlines():
            print(f"        | {line}")
        return 0, 1, 0, 1
    ok = proc.returncode == 0
    print(f"{'OK   ' if ok else 'FAIL '} {label}: pure-logic unit tests")
    if not ok:
        # stderr too: a crashed child (a node scanner dying with no report) says why only there.
        for line in ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines():
            print(f"        | {line}")
    _print_stack_dump(label, proc.stack_dump)
    return (0 if ok else 1), 1, 0
