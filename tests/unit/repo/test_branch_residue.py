"""Tests for skills/_lib/branch_residue.py (fleet-config#1516).

The teardown branch report decides which leftover branches are *provably*
landed. The rule is positive proof only: the linked issue is closed AND the tip
is proven merged AND no open PR has the head. These checks pin that rule and,
above all, the ways it must refuse:

  * landed -- a squash-merged tip and an ancestor tip, local and remote, with
    the proof in the reason; a tip that is its own merged PR's recorded head
    even after main edited the same lines (fleet-config#1871);
  * never landed -- closed issue but unmerged work, a squash later edited on the
    same lines (conservative), an open issue (a fresh empty branch is trivially
    an ancestor), an open PR, a checked-out branch, the default branch, a name
    with no issue number;
  * unknown, its own state -- a PR number, a failed issue lookup, a failed PR
    lookup, a remote tip whose object is not local, a failed `ls-remote`;
  * report-only -- no ref and no folder changes by running the report;
  * orphan `<repo>-wt-*` folders: unregistered ones reported, registered ones
    and look-alike names ignored.

The `--delete` half is `tests/unit/residue/test_branch_residue_delete.py` and `test_branch_residue_superseded.py`.

Real throwaway git repos (bare origin + clone), `gh` lookups injected, nothing
outside a temp dir and no live repo's branches read or written.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/unit/repo/test_branch_residue.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import branch_residue as br  # noqa: E402
import worktree_residue as wr  # noqa: E402
from fleet_core import fleet_repo_scan as fleet_registry  # noqa: E402
from residue import gh_lookups as brg  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from residue_delete_fixtures import STALL_DUMP_AFTER_S, cls_of, table  # noqa: E402
from residue_fixtures import make_origin_and_primary  # noqa: E402

_h = CheckHarness()
check = _h.check

_h.arm_stall_dump(STALL_DUMP_AFTER_S)


# ---- pure core ----------------------------------------------------------

def cr(**over):
    base = dict(is_default=False, checked_out=False, issue=7, issue_state="closed", tip_readable=True,
                merged=True, merged_how="ancestor of origin/main", open_pr=False)
    base.update(over)
    return br.classify_ref(**base)[0]


check(br.branch_issue("fix/28-terminal-reconnect") == 28 and br.branch_issue("feat/9") == 9,
      "branch_issue: <type>/<N>-slug and <type>/<N> carry the number")
check(br.branch_issue("main") is None and br.branch_issue("housekeeping-2026") is None
      and br.branch_issue("feat/no-number") is None and br.branch_issue("feat/12x-thing") is None,
      "branch_issue: names without a leading issue number have none")

check(cr() == br.LANDED, "classify: closed issue + proven merged + no open PR is landed")
check(cr(is_default=True) == br.DEFAULT and cr(checked_out=True) == br.CHECKED_OUT,
      "classify: default and checked-out are decided before anything else")
check(cr(is_default=True, checked_out=True, issue=None) == br.DEFAULT, "classify: default outranks checked-out")
check(cr(issue=None, issue_state=None) == br.NO_ISSUE, "classify: no issue number is no-issue, never landed")
check(cr(issue_state="open") == br.OPEN_ISSUE, "classify: an open issue is never landed even when the tip is merged")
check(cr(issue_state=None) == br.UNKNOWN, "classify: an unestablished issue state is unknown")
check(cr(tip_readable=False, merged=None) == br.UNKNOWN, "classify: an unreadable tip is unknown")
check(cr(merged=None) == br.UNKNOWN, "classify: an unestablished merge proof is unknown")
check(cr(merged=False) == br.UNLANDED, "classify: closed issue but unmerged is unlanded")
check(cr(open_pr=None) == br.UNKNOWN, "classify: an unestablished PR lookup is unknown, not landed")
check(cr(open_pr=True) == br.OPEN_PR, "classify: an open PR on a merged tip is open-pr")

rows = [br.Row(br.Ref("a", "local", "0" * 40), 1, c, "") for c in
        (br.LANDED, br.LANDED, br.UNLANDED, br.UNKNOWN, br.DEFAULT, br.CHECKED_OUT, br.NO_ISSUE, br.OPEN_ISSUE, br.OPEN_PR)]
check(br.summarize(rows) == {"landed": 2, "superseded": 0, "unlanded": 1, "keep": 5, "unknown": 1},
      "summarize: unknown is counted on its own, never folded into landed or keep")
check(br.summarize([br.Row(br.Ref("a", "local", "0" * 40), 1, br.SUPERSEDED, "")])["superseded"] == 1,
      "summarize: superseded has its own count")

# superseded: a tip not landed on the default branch but contained in another branch's merged PR.
check(cr(merged=False, superseded=True) == br.SUPERSEDED, "classify: unmerged but contained in a superseding merge is superseded")
check(cr(merged=False, superseded=False) == br.UNLANDED, "classify: unmerged with no superseding merge stays unlanded")
check(cr(merged=False, superseded=None) == br.UNKNOWN, "classify: an unestablished supersede proof is unknown, never superseded")
check(cr(merged=False, superseded=True, open_pr=True) == br.OPEN_PR and cr(merged=False, superseded=True, open_pr=None) == br.UNKNOWN,
      "classify: a superseded tip still needs a proven absence of an open PR")
check(cr(merged=False, superseded=True, issue_state="open") == br.OPEN_ISSUE,
      "classify: an open issue is never superseded")
check(br.DELETABLE == (br.LANDED, br.SUPERSEDED), "delete: landed and superseded are the only deletable classes")

# own merged PR: a tip the merge proof cannot see is landed when it is its own merged PR's head.
check(cr(merged=False, superseded=False, own_pr=True, own_pr_how="own PR #9") == br.LANDED,
      "classify: an unmerged-looking tip that is its own merged PR's head is landed")
check(br.classify_ref(is_default=False, checked_out=False, issue=7, issue_state="closed", tip_readable=True, merged=False,
                      merged_how="conflicts", open_pr=False, superseded=False, own_pr=True, own_pr_how="own PR #9 x")[1]
      == "issue #7 closed; own PR #9 x", "classify: an own-PR landing carries the own-PR proof as its reason")
check(cr(merged=False, superseded=False, own_pr=False) == br.UNLANDED, "classify: no own merged PR at this tip stays unlanded")
check(cr(merged=False, superseded=False, own_pr=None) == br.UNKNOWN, "classify: a failed own-PR lookup is unknown, never unlanded or landed")
check(cr(merged=False, superseded=False, own_pr=True, open_pr=True) == br.OPEN_PR
      and cr(merged=False, superseded=False, own_pr=True, open_pr=None) == br.UNKNOWN,
      "classify: an own-PR landing still needs a proven absence of an open PR")
# the own-PR proof needs no issue: a ref named for another repo's issue is judged on its PR alone.
for state in (None, "open"):
    check(cr(issue_state=state, merged=None, tip_readable=False, own_pr=True, own_pr_how="own PR #9") == br.LANDED,
          f"classify: an own-PR landing holds whatever the issue lookup says (issue_state={state})")
    check(cr(issue_state=state, own_pr=True, open_pr=True) == br.OPEN_PR
          and cr(issue_state=state, own_pr=True, open_pr=None) == br.UNKNOWN,
          f"classify: an own-PR landing past an unclosed issue still needs a proven absence of an open PR (issue_state={state})")
check(br.classify_ref(is_default=False, checked_out=False, issue=7, issue_state=None, tip_readable=True, merged=None,
                      merged_how="", open_pr=False, own_pr=True, own_pr_how="own PR #9 x")[1]
      == "own PR #9 x (issue #7 not consulted)", "classify: an own-PR landing past an unclosed issue says the issue was not consulted")
check(cr(issue_state=None, own_pr=False) == br.UNKNOWN and cr(issue_state=None, own_pr=None) == br.UNKNOWN,
      "classify: no own merged PR and no issue state stays unknown")
check(cr(issue_state="open", own_pr=False) == br.OPEN_ISSUE and cr(issue_state="open", own_pr=None) == br.OPEN_ISSUE,
      "classify: an open issue without an own-PR landing stays open-issue")
check(cr(is_default=True, issue_state=None, own_pr=True) == br.DEFAULT and cr(checked_out=True, issue_state=None, own_pr=True) == br.CHECKED_OUT
      and cr(issue=None, issue_state=None, own_pr=True) == br.NO_ISSUE,
      "classify: the own-PR proof never outranks default, checked-out or no-issue")
check(brg.parse_own_prs("9\t" + "a" * 40 + "\tmain\t2026-11-05T10:00:00Z\n") == [br.OwnPr(9, "a" * 40, "main", "2026-11-05T10:00:00Z")]
      and brg.parse_own_prs("") == [], "parse_own_prs: TSV rows parse, an empty answer is no PRs")
check(brg.parse_own_prs("9\t" + "a" * 40 + "\tmain\t\n") is None and brg.parse_own_prs("9\t\tmain\t2026\n") is None
      and brg.parse_own_prs("x\ty\n") is None,
      "parse_own_prs: a row without a merge time or head sha, or with a bad shape, makes the lookup unknown")
check(brg.parse_closing_prs("7\tfeat/7-v2\tmain\t" + "a" * 40 + "\n") == [br.ClosingPr(7, "feat/7-v2", "main", "a" * 40)]
      and brg.parse_closing_prs("") == [], "parse_closing_prs: TSV rows parse, an empty answer is no PRs")
check(brg.parse_closing_prs("7\tfeat/7-v2\tmain\t\n") is None and brg.parse_closing_prs("x\ty\n") is None,
      "parse_closing_prs: a row without a merge sha or with a bad shape makes the lookup unknown")

check(wr.classify_orphan(True, True)[0] == "orphan-with-git-file"
      and wr.classify_orphan(False, True)[0] == "orphan-has-content"
      and wr.classify_orphan(False, False)[0] == "orphan-empty"
      and wr.classify_orphan(False, None)[0] == br.UNKNOWN,
      "classify_orphan: .git entry, content, empty, and unreadable are four distinct classes")


# ---- real git fixtures --------------------------------------------------

base, origin, primary, git, commit = make_origin_and_primary("br")


def squash(name: str, filename: str) -> None:
    """A branch with one commit, pushed, then the same content landed on main as a separate commit."""
    git(primary, "checkout", "-q", "-b", name, "main")
    commit(primary, filename, f"{name}\n", f"work on {name}")
    git(primary, "push", "-q", "origin", name)
    git(primary, "checkout", "-q", "main")
    commit(primary, filename, f"{name}\n", f"squash of {name}")
    git(primary, "push", "-q", "origin", "main")


# Cut before main moves: an ancestor, and a fresh branch for a still-open issue.
git(primary, "branch", "feat/11-ancestor", "main")
git(primary, "branch", "feat/14-fresh", "main")
git(primary, "push", "-q", "origin", "feat/11-ancestor", "feat/14-fresh")

squash("feat/10-squashed", "s10.txt")
squash("feat/15-openpr", "s15.txt")
squash("feat/16-checkedout", "s16.txt")
squash("feat/17-pr-number", "s17.txt")
squash("feat/19-ahead", "s19.txt")

# Closed issue, work never merged.
git(primary, "checkout", "-q", "-b", "feat/12-unmerged", "main")
commit(primary, "u12.txt", "unshipped\n", "unshipped work")
git(primary, "push", "-q", "origin", "feat/12-unmerged")
git(primary, "checkout", "-q", "main")

# Closed issue, edited on the same line main later changed: not provable.
git(primary, "checkout", "-q", "-b", "feat/13-conflict", "main")
commit(primary, "a.txt", "branch edit\n", "edit a")
git(primary, "push", "-q", "origin", "feat/13-conflict")
git(primary, "checkout", "-q", "main")
commit(primary, "a.txt", "main edit\n", "later edit of the same line")
git(primary, "push", "-q", "origin", "main")

# The local tip is ahead of the landed remote tip.
git(primary, "checkout", "-q", "feat/19-ahead")
commit(primary, "extra19.txt", "local only\n", "local extra")
git(primary, "checkout", "-q", "main")

git(primary, "checkout", "-q", "-b", "housekeeping-2026", "main")  # local only, no issue number, one unshipped commit
commit(primary, "h2026.txt", "unshipped\n", "unshipped housekeeping")
git(primary, "checkout", "-q", "main")


def recut(old: str, old_files: dict, shipped: dict) -> str:
    """`old` carries `old_files`, never merged; a re-cut's squash lands `shipped` on main. Returns that merge sha."""
    git(primary, "checkout", "-q", "-b", old, "main")
    for fname, text in old_files.items():
        commit(primary, fname, text, f"{old}: {fname}")
    git(primary, "push", "-q", "origin", old)
    git(primary, "checkout", "-q", "main")
    for fname, text in shipped.items():
        (primary / fname).write_text(text, encoding="utf-8")
        git(primary, "add", fname)
    git(primary, "commit", "-q", "-m", f"squash of the re-cut of {old}")
    git(primary, "push", "-q", "origin", "main")
    return git(primary, "rev-parse", "HEAD")


