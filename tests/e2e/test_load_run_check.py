"""Unit tests for skills/_lib/load_run/check.py: when `/issue-finish` re-runs the touched tests under load,
which tests it picks, and how each outcome reads. The diff, lock and runner are injected; no burn starts.
The real runner is driven too, burn and interpreter stood in for, to hold what a test file can import.

Run it with this repo's venv interpreter; tests/run_acceptance.py also invokes it.
"""

from __future__ import annotations

import contextlib
import importlib
import os
import runpy
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "skills" / "_lib"))
from load_run import check as lr  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_lib"))
from check_harness import CheckHarness  # noqa: E402

_h = CheckHarness()
check = _h.check


def hunk(path: str, *lines: str, deleted: bool = False) -> str:
    new = "/dev/null" if deleted else f"b/{path}"
    return "\n".join([f"diff --git a/{path} b/{path}", f"--- a/{path}", f"+++ {new}", "@@ -1 +1 @@", *lines]) + "\n"


WORKER = hunk("app/board.py", "+    threading.Thread(target=self._answer, daemon=True).start()")
DOCS = "\n"  # a docs-only diff has no Python hunks at all

# ---- the trigger: background or timing code in added or removed lines, nothing else ----
check(lr.background_files(WORKER) == ["app/board.py"], "a new background worker triggers the load run")
check(lr.background_files(DOCS) == [], "a docs-only diff does not trigger it")
check(lr.background_files(hunk("app/x.py", "+    name = ', '.join(parts)", "-    total = 1")) == [],
      "a string join or plain code does not trigger it")
check(lr.background_files(hunk("app/x.py", "-    worker.join(timeout=5)")) == ["app/x.py"],
      "removing a join is a timing change too")
check(lr.background_files(hunk("app/gone.py", "-    pool = ThreadPoolExecutor(4)", deleted=True)) == ["app/gone.py"],
      "a deleted file is named by its old path")
check(lr.background_files(hunk("app/x.py", "---- a separator line that looks like a header", "+x = 1")) == [],
      "a removed line starting with dashes is content, not a header")

