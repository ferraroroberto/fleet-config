"""Tests for `branch_residue.py branches --delete` on superseded refs and on refs landed by their own merged PR.

Run: `.venv/Scripts/python.exe tests/unit/residue/test_branch_residue_superseded.py`  (also invoked by tests/run_acceptance.py)
"""
# test-value-exempt: unit "branch_residue_superseded" is checks moved unchanged out of tests/unit/repo/test_branch_residue.py, to run beside it

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
import branch_residue as br  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from residue_delete_fixtures import (  # noqa: E402
    STALL_DUMP_AFTER_S,
    Fx,
    by_name,
    cli,
    cls_of,
    commit,
    fx_local,
    fx_remote,
    fx_report,
    git,
    make_fixture,
    table,
)

_h = CheckHarness()
check = _h.check
_h.arm_stall_dump(STALL_DUMP_AFTER_S)

# S6: superseded refs are deleted like landed ones, under the same fresh re-judge.
def add_superseded(f: Fx, n: int) -> str:
    """`feat/<n>-first-cut`, pushed, whose re-cut squash shipped it before main edited the file again."""
    name, fname = f"feat/{n}-first-cut", f"v{n}.txt"
    git(f.primary, "checkout", "-q", "-b", name, "main")
    commit(f.primary, fname, "shipped\n", f"first cut {n}")
    git(f.primary, "push", "-q", "origin", name)
    git(f.primary, "checkout", "-q", "main")
    commit(f.primary, fname, "shipped\n", f"squash of the re-cut of {n}")
    merge = git(f.primary, "rev-parse", "HEAD")
    commit(f.primary, fname, "reworked\n", f"later edit of {fname}")
    git(f.primary, "push", "-q", "origin", "main")
    f.issues[n] = "closed"
    f.closing[n] = [br.ClosingPr(200 + n, f"feat/{n}-second-cut", "main", merge)]
    return name


f7 = make_fixture("superseded")
s28, s29 = add_superseded(f7, 28), add_superseded(f7, 29)
rep7 = fx_report(f7)
t7 = table(rep7)
check(all(cls_of(t7, n, w) == br.SUPERSEDED for n in (s28, s29) for w in ("local", "remote")),
      f"superseded fixture: both first cuts are superseded, local and remote (got {t7.get((s28, 'local'))})")
git(f7.primary, "checkout", "-q", s29)
commit(f7.primary, "late29.txt", "late\n", "late local work on a superseded branch")
git(f7.primary, "checkout", "-q", "main")
o7 = br.delete_landed(f7.primary, rep7, f7.factory, remote=True)
o7l, o7r = by_name(o7, "local"), by_name(o7, "remote")
check(o7l[s28].action == "deleted" and o7r[s28].action == "deleted" and s28 not in fx_local(f7) and s28 not in fx_remote(f7),
      "superseded: a sweep deletes a superseded ref, local and remote")
check("PR #228" in o7l[s28].detail and f"RESTORE=git branch {s28} " in "\n".join(br.render_outcomes(o7)),
      "superseded: the delete prints the supersede proof and a restore command")
check(o7l[s29].action == "skipped" and "tip moved since the report" in o7l[s29].detail and s29 in fx_local(f7),
      "superseded: a local tip that moved after the report is skipped, not deleted")
check(o7r[s29].action == "deleted" and s29 not in fx_remote(f7),
      "superseded: the unmoved remote tip of the same branch is still judged and deleted on its own")
check("feat/23-unlanded" in fx_local(f7) and "feat/23-unlanded" in fx_remote(f7) and "feat/24-open" in fx_local(f7),
      "superseded: a sweep leaves unlanded and open-issue refs alone")

f8 = make_fixture("superseded-pr")
s28 = add_superseded(f8, 28)
rep8 = fx_report(f8)
f8.prs = {s28}
o8 = br.delete_landed(f8.primary, rep8, f8.factory, names=[s28], remote=True)
check(all(o.action == "skipped" and "CLASS=open-pr" in o.detail for o in o8) and s28 in fx_local(f8) and s28 in fx_remote(f8),
      "superseded: a ref that gained an open PR since the report is skipped, local and remote")
f8.prs = set()
f8.closing_ok = False
o8b = br.delete_landed(f8.primary, rep8, f8.factory, names=[s28], remote=True)
check(o8b and all(o.action == "skipped" and "CLASS=unknown" in o.detail for o in o8b) and s28 in fx_local(f8),
      "superseded: a closing-PR lookup that fails at the re-judge skips the target as unknown")
f8.closing_ok = True
code, out = cli(f8, "branches", str(f8.primary), "--no-fetch", "--delete", "--remote", "--branch", s28)
check(code == 0 and f"DELETED=local:{s28}" in out and f"DELETED=remote:{s28}" in out and "SUMMARY landed=7 superseded=2 " in out,
      f"cli: --branch takes a superseded ref and SUMMARY counts superseded on its own (got {code}, {out[-400:]!r})")