# A -v2 re-cut shipped this branch's work plus more; main then edited the same file after the merge.
m30 = recut("feat/30-first-cut", {"v30.txt": "shipped\n"}, {"v30.txt": "shipped\n", "w30.txt": "more\n"})
commit(primary, "v30.txt", "edited after the merge\n", "later edit of v30")
git(primary, "push", "-q", "origin", "main")
# The re-cut shipped one of the branch's two files: one hunk never landed.
m31 = recut("feat/31-partial", {"p31a.txt": "a\n", "p31b.txt": "b\n"}, {"p31a.txt": "a\n"})
# Shipped like 30, but each case below withholds one fact the proof needs.
m32 = recut("feat/32-lookup-fails", {"v32.txt": "x\n"}, {"v32.txt": "x\n"})
commit(primary, "v32.txt", "later\n", "later edit of v32")
m33 = recut("feat/33-merge-missing", {"v33.txt": "x\n"}, {"v33.txt": "x\n"})
commit(primary, "v33.txt", "later\n", "later edit of v33")
m34 = recut("feat/34-other-base", {"v34.txt": "x\n"}, {"v34.txt": "x\n"})
commit(primary, "v34.txt", "later\n", "later edit of v34")
git(primary, "push", "-q", "origin", "main")
# A commit carrying the content but never on main (a PR merged into another base branch).
git(primary, "checkout", "-q", "-b", "side-35", "main")
commit(primary, "v35.txt", "x\n", "side copy")
m35_off = git(primary, "rev-parse", "HEAD")
git(primary, "checkout", "-q", "-b", "feat/35-off-default", "main")
commit(primary, "v35.txt", "x\n", "35 work")
git(primary, "push", "-q", "origin", "feat/35-off-default")
git(primary, "checkout", "-q", "main")
git(primary, "branch", "-D", "side-35")
m36 = recut("feat/36-own-pr", {"v36.txt": "x\n"}, {"v36.txt": "x\n"})
commit(primary, "v36.txt", "later\n", "later edit of v36")
git(primary, "push", "-q", "origin", "main")
tip36 = git(primary, "rev-parse", "feat/36-own-pr")
# Own PR squash-merged, main then edited the same lines, so the merge proof conflicts.
recut("feat/37-own-then-pushed", {"v37.txt": "x\n"}, {"v37.txt": "x\n"})
pr37_head = git(primary, "rev-parse", "feat/37-own-then-pushed")
git(primary, "checkout", "-q", "feat/37-own-then-pushed")
commit(primary, "late37.txt", "after the merge\n", "pushed after the PR merged")
git(primary, "push", "-q", "origin", "feat/37-own-then-pushed")
git(primary, "checkout", "-q", "main")
recut("feat/38-own-lookup-fails", {"v38.txt": "x\n"}, {"v38.txt": "x\n"})
recut("feat/39-own-other-base", {"v39.txt": "x\n"}, {"v39.txt": "x\n"})
for fname in ("v37.txt", "v38.txt", "v39.txt"):
    commit(primary, fname, "later\n", f"later edit of {fname}")
