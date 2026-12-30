"""The cheap checks a repo's gate passes before it queues for a slot.

A gate can wait minutes for a slot and then fail within seconds on a lint. `run` does the seconds-long part
first: it compiles the Python files the branch changed and runs the fast ratchets the repo enables, with the
repo's own interpreter, the way its gate does. Only a check that found something stops the gate; one that could
not answer is named and left to the full gate, which is unchanged and stays the only merge verdict.

The static ratchet runs before the others because newer versions of it sort imports in place; the files it
changed are named so the lane commits them. The caller hashes the tree afterwards, so the edit is what gets gated.
"""

from __future__ import annotations

import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

from fleet_core import fleet_toml
from fleet_core.fleet_repo_scan import default_ref
from gate_remote.route import repo_python
from git_run import run_git
from no_window import NO_WINDOW

STATIC = "static"
# Ratchets that only read the tree, seconds each. Left to the gate: `security` (scanners, minutes), `personal_data`
# and `design_lint` (over 20 s each on the larger apps), `clean_tree` (starts the app), `test_value` (reads the gate's
# own unit run) and `untrack_pull` (replays a pull).
FAST = (STATIC, "comment", "docs", "structure", "instruction", "doc_refs", "dead_code", "conventions", "runtime_write",
        "usage_track", "ux_surface", "request_budget", "windows_only", "probe_fake", "port_host",
        "install_standard", "glossary", "unknown_state", "start_here")
COMPILE = "byte-compile"
# Several lanes can be here at once on a loaded machine.
WORKERS = 4
STAGE_TIMEOUT_S = 180
GIT_TIMEOUT_S = 60
OUTPUT_LINES = 40
# A ratchet's exits for a new finding, a bad table and an empty scan. 3 is its "not confirmed"; any other exit is
# a check that did not answer.
FAILED_EXITS = (1, 2, 4)
_COMPILE_SCRIPT = """import sys
bad = 0
for name in sys.stdin.buffer.read().decode("utf-8").split("\\0"):
    try:
        with open(name, "rb") as source:
            compile(source.read(), name, "exec", dont_inherit=True)
    except FileNotFoundError:
        pass
    except (SyntaxError, ValueError) as exc:
        bad = 1
        print(f"{name}:{getattr(exc, 'lineno', None) or 0} {exc}")
sys.exit(bad)
"""

PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"
Say = Callable[[str], None]


class Check(NamedTuple):
    name: str
    state: str
    output: str = ""


def _run(argv: List[str], repo: Path, stdin: str = "") -> Tuple[Optional[int], str]:
    try:
        done = subprocess.run(argv, cwd=str(repo), input=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace", env={**os.environ, "PYTHONUTF8": "1"},
                              timeout=STAGE_TIMEOUT_S, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return None, f"no answer after {STAGE_TIMEOUT_S}s"
    except OSError as exc:
        return None, f"could not start: {type(exc).__name__}"
    return done.returncode, done.stdout


def _git_names(repo: Path, *args: str) -> Optional[List[str]]:
    """The NUL-separated paths a git command prints, or ``None`` when it did not answer."""
    try:
        res = run_git(["-C", str(repo), *args], timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    return [name for name in res.stdout.split("\0") if name] if res.returncode == 0 else None


def changed_python(repo: Path) -> Optional[List[str]]:
    """Python files that differ from the default branch or are untracked; ``None`` when git cannot tell.

    A file under a ``fixtures`` folder is left out: a broken one can be the point of its test.
    """
    base = default_ref(repo)
    changed = _git_names(repo, "diff", "-z", "--name-only", "--diff-filter=d", "--merge-base", base) if base else None
    untracked = _git_names(repo, "ls-files", "-z", "--others", "--exclude-standard")
    if changed is None or untracked is None:
        return None
    return sorted({name for name in changed + untracked
                   if name.endswith(".py") and "fixtures" not in name.split("/")[:-1]})


def compile_changed(repo: Path) -> Optional[Check]:
    names = changed_python(repo)
    if names is None:
        return Check(COMPILE, UNKNOWN, "git could not name the changed files")
    if not names:
        return None
    code, output = _run([str(repo_python(repo)), "-c", _COMPILE_SCRIPT], repo, "\0".join(names))
    return Check(COMPILE, PASS if code == 0 else FAIL if code == 1 else UNKNOWN, output)


def enabled(repo: Path) -> List[str]:
    """The fast ratchets the repo's ``.fleet.toml`` switches on."""
    data = fleet_toml.load(repo) or {}
    return [name for name in FAST if (fleet_toml.table(data, f"{name}_ratchet") or {}).get("enabled") is True]


def _ratchet_argv(repo: Path, name: str) -> Optional[List[str]]:
    """The repo's own copy of the ratchet, else its installed package's. A missing one must not start: Python
    exits 1 for a missing module, which would read as a finding."""
    python = repo_python(repo)
    for folder in ("scripts", "scripts/ratchets"):
        if (repo / folder / f"{name}_ratchet.py").is_file():
            return [str(python), f"{folder}/{name}_ratchet.py"]
    libs = [repo / ".venv/Lib/site-packages", *(repo / ".venv/lib").glob("python*/site-packages")]
    if any((lib / "fleet_ratchets" / f"{name}_ratchet.py").is_file() for lib in libs):
        return [str(python), "-m", f"fleet_ratchets.{name}_ratchet"]
    return None


def run_ratchet(repo: Path, name: str) -> Check:
    argv = _ratchet_argv(repo, name)
    if argv is None:
        return Check(name, UNKNOWN, "no script or package in this repo")
    code, output = _run(argv, repo)
    return Check(name, PASS if code == 0 else FAIL if code in FAILED_EXITS else UNKNOWN, output)


def _dirty(repo: Path) -> Optional[List[str]]:
    return _git_names(repo, "diff", "-z", "--name-only")


def run(repo: Path, say: Say) -> List[str]:
    """The names of the checks that failed; empty lets the gate queue. Prints one ``GATE_CHEAP=`` line."""
    started = time.monotonic()
    names = enabled(repo)
    done = [check for check in (compile_changed(repo),) if check]
    if STATIC in names:
        before = _dirty(repo)
        done.append(run_ratchet(repo, STATIC))
        after = _dirty(repo)
        edited = sorted(set(after) - set(before)) if before is not None and after is not None else []
        if edited:
            say(f"⚠️ the static ratchet edited files in place, commit them: {', '.join(edited)}")
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        done += pool.map(lambda name: run_ratchet(repo, name), [name for name in names if name != STATIC])
    if not done:
        say("GATE_CHEAP=none reason=no fast ratchet enabled and no Python file changed")
        return []
    for check in done:
        if check.state == FAIL:
            say(f"❌ cheap check failed: {check.name}\n" + "\n".join(check.output.splitlines()[-OUTPUT_LINES:]))
    say(_summary(done, time.monotonic() - started))
    return [check.name for check in done if check.state == FAIL]


def _summary(done: Sequence[Check], seconds: float) -> str:
    unknown = [check.name for check in done if check.state == UNKNOWN]
    failed = [check.name for check in done if check.state == FAIL]
    state = FAIL if failed else UNKNOWN if unknown else PASS
    line = f"GATE_CHEAP={state} seconds={seconds:.0f} checks={len(done)}"
    if failed:
        line += f" failed={','.join(failed)} (no slot taken; `run --no-cheap` queues anyway, the full gate still decides)"
    if unknown:
        line += f" not_confirmed={','.join(unknown)} (left to the full gate)"
    return line