# S9: a branch whose own merged PR has its tip is deleted, local and remote; one pushed after its merge stays.
def add_own_pr(f: Fx, n: int, push_after: bool = False, issue: Optional[str] = "closed") -> str:
    """`feat/<n>-own`, squash-merged by its own PR, then main edited the same file so the merge proof conflicts."""
    name, fname = f"feat/{n}-own", f"o{n}.txt"
    git(f.primary, "checkout", "-q", "-b", name, "main")
    commit(f.primary, fname, "shipped\n", f"work {n}")
    head = git(f.primary, "rev-parse", "HEAD")
    if push_after:
        commit(f.primary, f"late{n}.txt", "late\n", f"pushed after PR of {n} merged")
    git(f.primary, "push", "-q", "origin", name)
    git(f.primary, "checkout", "-q", "main")
    commit(f.primary, fname, "shipped\n", f"squash of {n}")
    commit(f.primary, fname, "reworked\n", f"later edit of {fname}")
    git(f.primary, "push", "-q", "origin", "main")
    if issue is None:
        f.issues.pop(n, None)  # the lookup yields None: the number is another repo's, not an issue here
    else:
        f.issues[n] = issue
    f.own[name] = [br.OwnPr(300 + n, head, "main", "2026-11-05T10:00:00Z")]
    return name


f9 = make_fixture("own-pr")
o40, o41 = add_own_pr(f9, 40), add_own_pr(f9, 41, push_after=True)
t9 = table(fx_report(f9))
check(all(cls_of(t9, o40, w) == br.LANDED for w in ("local", "remote")) and cls_of(t9, o41) == br.UNLANDED,
      f"own-pr fixture: the own-PR branch is landed, the pushed-after one unlanded (got {t9.get((o40, 'local'))}, {t9.get((o41, 'local'))})")
code, out = cli(f9, "branches", str(f9.primary), "--no-fetch", "--delete", "--remote")
check(code == 0 and f"DELETED=local:{o40}" in out and f"DELETED=remote:{o40}" in out and "own PR #340" in out
      and o40 not in fx_local(f9) and o40 not in fx_remote(f9),
      f"own-pr: --delete removes a branch whose own merged PR has its tip, local and remote (got {code}, {out[-400:]!r})")
check(o41 in fx_local(f9) and o41 in fx_remote(f9) and f"DELETED=local:{o41}" not in out,
      "own-pr: a branch with a commit pushed after its PR merged is never deleted")
f9b = make_fixture("own-pr-rejudge")
o42 = add_own_pr(f9b, 42)
rep9b = fx_report(f9b)
f9b.own_ok = False
o9b = br.delete_landed(f9b.primary, rep9b, f9b.factory, names=[o42], remote=True)
check(o9b and all(o.action == "skipped" and "CLASS=unknown" in o.detail for o in o9b) and o42 in fx_local(f9b)
      and o42 in fx_remote(f9b), "own-pr: an own-PR lookup that fails at the re-judge skips the target as unknown")

# S10: the own-PR proof does not need the branch's issue (fleet-config#1878).
f10 = make_fixture("own-pr-no-issue")
o43 = add_own_pr(f10, 43, issue=None)
o44 = add_own_pr(f10, 44, issue="open")
f10.issues.pop(21)  # feat/21-landed-sq: squash-merged, but its issue lookup now fails and no PR is its own
t10 = table(fx_report(f10))
check(all(cls_of(t10, o43, w) == br.LANDED for w in ("local", "remote")) and "own PR #343" in t10[(o43, "local")][1],
      f"no-issue lookup: a branch whose own merged PR has its tip is landed (got {t10.get((o43, 'local'))})")
check(cls_of(t10, o44) == br.LANDED, f"open-issue lookup: the same proof lands it (got {t10.get((o44, 'local'))})")
check(cls_of(t10, "feat/21-landed-sq") == br.UNKNOWN and cls_of(t10, "feat/24-open") == br.OPEN_ISSUE,
      "no-issue lookup: without a merged PR of its own a failed lookup stays unknown and an open issue stays open-issue")
f10.prs = {o43}
check(cls_of(table(fx_report(f10)), o43) == br.OPEN_PR, "no-issue lookup: an open PR on the branch still keeps it")
f10.prs = {"feat/25-openpr"}
code, out = cli(f10, "branches", str(f10.primary), "--no-fetch", "--delete", "--remote")
check(code == 0 and all(f"DELETED={w}:{o}" in out for o in (o43, o44) for w in ("local", "remote"))
      and not ({o43, o44} & fx_local(f10)) and not ({o43, o44} & set(fx_remote(f10))),
      f"no-issue lookup: --delete removes the own-PR branches, local and remote (got {code}, {out[-400:]!r})")
check("feat/21-landed-sq" in fx_local(f10) and "feat/24-open" in fx_local(f10),
      "no-issue lookup: --delete leaves the unknown and open-issue branches")
f10b = make_fixture("own-pr-no-issue-late")
o45 = add_own_pr(f10b, 45, push_after=True, issue=None)
check(cls_of(table(fx_report(f10b)), o45) == br.UNKNOWN,
      "no-issue lookup: a commit pushed after the own PR merged keeps the branch unknown")

_h.report_and_exit("test_branch_residue_superseded")