git(primary, "push", "-q", "origin", "main")
OWN = {
    "feat/36-own-pr": [br.OwnPr(236, tip36, "main", "2026-11-05T10:00:00Z")],
    "feat/37-own-then-pushed": [br.OwnPr(237, pr37_head, "main", "2026-11-05T10:00:00Z")],
    "feat/39-own-other-base": [br.OwnPr(239, git(primary, "rev-parse", "feat/39-own-other-base"), "release",
                                        "2026-11-05T10:00:00Z")],
}


def own(name: str):
    return None if name == "feat/38-own-lookup-fails" else list(OWN.get(name, []))

CLOSING = {
    30: [br.ClosingPr(130, "feat/30-second-cut", "main", m30)],
    31: [br.ClosingPr(131, "feat/31-second-cut", "main", m31)],
    33: [br.ClosingPr(133, "feat/33-second-cut", "main", "f" * 40)],
    34: [br.ClosingPr(134, "feat/34-second-cut", "release", m34)],
    35: [br.ClosingPr(135, "feat/35-second-cut", "main", m35_off)],
    # The branch's own merged PR is never a supersede candidate, even when its merge contains the tip.
    36: [br.ClosingPr(136, "feat/36-own-pr", "main", m36)],
}


def closing(n: int):
    return None if n == 32 else list(CLOSING.get(n, []))