with tempfile.TemporaryDirectory() as td:
    repo = Path(td) / "some-app-wt-1"
    (repo / "app").mkdir(parents=True)
    (repo / "tests" / "unit").mkdir(parents=True)
    (repo / "tests" / "e2e").mkdir(parents=True)
    files = {
        "app/board.py": "import threading\n",
        "tests/unit/test_board.py": "def test_x():\n    pass\n\n\nif __name__ == \"__main__\":\n    test_x()\n",
        "tests/unit/test_answers.py": "from app.board import answer\n",
        "tests/unit/test_other.py": "import json\n",
        "tests/e2e/test_board_page.py": "from app import board\n",
        "pytest.ini": "[pytest]\n",
        ".fleet.toml": '[ci.nightly]\nunit = ["tests", "--ignore=tests/e2e"]\ne2e = ["tests/e2e", "--e2e-autoboot"]\n',
    }
    for rel, body in files.items():
        (repo / rel).write_text(body, encoding="utf-8")
    tracked = sorted(p for p in files if p.endswith(".py"))
    interpreter = repo / ".venv" / "python.exe"

    # ---- which tests: named after or importing a changed module; browser tests left out ----
    picked = lr.touched_tests(repo, ["app/board.py"], tracked, lr.browser_prefixes(repo))
    check(picked == ["tests/unit/test_answers.py", "tests/unit/test_board.py"], f"touched tests: {picked}")
    picked = lr.touched_tests(repo, ["tests/unit/test_other.py", "README.md"], tracked, [])
    check(picked == ["tests/unit/test_other.py"], f"a changed test is itself touched: {picked}")

    # ---- a package module with a common name matches only through its package ----
    for pkg in ("load_run", "mac_premerge"):
        (repo / pkg).mkdir()
        (repo / pkg / "__init__.py").write_text("", encoding="utf-8")
        (repo / pkg / "check.py").write_text("", encoding="utf-8")
    pkg_tests = {
        "tests/unit/test_load_run_check.py": "",
        "tests/unit/test_runner.py": "from load_run import check as lr\n",
        "tests/unit/test_dotted.py": "import skills.load_run.check\n",
        "tests/unit/test_mac.py": "from mac_premerge import check\n",
        "tests/unit/test_check.py": "import json\n",
    }
    for rel, body in pkg_tests.items():
        (repo / rel).write_text(body, encoding="utf-8")
    picked = lr.touched_tests(repo, ["load_run/check.py"], sorted(pkg_tests), [])
    check(picked == ["tests/unit/test_dotted.py", "tests/unit/test_load_run_check.py", "tests/unit/test_runner.py"],
          f"only load_run's check, never another package's or a bare test_check: {picked}")
    for rel in pkg_tests:
        (repo / rel).unlink()

    marker = Path(td) / "burn.marker"

    def run_check(diff=("app/board.py", WORKER), lock=(marker, None), results=None, python=interpreter,
                  listing=tracked, also_changed=()):
        calls: list = []
        if lock[0] is not None:
            lock[0].write_text("", encoding="utf-8")

        def run(argvs, where):
            calls.append((argvs, where))
            return results if results is not None else [(label, 0, "") for label, _a in argvs]

        names, text = diff if diff is not None else (None, None)
        code, line = lr.check(
            repo, "origin/main",
            diff=lambda _r, _b: None if names is None else ([names, *also_changed], text),
            tracked=lambda _r: listing, python=lambda _r: python,
            acquire=lambda _n: lock, run=run, report=lambda _line: None)
        return code, line, calls, lock[0] is not None and not lock[0].exists()

    # ---- pass: one pytest call for the touched tests, the lock released, the result printed ----
    code, line, calls, released = run_check()
    check(code == 0 and line == "LOAD_RUN=pass tests=2 seconds=0", f"pass: {line}")
    argv = calls[0][0][0][1] if calls else []
    check(argv[1:3] == ["-m", "pytest"] and argv[-2:] == ["tests/unit/test_answers.py", "tests/unit/test_board.py"],
          f"pytest gets exactly the touched tests: {argv}")
    check(released, "the box lock is released after the run")

    # ---- fail: a test that read background state too early is red under load, and blocks ----
    code, line, _c, released = run_check(results=[("pytest", 1, "assert status == 'done'")])
    check(code == 1 and line == "LOAD_RUN=fail tests=2 failed=pytest", f"fail: {line}")
    check(released, "the lock is released after a red run too")

    # ---- scope: only the code that triggered the run pulls in importers, plus the changed tests ----
    (repo / "app" / "config.py").write_text("", encoding="utf-8")
    (repo / "tests" / "unit" / "test_settings.py").write_text("from app.config import load\n", encoding="utf-8")
    wide = [*tracked, "app/config.py", "tests/unit/test_settings.py"]
    code, line, calls, _r = run_check(listing=wide, also_changed=("app/config.py", "tests/unit/test_other.py"))
    ran = [a for a in calls[0][0][0][1] if a.startswith("tests/")] if calls else []
    check(ran == ["tests/unit/test_other.py", "tests/unit/test_answers.py", "tests/unit/test_board.py"],
          f"an unrelated changed module does not drag its tests under load: {ran}")

    # ---- timeout: nothing was established, so unknown with counts; a real red still fails ----
    code, line, _c, released = run_check(results=[("pytest", None, "timed out")])
    check(code == 3 and line == "LOAD_RUN=unknown reason=timeout tests=2 finished=0", f"timeout: {line}")
    check(released, "the lock is released after a timeout too")

    # ---- skipped, each with its reason; nothing runs ----
    code, line, calls, _r = run_check(diff=("README.md", DOCS))
    check(code == 0 and line.startswith("LOAD_RUN=skipped reason=no background") and not calls, f"docs: {line}")
    code, line, calls, _r = run_check(diff=("app/solo.py", hunk("app/solo.py", "+time.sleep(1)")))
    check(code == 0 and "no unit test touches" in line and not calls, f"no touched test: {line}")
    gating = [{"pid": 4242, "repo": "other-app", "mode": "gate", "started": "now"}]
    code, line, calls, released = run_check(lock=(None, gating))
    check(code == 0 and line.startswith("LOAD_RUN=skipped reason=another lane is gating") and not calls
          and not released, f"another lane gating: {line}")

    # ---- unknown: never a pass, never a skip ----
    code, line, calls, _r = run_check(lock=(None, None))
    check(code == 3 and line.startswith("LOAD_RUN=unknown") and not calls, f"unreadable lock: {line}")
    code, line, calls, _r = run_check(diff=None)
    check(code == 3 and line.startswith("LOAD_RUN=unknown") and not calls, f"no diff: {line}")
    code, line, calls, _r = run_check(python=None)
    check(code == 3 and line.startswith("LOAD_RUN=unknown") and not calls, f"no venv: {line}")

    # ---- a script-style repo (no pytest config) runs each touched test file on its own ----
    (repo / "pytest.ini").unlink()
    code, line, calls, _r = run_check()
    labels = [label for label, _a in calls[0][0]] if calls else []
    check(code == 0 and labels == ["tests/unit/test_answers.py", "tests/unit/test_board.py"],
          f"script-style: one command per test file: {labels}")
    one_hung = [("tests/unit/test_answers.py", 0, ""), ("tests/unit/test_board.py", None, "timed out")]
    code, line, _c, _r = run_check(results=one_hung)
    check(code == 3 and line == "LOAD_RUN=unknown reason=timeout tests=2 finished=1", f"one file hung: {line}")
    code, line, _c, _r = run_check(results=[("tests/unit/test_answers.py", None, "timed out"),
                                            ("tests/unit/test_board.py", 1, "assert False")])
    check(code == 1 and line == "LOAD_RUN=fail tests=2 failed=tests/unit/test_board.py",
          f"a real failure beside a timeout still fails, naming only the red: {line}")

