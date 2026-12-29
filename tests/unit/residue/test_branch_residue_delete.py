"""Tests for `branch_residue.py branches --delete`: exactly the landed refs go, and a ref that moved, gained a PR
or could not be looked up stays.

Run: `.venv/Scripts/python.exe tests/unit/residue/test_branch_residue_delete.py`  (also invoked by tests/run_acceptance.py)
"""
# test-value-exempt: unit "branch_residue_delete" is checks moved unchanged out of tests/unit/repo/test_branch_residue.py, to run beside it

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
import branch_residue as br  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from residue_delete_fixtures import (  # noqa: E402
    STALL_DUMP_AFTER_S,
    by_name,
    cli,
    commit,
    fx_local,
    fx_remote,
    fx_report,
    git,
    make_fixture,
)

_h = CheckHarness()
check = _h.check
_h.arm_stall_dump(STALL_DUMP_AFTER_S)

# S1: local delete takes exactly the landed set; origin untouched without --remote.
f1 = make_fixture("local")
rep1 = fx_report(f1)
landed_local = {r.ref.name for r in rep1.rows if r.cls == br.LANDED and r.ref.where == "local"}
check(landed_local == {"feat/21-landed-sq", "feat/22-landed-anc"},
      f"delete fixture: the report finds exactly the two landed local branches (got {landed_local})")
local_before, remote_before = fx_local(f1), fx_remote(f1)
sha21 = git(f1.primary, "rev-parse", "feat/21-landed-sq")
out1 = br.delete_landed(f1.primary, rep1, f1.factory)
check(fx_local(f1) == local_before - landed_local,
      f"delete: only the landed local branches are gone; every other class stays (left {sorted(fx_local(f1))})")
check(fx_remote(f1) == remote_before, "delete: without --remote every origin ref is byte-identical")
check(all(o.action == "deleted" and o.where == "local" for o in out1) and len(out1) == 2,
      "delete: two local deletes, no remote action attempted")
lines1 = br.render_outcomes(out1)
check(f"DELETED=local:feat/21-landed-sq SHA={sha21} PROOF=" in "\n".join(lines1)
      and f"RESTORE=git branch feat/21-landed-sq {sha21}" in lines1,
      "delete: prints the sha, the proof and a restore command for a local delete")
restore = [ln for ln in lines1 if ln.startswith("RESTORE=")][0][len("RESTORE="):].split()
git(f1.primary, *restore[1:])
check(git(f1.primary, "rev-parse", "feat/21-landed-sq") == sha21, "delete: the printed local restore command brings the branch back at its sha")
check(lines1[-1] == "DELETE_SUMMARY deleted=2 skipped=0 failed=0", f"delete: summary line (got {lines1[-1]})")

# S1b: --remote deletes the landed remote tips, each proven on its own, and nothing else.
rep1b = fx_report(f1)
landed_remote = {r.ref.name for r in rep1b.rows if r.cls == br.LANDED and r.ref.where == "remote"}
check(landed_remote == {"feat/21-landed-sq", "feat/22-landed-anc", "feat/27-remote-only"},
      f"delete fixture: the remote landed set includes a branch with no local copy (got {landed_remote})")
remote_before = fx_remote(f1)
sha27 = remote_before["feat/27-remote-only"]
out1b = br.delete_landed(f1.primary, rep1b, f1.factory, remote=True)
check(fx_remote(f1) == {k: v for k, v in remote_before.items() if k not in landed_remote},
      f"delete --remote: exactly the landed origin refs are gone (left {sorted(fx_remote(f1))})")
check("feat/23-unlanded" in fx_remote(f1) and "feat/25-openpr" in fx_remote(f1) and "feat/26-checkedout" in fx_remote(f1)
      and "main" in fx_remote(f1), "delete --remote: unlanded, open-pr, checked-out and the default stay on origin")
rest = [ln for ln in br.render_outcomes(out1b) if ln.startswith("RESTORE=")]
check(f"RESTORE=git push origin {sha27}:refs/heads/feat/27-remote-only" in rest, "delete --remote: prints a push restore command")
git(f1.primary, *f"push origin {sha27}:refs/heads/feat/27-remote-only".split())
check(fx_remote(f1).get("feat/27-remote-only") == sha27, "delete --remote: the printed restore command recreates the remote branch")

