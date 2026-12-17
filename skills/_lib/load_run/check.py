"""`/issue-finish`'s load run: the touched unit tests once more under a CPU burn.

The fast development box passes tests that read background work before it
finished; the slower Mac nightly fails them a night later. When the branch diff
touches threads, executors, background tasks or timing code, this re-runs the
unit tests that exercise that code under ``tests/_lib/cpu_burn.py``'s
below-normal burners, so such a race goes red before the merge.

    load_run/check.py [<repo-root>] [--base <ref>]

The tests picked are the changed test files plus every test file named after, or
importing, a changed module whose own diff lines touch that code; the diff's
other modules pull nothing in, so a wide diff still fits the time budget.
Browser tests (the paths of ``.fleet.toml`` ``[ci.nightly] e2e``) are left out.
The burn holds the box load lock exclusively and never waits for it: another
lane's gate holding the lock skips the run, since the burn would slow that gate.

The last stdout line is the verdict:

* ``LOAD_RUN=pass tests=N seconds=S`` (exit 0).
* ``LOAD_RUN=fail tests=N failed=<paths>`` (exit 1): blocks like a red gate.
* ``LOAD_RUN=unknown reason=timeout tests=N finished=M`` (exit 3): a command ran
  out of time and none that ended was red. ``M`` counts the test files of the
  commands that ended; a pytest repo runs them all in one, so it reads 0 there.
* ``LOAD_RUN=unknown reason=no tests ran files=<paths>`` (exit 3): a script-style
  test file defines tests but has no ``__main__`` guard, so running it executes none.
* ``LOAD_RUN=skipped reason=<why>`` (exit 0): nothing ran under load.
* ``LOAD_RUN=unknown reason=<why>`` (exit 3): the diff, interpreter or lock
  state could not be read. Never a pass.

stdlib only.
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import box_lock  # noqa: E402
from fleet_core import fleet_toml  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from git_run import changed_files, resolve_default_branch_ref, run_git  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402

# The burn helper lives with the tests it was written for; the junctioned
# skills path resolves back into this repo, so the import follows it there.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests" / "_lib"))
import cpu_burn  # noqa: E402

EXITS = {"pass": 0, "skipped": 0, "fail": 1, "unknown": 3}
# Four burners a core: at one a core the two known races stayed green, at four
# both went red while the fixed code stayed green (cpu_burn.py's module doc).
BURNERS_PER_CORE = 4
# Starting the burners returns once each is spawned, not once it spins: an
# interpreter takes a moment to boot, and a test run inside that window ran idle.
BURN_WARMUP_SECONDS = 5.0
# Per command. Running out establishes neither a race nor its absence.
COMMAND_TIMEOUT_SECONDS = 600
FAIL_TAIL_LINES = 30

# Added or removed source lines that start, join, schedule or time background
# work. Matching is per line of the diff, so a docs-only diff never matches.
BACKGROUND_PATTERNS = re.compile("|".join((
    r"\bthreading\b", r"\bThread\(", r"\bTimer\(",
    r"\b(Thread|Process)PoolExecutor\b", r"\bconcurrent\.futures\b",
    r"\bmultiprocessing\b", r"\brun_in_executor\b", r"\bto_thread\b",
    r"\basyncio\.(create_task|ensure_future|gather|wait_for|wait|sleep|Event|Lock|Queue)\b",
    r"\bcreate_task\(", r"\bBackgroundTasks?\b", r"\.add_task\(", r"\.submit\(",
    r"\bEvent\(\)", r"\bLock\(\)", r"\bCondition\(", r"\bSemaphore\(",
    r"\bqueue\.Queue\b", r"\btime\.(sleep|monotonic|perf_counter)\b",
    r"\bdaemon\s*=", r"\.join\(\s*(timeout\s*=\s*)?[\d.]*\s*\)",
)))
PYTEST_MARKERS = ("pytest.ini", "conftest.py")

Diff = Callable[[Path, str], Optional[Tuple[List[str], str]]]
Acquire = Callable[[str], Tuple[Optional[Path], Optional[list]]]
Runner = Callable[[List[Tuple[str, List[str]]], Path], List[Tuple[str, Optional[int], str]]]


def _git_diff(repo: Path, base: str) -> Optional[Tuple[List[str], str]]:
    """``(changed paths, zero-context Python diff)`` since the merge-base, or ``None``."""
    names = changed_files(repo, base)
    if names is None:
        return None
    res = run_git(["-C", str(repo), "diff", "--unified=0", "--no-color", "--no-ext-diff",
                   f"{base}...HEAD", "--", "*.py"])
    if res.returncode != 0:
        return None
    return names, res.stdout


def background_files(diff: str) -> List[str]:
    """Files whose added or removed lines touch background or timing code."""
    found: List[str] = []
    current: Optional[str] = None
    in_header = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_header, current = True, None
        elif line.startswith("@@"):
            in_header = False
        elif in_header:
            # A deleted file's new side is /dev/null; its old path still names it.
            for prefix, side in (("--- a/", "old"), ("+++ b/", "new")):
                if line.startswith(prefix) and (side == "new" or current is None):
                    current = line[len(prefix):].strip()
        elif current and line[:1] in "+-" and BACKGROUND_PATTERNS.search(line[1:]):
            if current not in found:
                found.append(current)
    return found


def is_test_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def browser_prefixes(repo: Path) -> List[str]:
    """Path prefixes of the browser suite, from ``.fleet.toml`` ``[ci.nightly] e2e``."""
    data, _error = fleet_toml.load_checked(repo)
    nightly = (fleet_toml.table(data or {}, "ci") or {}).get("nightly")
    entries = nightly.get("e2e") if isinstance(nightly, dict) else None
    if not isinstance(entries, list):
        return []
    return [str(e).strip("/") + "/" for e in entries if isinstance(e, str) and e and not e.startswith("-")]


def module_import(repo: Path, path: str) -> Optional[Tuple[re.Pattern, str]]:
    """``(import pattern, test-name key)`` for a changed module, or ``None`` for none.

    A module inside a package is matched through its package (``pkg.mod``, or
    ``from pkg import mod``), since a bare name like ``check`` or ``cli`` recurs
    across packages and would pull in every test importing any of them.
    """
    posix = PurePosixPath(path)
    if posix.suffix != ".py" or is_test_file(path) or posix.stem in ("__init__", "conftest", "__main__"):
        return None
    stem, parent = re.escape(posix.stem), posix.parent
    if parent.name and (repo / parent / "__init__.py").is_file():
        pkg = re.escape(parent.name)
        return (re.compile(rf"^\s*(?:from|import)\s+(?:[\w.]+\.)?{pkg}\.{stem}\b"
                           rf"|^\s*from\s+(?:[\w.]+\.)?{pkg}\s+import\s+[^\n]*\b{stem}\b", re.MULTILINE),
                f"{parent.name}_{posix.stem}")
    return re.compile(rf"^\s*(?:from|import)\s+(?:[\w.]+\.)?{stem}\b", re.MULTILINE), posix.stem


def touched_tests(repo: Path, changed: Iterable[str], tracked: Sequence[str],
                  exclude: Sequence[str]) -> List[str]:
    """The test files in ``changed`` plus those named after, or importing, a module in it."""
    def kept(path: str) -> bool:
        return is_test_file(path) and not any(path.startswith(p) for p in exclude)             and (repo / path).is_file()

    changed = list(changed)
    tests: List[str] = [p for p in changed if kept(p)]
    modules = [m for m in (module_import(repo, p) for p in changed) if m is not None]
    if not modules:
        return tests
    names = {key for _pattern, key in modules}
    for path in tracked:
        if path in tests or not kept(path):
            continue
        if PurePosixPath(path).stem.removeprefix("test_").removesuffix("_test") in names:
            tests.append(path)
            continue
        try:
            text = (repo / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(pattern.search(text) for pattern, _key in modules):
            tests.append(path)
    return tests


def _tracked(repo: Path) -> Optional[List[str]]:
    res = run_git(["-C", str(repo), "ls-files", "--", "*.py"])
    if res.returncode != 0:
        return None
    return [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]


def venv_python(repo: Path) -> Optional[Path]:
    for rel in (".venv/Scripts/python.exe", ".venv/bin/python"):
        candidate = repo / rel
        if candidate.is_file():
            return candidate
    return None


def uses_pytest(repo: Path) -> bool:
    if any((repo / name).is_file() for name in PYTEST_MARKERS):
        return True
    for name, marker in (("pyproject.toml", "[tool.pytest"), ("setup.cfg", "[tool:pytest]")):
        try:
            if marker in (repo / name).read_text(encoding="utf-8", errors="replace"):
                return True
        except OSError:
            continue
    return False


def commands(python: Path, tests: Sequence[str], pytest: bool) -> List[Tuple[str, List[str]]]:
    """``(label, argv)``: one pytest call for the lot, or each script-style test file on its own."""
    if pytest:
        return [("pytest", [str(python), "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests])]
    return [(test, [str(python), test]) for test in tests]


def silent_script_tests(repo: Path, tests: Sequence[str]) -> List[str]:
    """The test files that define tests but never start them, so a script run executes none.

    ``python tests/test_x.py`` on a unittest file with no ``__main__`` guard exits 0
    having run nothing; only a file that defines tests is named, since a top-level
    script of assertions runs its checks on import.
    """
    silent: List[str] = []
    for path in tests:
        try:
            tree = ast.parse((repo / path).read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError, ValueError):
            continue  # an unreadable or broken file fails loudly when it is run
        defines = guarded = False
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                defines = defines or node.name.startswith("test")
            elif isinstance(node, ast.ClassDef):
                defines = defines or any(ast.unparse(base).endswith("TestCase") for base in node.bases)
            elif isinstance(node, ast.If):
                guarded = guarded or "__main__" in ast.unparse(node.test)
        if defines and not guarded:
            silent.append(path)
    return silent


def _try_lock(repo_name: str) -> Tuple[Optional[Path], Optional[list]]:
    return box_lock.try_acquire(box_lock.EXCLUSIVE, repo_name)


def _run_under_load(argvs: List[Tuple[str, List[str]]], repo: Path) -> List[Tuple[str, Optional[int], str]]:
    """Each command below normal priority under the burn: ``(label, exit or None, output tail)``."""
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    # A script run puts the test's own folder on sys.path, not the cwd; the repo's
    # suite runs from the root, so a test may import any top-level package.
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(repo), os.environ.get("PYTHONPATH")) if p)
    # The burn helper's own kwargs carry POSIX's niceness; the Windows class is named here.
    priority = {k: v for k, v in cpu_burn.below_normal_kwargs().items() if k != "creationflags"}
    results: List[Tuple[str, Optional[int], str]] = []
    with cpu_burn.burning(cpu_burn.core_count() * BURNERS_PER_CORE):
        time.sleep(BURN_WARMUP_SECONDS)
        for label, argv in argvs:
            try:
                res = subprocess.run(argv, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                                     capture_output=True, text=True, encoding="utf-8",
                                     errors="replace", timeout=COMMAND_TIMEOUT_SECONDS,
                                     creationflags=NO_WINDOW | cpu_burn.BELOW_NORMAL, **priority)
            except subprocess.TimeoutExpired:
                results.append((label, None, f"timed out after {COMMAND_TIMEOUT_SECONDS}s"))
                continue
            tail = "\n".join((res.stdout + res.stderr).splitlines()[-FAIL_TAIL_LINES:])
            results.append((label, res.returncode, tail))
    return results


def check(repo: Path, base: Optional[str] = None, *, diff: Diff = _git_diff,
          tracked: Callable[[Path], Optional[List[str]]] = _tracked,
          python: Callable[[Path], Optional[Path]] = venv_python,
          acquire: Acquire = _try_lock, run: Runner = _run_under_load,
          report: Callable[[str], None] = lambda line: print(line, file=sys.stderr, flush=True),
          ) -> Tuple[int, str]:
    """``(exit code, verdict line)`` for the load run of ``repo``'s branch diff."""
    def verdict(word: str, rest: str) -> Tuple[int, str]:
        return EXITS[word], f"LOAD_RUN={word} {rest}"

    base = base or resolve_default_branch_ref(repo)
    got = diff(repo, base)
    if got is None:
        return verdict("unknown", f"reason=the diff against {base} could not be taken")
    changed, text = got
    triggers = background_files(text)
    if not triggers:
        return verdict("skipped", "reason=no background or timing code in the diff")
    listing = tracked(repo)
    if listing is None:
        return verdict("unknown", "reason=the tracked files could not be listed")
    # A trigger that is itself a test file is already among the changed tests.
    scope = [p for p in changed if is_test_file(p)] + [p for p in triggers if not is_test_file(p)]
    tests = touched_tests(repo, scope, listing, browser_prefixes(repo))
    if not tests:
        return verdict("skipped", f"reason=no unit test touches the changed code ({', '.join(triggers)})")
    interpreter = python(repo)
    if interpreter is None:
        return verdict("unknown", "reason=no .venv interpreter in the repo")

    marker, blockers = acquire(repo.name)
    if marker is None:
        if blockers is None:
            return verdict("unknown", "reason=the box load lock state could not be read")
        return verdict("skipped", f"reason=another lane is gating ({box_lock.describe_holders(blockers)})")
    report(f"ℹ️ load run: {len(tests)} test file(s) under {BURNERS_PER_CORE} burners a core, "
           f"triggered by {', '.join(triggers)}")
    started = time.monotonic()
    try:
        pytest = uses_pytest(repo)
        silent = [] if pytest else silent_script_tests(repo, tests)
        argvs = commands(interpreter, [t for t in tests if t not in silent], pytest)
        results = run(argvs, repo) if argvs else []
    finally:
        box_lock.release(marker)
    seconds = time.monotonic() - started
    failed = [(label, code, tail) for label, code, tail in results if code not in (0, None)]
    hung = [(label, tail) for label, code, tail in results if code is None]
    for label, code, tail in failed:
        report(f"❌ load run: {label} exited {code}\n{tail}")
    for label, tail in hung:
        report(f"⚠️ load run: {label} ran out of time\n{tail}")
    for path in silent:
        report(f"⚠️ load run: {path} defines tests but has no __main__ guard, so running it as a script runs none")
    if failed:
        return verdict("fail", f"tests={len(tests)} failed={','.join(label for label, _c, _t in failed)}")
    if hung:
        finished = sum(len(set(argv) & set(tests))
                       for (_l, argv), (_label, code, _t) in zip(argvs, results) if code is not None)
        return verdict("unknown", f"reason=timeout tests={len(tests)} finished={finished}")
    if silent:
        return verdict("unknown", f"reason=no tests ran files={','.join(silent)}")
    return verdict("pass", f"tests={len(tests)} seconds={seconds:.0f}")


def main(argv: Optional[List[str]] = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Re-run a diff's relevant unit tests under load for /issue-finish.")
    parser.add_argument("repo", type=Path, nargs="?", default=Path.cwd())
    parser.add_argument("--base", help="ref the branch diff is taken against; default: origin's HEAD")
    args = parser.parse_args(argv)
    code, line = check(args.repo.resolve(), args.base)
    sys.stderr.flush()
    print(line, flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