# ---- a script-style test file that defines tests but never starts them runs zero tests: unknown, not pass ----
with tempfile.TemporaryDirectory() as td:
    repo = Path(td).resolve()
    (repo / "app").mkdir()
    (repo / "tests").mkdir()
    bodies = {
        "app/board.py": "import threading\n",
        "tests/test_silent_case.py": "import unittest\nfrom app.board import x\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.fail()\n",
        "tests/test_silent_func.py": "from app.board import x\n\n\ndef test_a():\n    assert False\n",
        "tests/test_guarded.py": "import unittest\nfrom app.board import x\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n\n\nif __name__ == '__main__':\n    unittest.main()\n",
        "tests/test_toplevel.py": "from app.board import x\nassert True\n",
    }
    for rel, body in bodies.items():
        (repo / rel).write_text(body, encoding="utf-8")
    check(lr.silent_script_tests(repo, sorted(b for b in bodies if b.startswith("tests/")))
          == ["tests/test_silent_case.py", "tests/test_silent_func.py"],
          "only a file that defines tests without a __main__ guard runs nothing as a script")

    def run_silent(tests, results=None):
        calls: list = []

        def run(argvs, where):
            calls.append(argvs)
            return results if results is not None else [(label, 0, "") for label, _a in argvs]

        (repo / "burn.marker").write_text("", encoding="utf-8")
        code, line = lr.check(repo, "origin/main", diff=lambda _r, _b: (["app/board.py"], WORKER),
                              tracked=lambda _r: tests, python=lambda _r: repo / ".venv" / "python.exe",
                              acquire=lambda _n: (repo / "burn.marker", None), run=run, report=lambda _l: None)
        return code, line, calls

    code, line, calls = run_silent(["tests/test_silent_case.py", "tests/test_guarded.py"])
    check(code == 3 and line == "LOAD_RUN=unknown reason=no tests ran files=tests/test_silent_case.py",
          f"a zero-test file reads unknown, never pass: {line}")
    check([label for label, _a in calls[0]] == ["tests/test_guarded.py"],
          f"the silent file is not run as a script: {calls}")
    code, line, _calls = run_silent(["tests/test_guarded.py", "tests/test_toplevel.py"])
    check(code == 0 and line.startswith("LOAD_RUN=pass tests=2"), f"guarded and top-level scripts still pass: {line}")
    code, line, _calls = run_silent(["tests/test_silent_func.py", "tests/test_guarded.py"],
                                    results=[("tests/test_guarded.py", 1, "boom")])
    check(code == 1 and line == "LOAD_RUN=fail tests=2 failed=tests/test_guarded.py",
          f"a real red beats unknown: {line}")