git(primary, "fetch", "-q", "origin")

wt16 = base / "alpha-wt-16"
git(primary, "worktree", "add", "-q", str(wt16), "feat/16-checkedout")

ISSUES = {10: "closed", 11: "closed", 12: "closed", 13: "closed", 14: "open", 15: "closed", 16: "closed",
          18: "closed", 19: "closed", 30: "closed", 31: "closed", 32: "closed", 33: "closed", 34: "closed",
          35: "closed", 36: "closed", 37: "closed", 38: "closed", 39: "closed"}  # 17 is a PR number: the lookup yields None
lookups: list = []


def issue_state(n: int):
    lookups.append(n)
    return ISSUES.get(n)


def report(prs=lambda: {"feat/15-openpr"}, fetch=False, repo=primary):
    lookups.clear()
    return br.build_report(repo, fetch=fetch, issue_state_fn=issue_state, open_pr_heads_fn=prs, closing_prs_fn=closing,
                           own_prs_fn=own)


def snapshot() -> tuple:
    return (git(primary, "for-each-ref", "refs/"), git(primary, "ls-remote", "--heads", "origin"),
            git(primary, "worktree", "list", "--porcelain"), sorted(p.name for p in base.iterdir()))


before = snapshot()
rep = report()
t = table(rep)