# S2: explicit names, refusals and exit codes through the CLI.
f2 = make_fixture("names")
code, out = cli(f2, "branches", str(f2.primary), "--no-fetch", "--delete", "--branch", "main", "--branch", "feat/26-checkedout",
                "--branch", "feat/23-unlanded", "--branch", "housekeeping-2026", "--branch", "feat/nope")
check(code == 1, f"names: refusing every named ref exits non-zero (got {code})")
for needle in ("REFUSED=local:main REASON=CLASS=default", "REFUSED=local:feat/26-checkedout REASON=CLASS=checked-out",
               "REFUSED=local:feat/23-unlanded REASON=CLASS=unlanded", "REFUSED=local:housekeeping-2026 REASON=CLASS=no-issue",
               "REFUSED=-:feat/nope"):
    check(needle in out, f"names: {needle.split(' REASON')[0]} is refused with its class")
check({"main", "feat/26-checkedout", "feat/23-unlanded", "housekeeping-2026"} <= fx_local(f2),
      "names: a refused branch is never deleted, even named explicitly")

code, out = cli(f2, "branches", str(f2.primary), "--no-fetch", "--delete", "--branch", "feat/21-landed-sq", "--branch", "main")
check(code == 1 and "DELETED=local:feat/21-landed-sq" in out and "feat/21-landed-sq" not in fx_local(f2)
      and "feat/22-landed-anc" in fx_local(f2),
      "names: only the named landed branch goes; a refused sibling in the same call still makes the exit non-zero")

code, out = cli(f2, "branches", str(f2.primary), "--no-fetch", "--delete", "--branch", "feat/27-remote-only")
check(code == 1 and "SKIPPED=remote:feat/27-remote-only REASON=a remote delete needs --remote" in out
      and "feat/27-remote-only" in fx_remote(f2), "names: a remote-only branch without --remote is skipped, origin untouched")

check(cli(f2, "branches", str(f2.primary), "--branch", "x")[0] == 2 and cli(f2, "branches", str(f2.primary), "--remote")[0] == 2,
      "cli: --branch / --remote without --delete is a usage error")

remote_names = set(fx_remote(f2))
code, out = cli(f2, "branches", str(f2.primary), "--no-fetch", "--delete")
check(code == 0 and fx_local(f2) == {"main", "feat/23-unlanded", "feat/24-open", "feat/25-openpr", "feat/26-checkedout", "housekeeping-2026"},
      f"sweep: --delete with no names takes every landed local branch and exits 0 (left {sorted(fx_local(f2))})")
check(set(fx_remote(f2)) == remote_names, "sweep: a local-only --delete leaves origin exactly as it was")

# S3: a tip that moves is never deleted.
f3 = make_fixture("moved")
rep3 = fx_report(f3)
git(f3.primary, "checkout", "-q", "feat/21-landed-sq")
commit(f3.primary, "late21.txt", "late\n", "late local work")
git(f3.primary, "checkout", "-q", "main")
other = f3.root / "other"
git(f3.root, "clone", "-q", str(f3.origin), str(other))


def push_from_other(branch: str, fname: str) -> str:
    git(other, "fetch", "-q", "origin")
    git(other, "checkout", "-q", "-B", branch, f"origin/{branch}")
    commit(other, fname, "late\n", f"late push to {branch}")
    git(other, "push", "-q", "origin", branch)
    return git(other, "rev-parse", "HEAD")


moved22 = push_from_other("feat/22-landed-anc", "late22.txt")
o3 = br.delete_landed(f3.primary, rep3, f3.factory, names=["feat/21-landed-sq", "feat/22-landed-anc"], remote=True)
o3l, o3r = by_name(o3, "local"), by_name(o3, "remote")
check(o3l["feat/21-landed-sq"].action == "skipped" and "tip moved since the report" in o3l["feat/21-landed-sq"].detail
      and "feat/21-landed-sq" in fx_local(f3), "moved: a local tip that moved after the report is skipped, not deleted")
check(o3r["feat/22-landed-anc"].action == "skipped" and fx_remote(f3)["feat/22-landed-anc"] == moved22,
      "moved: a remote tip pushed after the report is skipped and left at its new sha")

# The race the report-time check cannot see: a push lands after the fresh proof, before the delete.
rep3b = fx_report(f3)
race = {"fired": False}


def racing_factory():
    if not race["fired"]:
        race["fired"] = True
        race["sha"] = push_from_other("feat/27-remote-only", "late27.txt")
    return f3.factory()


