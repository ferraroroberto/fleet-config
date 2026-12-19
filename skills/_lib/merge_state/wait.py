"""Wait out a transient PR merge state, then say whether the merge can go ahead.

`/issue-finish` runs `gh pr merge`. GitHub computes a PR's mergeability
asynchronously, so for a moment after a push, a base-branch move or a PR
creation `mergeable` and `mergeStateStatus` read `UNKNOWN`. Probed on a
throwaway PR: `gh pr merge` in that window can exit 1 with
`GraphQL: Pull Request has merge conflicts` for a PR that settles to
`MERGEABLE`, so the refusal text cannot tell a conflict from a state not yet
computed. A real conflict reads `CONFLICTING`/`DIRTY` once settled, with a
different message. The signal is therefore `gh pr view`, never the merge error.

  merge_state/wait.py <PR> [--repo OWNER/NAME]

prints one `MERGE_STATE=` line (stderr carries one `MERGE_WAIT=` line per poll):

  MERGE_STATE=merged     the PR is already merged.
  MERGE_STATE=ready      mergeable and nothing blocks it: run `gh pr merge` again.
  MERGE_STATE=blocked    terminal (conflict, closed, draft, behind, a failing or
                         missing required check); `reason=` names it.
  MERGE_STATE=transient  still settling after the whole wait (`reason=` says so).
  MERGE_STATE=unknown    `gh` could not answer, or the answer could not be read.

Exit 0 for merged/ready, 1 for blocked/transient, 3 for unknown. This script
never calls `gh pr merge` itself: the merge stays a visible command so the
visual-proof merge guard still sees it.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import git_run  # noqa: E402

POLL_SECONDS = 15.0
# GitHub settles mergeability within seconds and a starting CI run within a minute or two; ten minutes
# is room for a slow runner queue and still ends inside a lane's own watchdog.
WAIT_SECONDS = 600.0
GH_TIMEOUT_SECONDS = 60
VIEW_FIELDS = "state,isDraft,mergeable,mergeStateStatus,statusCheckRollup"

# CheckRun `status` and StatusContext `state` values for a check that has not finished.
_PENDING = frozenset({"QUEUED", "IN_PROGRESS", "PENDING", "WAITING", "REQUESTED", "EXPECTED"})
# Merge states the PR can be merged from: CLEAN, UNSTABLE (a failing check that is not required) and HAS_HOOKS.
_MERGEABLE_STATUSES = frozenset({"CLEAN", "UNSTABLE", "HAS_HOOKS"})

Gh = Callable[[List[str]], subprocess.CompletedProcess]


class Unknown(Exception):
    """`gh` could not answer."""


def _checks_pending(view: Dict[str, Any]) -> bool:
    for check in view.get("statusCheckRollup") or []:
        if str(check.get("status") or check.get("state") or "").upper() in _PENDING:
            return True
    return False


def classify(view: Dict[str, Any]) -> Tuple[str, str]:
    """`(verdict, reason)` for one `gh pr view` reading: merged, ready, blocked or transient."""
    state = str(view.get("state") or "").upper()
    if state == "MERGED":
        return "merged", ""  # checked first: a merged PR reads mergeStateStatus UNKNOWN
    if state == "CLOSED":
        return "blocked", "the PR is closed"
    if view.get("isDraft"):
        return "blocked", "the PR is a draft"
    mergeable = str(view.get("mergeable") or "").upper()
    status = str(view.get("mergeStateStatus") or "").upper()
    if mergeable == "CONFLICTING" or status == "DIRTY":
        return "blocked", "merge conflict with the base branch"
    if mergeable == "UNKNOWN" or status == "UNKNOWN" or not status:
        return "transient", "GitHub has not computed the merge state yet"
    if status in _MERGEABLE_STATUSES:
        return "ready", ""
    if status == "BEHIND":
        return "blocked", "the branch is behind its base"
    if status == "BLOCKED":
        # A required check that is still starting blocks exactly like one that failed.
        if _checks_pending(view):
            return "transient", "a required check is still running"
        return "blocked", "a required check failed or a required review is missing"
    return "blocked", f"merge state {status}"


def read_view(pr: str, repo: str, gh: Gh) -> Dict[str, Any]:
    args = ["pr", "view", pr, "--json", VIEW_FIELDS]
    if repo:
        args += ["--repo", repo]
    try:
        res = gh(args)
    except FileNotFoundError as exc:
        raise Unknown("gh not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise Unknown("gh pr view timed out") from exc
    if res.returncode != 0:
        raise Unknown(f"gh pr view failed: {(res.stderr or res.stdout or 'no detail').strip().splitlines()[0][:200]}")
    try:
        data = json.loads(res.stdout or "")
    except ValueError as exc:
        raise Unknown("unparseable gh pr view output") from exc
    if not isinstance(data, dict):
        raise Unknown("gh pr view output was not an object")
    return data


def wait(
    pr: str, repo: str = "", gh: Optional[Gh] = None, *,
    sleep: Optional[Callable[[float], None]] = None, clock: Optional[Callable[[], float]] = None,
    wait_seconds: Optional[float] = None, poll_seconds: Optional[float] = None,
) -> Tuple[str, str]:
    """`(verdict, reason)`, polling while the merge state is transient and for no other state."""
    gh = gh or (lambda args: git_run.run_gh(args, timeout=GH_TIMEOUT_SECONDS))
    # Resolved here, not as defaults, so a test can swap the module's constants and the clock.
    sleep, clock = sleep or time.sleep, clock or time.monotonic
    wait_seconds = WAIT_SECONDS if wait_seconds is None else wait_seconds
    poll_seconds = POLL_SECONDS if poll_seconds is None else poll_seconds
    deadline = clock() + wait_seconds
    # request-budget-exempt: a bounded one-shot CLI wait on GitHub's own computation, not a UI poll
    while True:
        verdict, reason = classify(read_view(pr, repo, gh))
        if verdict != "transient":
            return verdict, reason
        if clock() >= deadline:
            return verdict, f"{reason}; still transient after {int(wait_seconds)}s"
        print(f"MERGE_WAIT={reason}; checking again in {int(poll_seconds)}s", file=sys.stderr, flush=True)
        sleep(poll_seconds)


def cmd_wait(args: argparse.Namespace, gh: Optional[Gh] = None) -> int:
    try:
        verdict, reason = wait(args.pr, args.repo, gh)
    except Unknown as exc:
        print(f"MERGE_STATE=unknown reason={exc}")
        return 3
    print(f"MERGE_STATE={verdict}" + (f" reason={reason}" if reason else ""))
    return 0 if verdict in ("merged", "ready") else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pr", help="PR number, URL or branch")
    parser.add_argument("--repo", default="", help="OWNER/NAME; default is the checkout's remote")
    return cmd_wait(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