check(cls_of(t, "feat/10-squashed") == br.LANDED and cls_of(t, "feat/10-squashed", "remote") == br.LANDED,
      f"landed: a squash-merged branch with a closed issue is landed, local and remote (got {t.get(('feat/10-squashed', 'local'))})")
check("squash-merged" in t[("feat/10-squashed", "local")][1] and "issue #10 closed" in t[("feat/10-squashed", "local")][1],
      "landed: the reason carries the proof and the issue")
check(cls_of(t, "feat/11-ancestor") == br.LANDED and "ancestor" in t[("feat/11-ancestor", "local")][1],
      "landed: an ancestor tip with a closed issue is landed via the ancestor proof")
check(cls_of(t, "feat/12-unmerged") == br.UNLANDED and cls_of(t, "feat/12-unmerged", "remote") == br.UNLANDED,
      "unlanded: closed issue but unmerged work is never landed")
check(cls_of(t, "feat/13-conflict") == br.UNLANDED,
      "unlanded: a branch conflicting with later main is not proven landed -- conservative")
check(cls_of(t, "feat/14-fresh") == br.OPEN_ISSUE and cls_of(t, "feat/14-fresh", "remote") == br.OPEN_ISSUE,
      "open-issue: a fresh branch (trivially an ancestor) for an open issue is never landed")
check(cls_of(t, "feat/15-openpr") == br.OPEN_PR and cls_of(t, "feat/15-openpr", "remote") == br.OPEN_PR,
      "open-pr: a landed-looking branch with an open PR is not landed")
check(cls_of(t, "feat/16-checkedout") == br.CHECKED_OUT and cls_of(t, "feat/16-checkedout", "remote") == br.CHECKED_OUT,
      "checked-out: a branch checked out in a linked worktree is left alone, local and remote")