o3b = by_name(br.delete_landed(f3.primary, rep3b, racing_factory, names=["feat/27-remote-only"], remote=True), "remote")
check(race["fired"] and o3b["feat/27-remote-only"].action == "stays" and "tip moved after the proof" in o3b["feat/27-remote-only"].detail,
      f"lease: a push between the proof and the delete is rejected by the lease and reported STAYS (got {o3b})")
check(fx_remote(f3).get("feat/27-remote-only") == race.get("sha"), "lease: the racing push survives on origin")
check("STAYS=remote:feat/27-remote-only (tip moved)" in "\n".join(br.render_outcomes(list(o3b.values()))),
      "lease: STAYS is rendered with the tip-moved marker")

# S4: an open PR, a failed PR lookup and a failed issue lookup all skip.
f4 = make_fixture("pr")
f4.prs = set()
rep4 = fx_report(f4)  # reported landed: the PR is opened only afterwards
check("feat/25-openpr" in {r.ref.name for r in rep4.rows if r.cls == br.LANDED and r.ref.where == "local"},
      "open-pr fixture: the branch is landed in the stale report")
f4.prs = {"feat/25-openpr"}
o4 = by_name(br.delete_landed(f4.primary, rep4, f4.factory, names=["feat/25-openpr"], remote=True), "local")
check(o4["feat/25-openpr"].action == "skipped" and "CLASS=open-pr" in o4["feat/25-openpr"].detail
      and "feat/25-openpr" in fx_local(f4) and "feat/25-openpr" in fx_remote(f4),
      "open-pr: a head that gained an open PR since the report is skipped, local and remote")
o4s = br.delete_landed(f4.primary, rep4, f4.factory, remote=True)
check(fx_local(f4) == {"main", "feat/23-unlanded", "feat/24-open", "feat/25-openpr", "feat/26-checkedout", "housekeeping-2026"}
      and "feat/25-openpr" in fx_remote(f4) and by_name(o4s, "remote")["feat/25-openpr"].action == "skipped",
      "open-pr: in a sweep the PR head is skipped while the other landed refs go")
f4b = make_fixture("lookups")
rep4b = fx_report(f4b)
no_pr_lookup = lambda: (lambda n: f4b.issues.get(n), lambda: None, f4b.closing_fn, f4b.own_fn)  # noqa: E731
o4b = br.delete_landed(f4b.primary, rep4b, no_pr_lookup, remote=True)
check(o4b and all(o.action == "skipped" and "CLASS=unknown" in o.detail for o in o4b)
      and fx_local(f4b) >= {"feat/21-landed-sq", "feat/22-landed-anc"},
      "unknown: a failed PR lookup skips every target instead of reading as 'no PR'")
no_issue_lookup = lambda: (lambda n: None, lambda: set(), f4b.closing_fn, f4b.own_fn)  # noqa: E731
o4c = br.delete_landed(f4b.primary, rep4b, no_issue_lookup)
check(o4c and all(o.action == "skipped" and "CLASS=unknown" in o.detail for o in o4c) and "feat/21-landed-sq" in fx_local(f4b),
      "unknown: a failed issue lookup skips every target")

# S5: a failing delete does not stop the others and the exit code says so.
f5 = make_fixture("fail")
lock = f5.primary / ".git" / "refs" / "heads" / "feat" / "21-landed-sq.lock"
lock.parent.mkdir(parents=True, exist_ok=True)
lock.write_text("", encoding="utf-8")
code, out = cli(f5, "branches", str(f5.primary), "--no-fetch", "--delete")
check(code == 1 and "FAILED=local:feat/21-landed-sq REASON=" in out,
      f"failure: a git failure is reported with git's message and exits non-zero (got {code}, {out[-300:]!r})")
check("DELETED=local:feat/22-landed-anc" in out and "feat/22-landed-anc" not in fx_local(f5),
      "failure: later targets are still attempted after one fails")
check("DELETE_SUMMARY deleted=1 skipped=0 failed=1" in out, "failure: the summary counts the failure")

# The report path never mutates: `branches` without --delete leaves every ref byte-identical.
f6 = make_fixture("readonly")
snap6 = lambda: (git(f6.primary, "for-each-ref", "refs/"), git(f6.primary, "ls-remote", "origin"),  # noqa: E731
                 git(f6.primary, "worktree", "list", "--porcelain"))
before6 = snap6()
cli(f6, "branches", str(f6.primary), "--no-fetch")
check(before6 == snap6(), "report-only: `branches` without --delete leaves refs, origin and worktrees byte-identical")

_h.report_and_exit("test_branch_residue_delete")
