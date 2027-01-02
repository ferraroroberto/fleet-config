"""Unit tests for skills/_lib/mac_premerge/check.py: when `/issue-finish` runs the Mac pre-merge check, what it
passes, and which verdicts block. Routing, ssh and git are injected; nothing is spawned.

Run it with this repo's venv interpreter; tests/run_acceptance.py also invokes it.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "skills" / "_lib"))
from mac_premerge import check as mp  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_lib"))
from check_harness import CheckHarness  # noqa: E402

_h = CheckHarness()
check = _h.check

ADOPTER = '[ci.nightly]\ne2e = ["tests/e2e"]\n'
FULL = ["SOURCE=classifier", "E2E_TIER=full"]
GIT = {"remote": "https://github.com/someone/some-app.git", "branch": "feat/1-x"}

with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    repo = root / "some-app-wt-1"
    repo.mkdir()
    scaffold = root / "scaffold"
    (scaffold / "scripts" / "ci").mkdir(parents=True)
    (scaffold / mp.SCRIPT_REL).write_text("", encoding="utf-8")

    def run_check(table: str = ADOPTER, route: list[str] = FULL, result=(0, "MAC_PREMERGE=pass seconds=3\n"),
                  host: str | None = "user@mac", scaffold_dir: Path = scaffold):
        (repo / ".fleet.toml").write_text(table, encoding="utf-8")
        calls: list = []

        def run(argv, env):
            calls.append((argv, env))
            return result

        code, line = mp.check(repo, None, scaffold_dir, route=lambda _r: route, run=run,
                              host=lambda: host, git=lambda _r, args: GIT[args[0]],
                              branch_of=lambda _r: GIT["branch"])
        return code, line, calls

    # ---- not applicable: nothing runs, and it never reads as a pass ----
    for label, table in (("no table", "layer = 'x'\n"), ("opt-out", ADOPTER + 'skip_reason = "windows only"\n'),
                         ("no e2e leg", '[ci.nightly]\nunit = ["tests"]\n')):
        code, line, calls = run_check(table=table)
        check(code == 0 and line.startswith("MAC_PREMERGE=not-applicable") and not calls, f"{label}: {line}")
    for tier in ("skip", "static"):
        code, line, calls = run_check(route=["SOURCE=classifier", f"E2E_TIER={tier}"])
        check(code == 0 and line.startswith("MAC_PREMERGE=not-applicable") and not calls, f"{tier} tier: {line}")
    code, line, calls = run_check(table="[ci.nightly\n")
    check(code == 3 and line.startswith("MAC_PREMERGE=unknown") and not calls, f"broken .fleet.toml: {line}")

    # ---- what is passed: the repo name from origin (not the worktree folder), the branch, the routed tests ----
    code, line, calls = run_check()
    argv, env = calls[0]
    check(argv[argv.index("--repo") + 1] == "some-app" and argv[argv.index("--branch") + 1] == "feat/1-x",
          f"repo and branch: {argv}")
    check("--test" not in argv and env[mp.HOST_ENV] == "user@mac", f"full route: whole suite, host passed: {argv}")
    _c, _l, calls = run_check(route=["E2E_TIER=surface", "E2E_PYTEST_TARGET=tests/e2e/test_a.py tests/e2e/test_b.py"])
    argv = calls[0][0]
    check([argv[i + 1] for i, a in enumerate(argv) if a == "--test"]
          == ["tests/e2e/test_a.py", "tests/e2e/test_b.py"], f"surface route: each target passed: {argv}")
    for route in (["SOURCE=judgment", "E2E_TIER=unknown"], []):
        _c, _l, calls = run_check(route=route)
        check(len(calls) == 1 and "--test" not in calls[0][0], f"unsettled routing {route}: whole suite")

    # ---- verdicts ----
    for result, want, label in (
        ((0, "noise\nMAC_PREMERGE=pass flaky=2 seconds=9\n"), (0, "MAC_PREMERGE=pass flaky=2 seconds=9"), "flaky"),
        ((1, "MAC_PREMERGE=fail seconds=9\n"), (1, "MAC_PREMERGE=fail seconds=9"), "fail blocks"),
        ((3, "MAC_PREMERGE=unknown reason=busy\n"), (3, "MAC_PREMERGE=unknown reason=busy"), "unknown"),
    ):
        code, line, _calls = run_check(result=result)
        check((code, line) == want, f"{label}: {(code, line)}")
    for result, label in (((None, ""), "timeout"), ((1, "Traceback\n"), "no verdict"),
                          ((1, "MAC_PREMERGE=pass seconds=1\n"), "pass line, failing exit")):
        code, line, _calls = run_check(result=result)
        check(code == 3 and line.startswith("MAC_PREMERGE=unknown"), f"{label} is unknown, never a pass: {line}")
    code, line, calls = run_check(scaffold_dir=root / "nowhere")
    check(code == 3 and not calls, f"scaffold script missing: {line}")

    # ---- no host: the scaffold script still runs and says unknown; nothing is skipped here ----
    _c, _l, calls = run_check(host=None, result=(3, "MAC_PREMERGE=unknown reason=no host\n"))
    check(len(calls) == 1, "an unset host is the script's unknown, not a skip")

# ---- the caller's timeout outlasts the scaffold script's worst case, so the script's verdict ends a slow run ----
# Tests 600 + cold install 900 + busy-Mac wait 900 + SSH slack 300, plus a full 64 MiB bundle at 256 KiB/s.
SCRIPT_WORST_CASE_S = 600 + 900 + 900 + 300 + 256


def slow_script(argv, *, timeout: float, **_kwargs):
    """``subprocess.run`` for a script that takes its worst case, with no time actually passing."""
    if SCRIPT_WORST_CASE_S >= timeout:
        raise mp.subprocess.TimeoutExpired(argv, timeout)
    return mp.subprocess.CompletedProcess(argv, 0, "MAC_PREMERGE=pass waited=900\n")


real_run, mp.subprocess.run = mp.subprocess.run, slow_script
try:
    code, output = mp._run(["mac_premerge.py"], {})
finally:
    mp.subprocess.run = real_run
check((code, output) == (0, "MAC_PREMERGE=pass waited=900\n"), f"a worst-case run is not cut off: {(code, output)}")

# ---- Git Bash's ssh drops empty arguments: Windows' OpenSSH goes first when it exists ----
with tempfile.TemporaryDirectory() as td:
    native = Path(td) / "System32" / "OpenSSH"
    native.mkdir(parents=True)
    base = {"SystemRoot": td, "Path": "git-usr-bin"}
    check(mp.native_ssh_first(base) == base, "no Windows OpenSSH: the PATH is left alone")
    (native / "ssh.exe").write_text("", encoding="utf-8")
    check(mp.native_ssh_first(base)["Path"].split(mp.os.pathsep) == [str(native), "git-usr-bin"],
          "Windows OpenSSH is put ahead of the inherited PATH")

_h.report_and_exit("mac_premerge_check")