check(16 not in lookups, "checked-out: no issue lookup is spent on a ref decided before it")
check(cls_of(t, "main") == br.DEFAULT and cls_of(t, "main", "remote") == br.DEFAULT, "default: main is never touched")
check(cls_of(t, "housekeeping-2026") == br.NO_ISSUE, "no-issue: a name without an issue number is never landed")
check(cls_of(t, "feat/17-pr-number") == br.UNKNOWN and cls_of(t, "feat/17-pr-number", "remote") == br.UNKNOWN,
      "unknown: an issue number the lookup cannot resolve (a PR number) is unknown, never landed")
check(cls_of(t, "feat/19-ahead") == br.UNLANDED and cls_of(t, "feat/19-ahead", "remote") == br.LANDED,
      "per-tip: a local branch ahead of its landed remote tip is judged separately")
check(cls_of(t, "feat/30-first-cut") == br.SUPERSEDED and cls_of(t, "feat/30-first-cut", "remote") == br.SUPERSEDED,
      f"superseded: a first cut whose re-cut shipped it, then edited on main, is superseded (got {t.get(('feat/30-first-cut', 'local'))})")
check("PR #130" in t[("feat/30-first-cut", "local")][1] and m30[:7] in t[("feat/30-first-cut", "local")][1],
      "superseded: the reason names the superseding PR and its merge commit")
check(cls_of(t, "feat/31-partial") == br.UNLANDED and cls_of(t, "feat/31-partial", "remote") == br.UNLANDED,
      "superseded: a branch with one hunk the re-cut never shipped stays unlanded")
check(cls_of(t, "feat/32-lookup-fails") == br.UNKNOWN and "could not list" in t[("feat/32-lookup-fails", "local")][1],
      "superseded: a failed closing-PR lookup is unknown, never superseded or unlanded")
check(cls_of(t, "feat/33-merge-missing") == br.UNKNOWN and "not present locally" in t[("feat/33-merge-missing", "local")][1],
      "superseded: a superseding merge commit missing locally is unknown")
check(cls_of(t, "feat/34-other-base") == br.UNLANDED, "superseded: a PR based on another branch is never a candidate")
check(cls_of(t, "feat/35-off-default") == br.UNLANDED,
      "superseded: a merge commit that is not on the default branch is never a candidate")
check(cls_of(t, "feat/36-own-pr") == br.LANDED and cls_of(t, "feat/36-own-pr", "remote") == br.LANDED
      and "own PR #236" in t[("feat/36-own-pr", "local")][1] and tip36[:7] in t[("feat/36-own-pr", "local")][1],
      f"own-pr: a tip that is its own merged PR's head is landed though main edited the lines since, never superseded"
      f" (got {t.get(('feat/36-own-pr', 'local'))})")
check(cls_of(t, "feat/37-own-then-pushed") == br.UNLANDED and cls_of(t, "feat/37-own-then-pushed", "remote") == br.UNLANDED,
      "own-pr: one commit pushed after the PR merged keeps the branch unlanded")
check(cls_of(t, "feat/38-own-lookup-fails") == br.UNKNOWN and "could not list the merged PRs whose head is"
      in t[("feat/38-own-lookup-fails", "local")][1], "own-pr: a failed own-PR lookup is unknown")
check(cls_of(t, "feat/39-own-other-base") == br.UNLANDED, "own-pr: a merged PR into another base branch is never proof")
check(rep.verdict == br.VERDICT_COMPLETE and not rep.reason, f"report: a full read is complete (got {rep.verdict})")
check(snapshot() == before, "report-only: refs, remote refs, worktrees and sibling folders are byte-identical after the report")

# The PR lookup failing must not read as "no open PR".
t_nopr = table(report(prs=lambda: None))
check(cls_of(t_nopr, "feat/10-squashed") == br.UNKNOWN and cls_of(t_nopr, "feat/10-squashed", "remote") == br.UNKNOWN,
      "unknown: a failed PR lookup turns landed into unknown, not landed")
check(cls_of(t_nopr, "feat/12-unmerged") == br.UNLANDED, "unknown: a failed PR lookup does not disturb refs it never gates")

# A remote tip the primary never fetched cannot be proven.
beta = base / "beta"
git(base, "clone", "-q", str(origin), str(beta))
git(beta, "checkout", "-q", "-b", "fix/18-remote-only", "origin/main")
commit(beta, "r18.txt", "remote\n", "remote-only work")
git(beta, "push", "-q", "origin", "fix/18-remote-only")
t_unfetched = table(report(fetch=False))
check(cls_of(t_unfetched, "fix/18-remote-only", "remote") == br.UNKNOWN
      and "not present locally" in t_unfetched[("fix/18-remote-only", "remote")][1],
      "unknown: a remote tip whose object is not local is unknown")
