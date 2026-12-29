"""The nightly full run of the design-review browser suite, and the one issue a red run files.

    <venv python> .claude/skills/design-review-nightly/nightly.py [--dry-run]

The merge gate runs only the smoke walks of `tests/e2e/design_review_browser/`; this runs every walk
(`GATE_FULL=1`, about 34 minutes) on the primary checkout's `main`. Exit `0` every walk passed, `1` a
walk failed (one issue is filed), `3` the run could not be established: not on `main`, a dirty tree, no
sibling Playwright, a walk that was skipped or only partly run, or a run past its ceiling. Exit `3` files
nothing and is never a pass. A green night closes the issue a red one opened.

One open issue at a time: `audit_issue.upsert_issue` keys it on a marker (`KIND`), so a second red night
edits the first night's issue. No model is involved, so the launcher calls this script directly.
"""
from __future__ import annotations

import argparse
import datetime
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
import audit_issue  # noqa: E402
import git_run  # noqa: E402
from acceptance.shared import SKIP_EXIT  # noqa: E402
from check_harness import PARTLY_EXIT  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402

SUITE = REPO / "tests" / "e2e" / "design_review_browser" / "test_design_review_browser.py"
KIND = "design-review-browser-nightly"
TITLE = "design-review browser suite: nightly full run is red"
LABEL = "bug"
# The full run takes about 34 minutes; this only ends a run that would never end.
CEILING_S = 120 * 60
EXIT_GREEN, EXIT_RED, EXIT_UNKNOWN = 0, 1, 3
BODY_TAIL_LINES = 60

Runner = Callable[[], Tuple[Optional[int], str]]


def run_suite() -> Tuple[Optional[int], str]:
    """The full suite's exit code (None past the ceiling) and its output."""
    env = {**os.environ, "GATE_FULL": "1", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    try:
        proc = subprocess.run([sys.executable, str(SUITE)], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=CEILING_S, env=env, cwd=str(REPO), creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        return None, out
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def not_on_main() -> Optional[str]:
    """Why this tree is not a clean `main`, or None. The nightly proves main, not whatever is checked out."""
    branch = git_run.run_git(["-C", str(REPO), "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    if branch != "main":
        return f"the checkout is on {branch or 'an unreadable branch'}, not main"
    if git_run.run_git(["-C", str(REPO), "status", "--porcelain"]).stdout.strip():
        return "the checkout has uncommitted changes"
    return None


def issue_body(code: int, output: str, commit: str, today: str) -> str:
    tail = "\n".join(output.strip().splitlines()[-BODY_TAIL_LINES:])
    return (
        f"The nightly full run of the design-review browser suite failed on {today} (commit `{commit}`, exit {code}).\n\n"
        "A failure here skews the design review's findings; it never breaks an app. Reproduce with "
        "`GATE_FULL=1` and the suite file `tests/e2e/design_review_browser/test_design_review_browser.py`, run from the repo root.\n\n"
        f"```\n{tail}\n```\n\n"
        "Kept open while the suite is red: a later red night edits this issue, a green night closes it.\n"
    )


def decide(code: Optional[int]) -> Tuple[int, str]:
    """(nightly exit, one-line verdict) for the suite's exit. Only a clean exit is green; anything unestablished is exit 3."""
    if code is None:
        return EXIT_UNKNOWN, f"not confirmed: no end within {CEILING_S // 60} min, the run was ended"
    if code == 0:
        return EXIT_GREEN, "green: every walk ran and passed"
    if code in (PARTLY_EXIT, SKIP_EXIT):
        return EXIT_UNKNOWN, f"not confirmed: the suite reported walks it did not run (exit {code}); a skipped walk is not a pass"
    return EXIT_RED, f"red: the suite failed (exit {code})"


def main(argv: Optional[List[str]] = None, runner: Runner = run_suite) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Nightly full run of the design-review browser suite")
    parser.add_argument("--dry-run", action="store_true", help="print what would be filed, write nothing to GitHub")
    opts = parser.parse_args(argv)
    why = not_on_main()
    if why:
        print(f"❓ not confirmed: {why}; the nightly runs the primary checkout on a clean main only", flush=True)
        return EXIT_UNKNOWN
    repo = git_run.origin_slug(REPO)
    if not repo:
        print("❓ not confirmed: no origin remote to name the repo", flush=True)
        return EXIT_UNKNOWN
    code, output = runner()
    exit_code, verdict = decide(code)
    print(output.strip().splitlines()[-1] if output.strip() else "(no output)", flush=True)
    print(f"{'✅' if exit_code == EXIT_GREEN else '❌' if exit_code == EXIT_RED else '❓'} {verdict}", flush=True)
    if exit_code == EXIT_UNKNOWN:
        return exit_code
    commit = git_run.run_git(["-C", str(REPO), "rev-parse", "--short", "HEAD"]).stdout.strip()
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    if exit_code == EXIT_RED:
        body = issue_body(int(code or 0), output, commit, today)
        if opts.dry_run:
            print("\n".join(audit_issue.dry_run_lines(repo, KIND, TITLE, body)))
        else:
            print(f"filed: {audit_issue.upsert_issue(repo, KIND, TITLE, body, LABEL)}", flush=True)
    elif not opts.dry_run:
        audit_issue.cmd_close(repo, KIND, f"The nightly full run passed on {today} (commit `{commit}`).")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