# ---- the real runner: a script-style test imports a repo-root package, as the repo's own suite does ----
# The interpreter is stood in for in-process (no spawn): it runs the file with the path a
# script run gets, which is the file's own folder and PYTHONPATH, never the cwd.
def as_script_run(argv, *, cwd, env, **_kwargs):
    script, saved = Path(cwd) / argv[1], list(sys.path)
    extra = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    sys.path[:] = [str(script.parent), *extra, *saved[1:]]
    importlib.invalidate_caches()
    try:
        runpy.run_path(str(script))
        return subprocess.CompletedProcess(argv, 0, "", "")
    except Exception:
        return subprocess.CompletedProcess(argv, 1, "", traceback.format_exc())
    finally:
        sys.path[:] = saved
        for name in ("toolbox_2435", "from_caller_2435"):
            sys.modules.pop(name, None)


with tempfile.TemporaryDirectory() as td:
    repo = Path(td).resolve()
    for rel, body in {
        "toolbox_2435/__init__.py": "answer = 42",
        "caller-path/from_caller_2435.py": "",
        "tests/unit/test_ok.py": "from toolbox_2435 import answer",
        "tests/unit/test_bad.py": "from toolbox_2435 import answer; assert answer == 7",
        "tests/unit/test_caller.py": "import from_caller_2435, toolbox_2435",
    }.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(body, encoding="utf-8")

    def run_real(names: list, caller_path: Optional[str]) -> dict:
        saved = (os.environ.pop("PYTHONPATH", None), lr.subprocess, lr.cpu_burn.burning, lr.BURN_WARMUP_SECONDS)
        if caller_path is not None:
            os.environ["PYTHONPATH"] = caller_path
        lr.subprocess = SimpleNamespace(run=as_script_run, DEVNULL=subprocess.DEVNULL,
                                        TimeoutExpired=subprocess.TimeoutExpired)
        lr.cpu_burn.burning, lr.BURN_WARMUP_SECONDS = lambda _n: contextlib.nullcontext(), 0.0
        try:
            argvs = lr.commands(Path(sys.executable), [f"tests/unit/{n}.py" for n in names], pytest=False)
            return {Path(label).stem: (code, tail) for label, code, tail in lr._run_under_load(argvs, repo)}
        finally:
            os.environ.pop("PYTHONPATH", None)
            if saved[0] is not None:
                os.environ["PYTHONPATH"] = saved[0]
            lr.subprocess, lr.cpu_burn.burning, lr.BURN_WARMUP_SECONDS = saved[1], saved[2], saved[3]

    got = run_real(["test_ok", "test_bad"], None)
    check(got["test_ok"][0] == 0, f"a repo-root package imports with no PYTHONPATH from the caller: {got['test_ok']}")
    check(got["test_bad"][0] == 1 and "AssertionError" in got["test_bad"][1],
          f"a test that really fails stays red, on its own assertion: {got['test_bad']}")
    got = run_real(["test_caller"], str(repo / "caller-path"))
    check(got["test_caller"][0] == 0, f"the caller's own PYTHONPATH is kept beside the repo root: {got['test_caller']}")

_h.report_and_exit("load_run_check")