t_fetched = table(report(fetch=True))
check(cls_of(t_fetched, "fix/18-remote-only", "remote") == br.UNLANDED,
      "control: after the fetch the same remote branch is judged on its content")

# ls-remote failing leaves the local half honest and the verdict partial.
git(primary, "remote", "set-url", "origin", str(base / "no-such-origin.git"))
rep_bad = report()
git(primary, "remote", "set-url", "origin", str(origin))
check(rep_bad.verdict == br.VERDICT_PARTIAL and any("remote branches not listed" in n for n in rep_bad.notes),
      "partial: a failed ls-remote is reported as partial with a note, never as an empty remote")
check(all(w == "local" for _, w in table(rep_bad)) and cls_of(table(rep_bad), "feat/10-squashed") == br.LANDED,
      "partial: the local half is still classified")

# An unreadable repo is unknown with a reason.
rep_none = br.build_report(base / "not-a-repo-dir", fetch=False, issue_state_fn=issue_state, open_pr_heads_fn=lambda: set(),
                           closing_prs_fn=closing, own_prs_fn=own)
check(rep_none.verdict == br.VERDICT_UNKNOWN and rep_none.reason and not rep_none.rows,
      "unknown: an unreadable repo has no rows and a reason, not an empty clean list")


# ---- orphan folders -------------------------------------------------------

(base / "alpha-wt-nav-41af40a").mkdir()                       # empty, non-numeric suffix
(base / "alpha-wt-full").mkdir()
(base / "alpha-wt-full" / "leftover.txt").write_text("x\n", encoding="utf-8")
(base / "alpha-wt-gitfile").mkdir()
(base / "alpha-wt-gitfile" / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
(base / "alpha-lite-wt-3").mkdir()                            # a different repo's worktree
(base / "alpha-wt-note.txt").write_text("a file, not a folder\n", encoding="utf-8")
(base / "beta-wt-1").mkdir()

orph = {Path(o.path).name: o.cls for o in report().orphans}
check(orph.get("alpha-wt-nav-41af40a") == "orphan-empty", f"orphans: an unregistered empty folder with a non-numeric suffix is reported (got {orph})")
check(orph.get("alpha-wt-full") == "orphan-has-content", "orphans: an unregistered folder with content is reported as such")
check(orph.get("alpha-wt-gitfile") == "orphan-with-git-file", "orphans: an unregistered folder with a .git entry is reported as such")
check("alpha-wt-16" not in orph, "orphans: a registered worktree is not an orphan")
check("alpha-lite-wt-3" not in orph and "beta-wt-1" not in orph and "alpha-wt-note.txt" not in orph,
      "orphans: another repo's worktree folder and a plain file are ignored")
check((base / "alpha-wt-full" / "leftover.txt").exists() and (base / "alpha-wt-nav-41af40a").exists(),
      "orphans: report-only, no folder is removed")
check({Path(o.path).name for o in br.orphans_report(primary).orphans} == set(orph),
      "orphans: the orphans-only report finds the same folders")
orph_from_wt = {Path(o.path).name for o in br.orphans_report(wt16).orphans}
check(orph_from_wt == set(orph), "orphans: run from a linked worktree, the primary's name is still the glob root")


# ---- CLI shape ---------------------------------------------------------------

def run_cli(*argv: str) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        br.main(list(argv))
    return buf.getvalue()


br_issue_state_real = br.make_gh_lookups
br.make_gh_lookups = lambda slug: (issue_state, lambda: set(), closing, own)  # keep the CLI run off the network
try:
    out = run_cli("branches", str(primary), "--no-fetch")
finally:
    br.make_gh_lookups = br_issue_state_real
lines = out.strip().splitlines()
check(any(ln.startswith("BRANCH=feat/10-squashed WHERE=local SHA=") and "CLASS=landed" in ln for ln in lines),
      f"cli: one BRANCH= line per ref with where, sha and class (got {out[:300]!r})")
check(lines[-1].startswith("VERDICT=") and any(ln.startswith("SUMMARY landed=") for ln in lines)
      and any(ln.startswith("ORPHAN=") for ln in lines) and any(ln.startswith("ORPHANS=") for ln in lines),
      "cli: ORPHAN, SUMMARY and VERDICT lines are present, VERDICT last")
out = run_cli("orphans", str(primary))
check("BRANCH=" not in out and "ORPHAN=" in out and "VERDICT=" not in out, "cli: orphans prints only the orphan section")
out = run_cli("branches", str(base / "missing"), "--no-fetch")
check(out.startswith("VERDICT=unknown") and "REASON=no such path" in out, "cli: a missing repo path is unknown, not clean")

# A bare fleet repo name resolves through the fleet list (fleet-config#1892). The list is a temp file
# via the env override, so the real machine-local registry is never read.
fleet_toml = base / "fleet-projects.toml"
fleet_toml.write_text(f'[Fleet-Name]\ncwd_prefix = "{primary.as_posix()}"\n[gone]\ncwd_prefix = "{(base / "gone").as_posix()}"\n',
                      encoding="utf-8")
os.environ[fleet_registry.PROJECTS_TOML_ENV_VAR] = str(fleet_toml)
br.make_gh_lookups = lambda slug: (issue_state, lambda: set(), closing, own)
try:
    by_path = run_cli("branches", str(primary), "--no-fetch")
    by_name = run_cli("branches", "fleet-name", "--no-fetch")
    out = run_cli("branches", "not-a-fleet-repo", "--no-fetch")
    out_gone = run_cli("branches", "gone", "--no-fetch")
    os.environ[fleet_registry.PROJECTS_TOML_ENV_VAR] = str(base / "no-such-fleet.toml")
    out_nolist = run_cli("branches", "fleet-name", "--no-fetch")
finally:
    br.make_gh_lookups = br_issue_state_real
    os.environ.pop(fleet_registry.PROJECTS_TOML_ENV_VAR, None)
check(by_name == by_path and by_name.strip().splitlines()[-1].startswith("VERDICT="),
      f"cli: a bare fleet repo name gives the same report as its path (got {by_name[:200]!r})")
check(out.startswith("VERDICT=unknown") and "REASON=no such path: not-a-fleet-repo" in out
      and "not a fleet repo name either" in out and "repo path" in out,
      f"cli: an unknown name is unknown and the message names both forms (got {out!r})")
check(out_gone.startswith("VERDICT=unknown") and "REASON=no such path" in out_gone and "gone" in out_gone,
      f"cli: a fleet name whose folder is missing is unknown (got {out_gone!r})")
check(out_nolist.startswith("VERDICT=unknown") and "fleet list unreadable" in out_nolist,
      f"cli: an unreadable fleet list is its own reason, not 'not a fleet repo' (got {out_nolist!r})")

# Concurrent lookups: prefetch asks from a thread pool, and every lookup is a gh or git spawn, so two
# threads that miss one key must still run its lookup once; otherwise the spawn count follows thread timing.
_THREADS = 8
_calls: list = []
_calls_guard = threading.Lock()
_second_caller = threading.Barrier(2)


def _fake_state(n: int) -> Optional[str]:
    with _calls_guard:
        _calls.append(n)
    try:
        # Returns at once when a second caller is already inside the lookup (the unguarded cache); with a
        # per-key lock no second caller can arrive, so the barrier breaks and this caller carries on alone.
        _second_caller.wait(0.5)
    except threading.BrokenBarrierError:
        pass
    return "closed"


_judge = br._Judge(Path(tempfile.gettempdir()), "origin/main", _fake_state, lambda: set(), lambda n: [], lambda name: [])
_start = threading.Barrier(_THREADS)


def _ask() -> None:
    _start.wait()
    _judge.state(7)


_threads = [threading.Thread(target=_ask) for _ in range(_THREADS)]
for _t in _threads:
    _t.start()
for _t in _threads:
    _t.join(10)
check(len(_calls) == 1 and _judge.state(7) == "closed",
      f"concurrent lookups: {_THREADS} threads asking for one issue state run the lookup once ({len(_calls)} runs)")


_h.report_and_exit("test_branch_residue")
