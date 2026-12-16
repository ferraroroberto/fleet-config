"""Unit tests for skills/_lib/chief/chief_sweep.py, the chief's worktree sweep (fleet-config#1496).

Every class (`finished`, `in-use`, `has-work`, `orphan-empty`, `unknown`) is
driven against real throwaway git worktrees; only the `gh` PR lookup, the board
and the issue lookup are faked. The squash-merged case is a local SHA ahead of
`origin/main` whose PR the fake reports MERGED -- the one `git log` alone gets
wrong. `--apply` runs the real `worktree_claim.remove_worktree` against the
throwaway tree, with the hooks state dir pointed at a temp folder so no live
registry is touched.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/chief_ops/test_chief_sweep.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import _winapi
import contextlib
import io
import os
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import make_upstream_and_clone, run_git  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

TMP = throwaway_dir("chief_sweep_")
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(TMP / "state")

import chief_ops as co  # noqa: E402
import worktree_claim  # noqa: E402
from chief import chief_sweep as cs  # noqa: E402

_h = CheckHarness()
check = _h.check

upstream, work = make_upstream_and_clone(TMP, check)


def add_worktree(n: int, age_s: float = 3600) -> Path:
    """A real worktree whose `.git` file is backdated, so it is past the sweep's grace period."""
    wt = TMP / f"work-wt-{n}"
    run_git(work, "worktree", "add", "-q", "-b", f"feat/{n}", str(wt), "origin/main", check=check)
    stamp = time.time() - age_s
    os.utime(wt / ".git", (stamp, stamp))
    return wt


def commit(wt: Path, name: str = "x.txt") -> str:
    (wt / name).write_text("work\n", encoding="utf-8")
    run_git(wt, "add", name, check=check)
    run_git(wt, "commit", "-q", "-m", "work", check=check)
    return run_git(wt, "rev-parse", "HEAD", check=check)


MERGED_OID = {}


def pr_lookup(_remote, branch):
    return {
        "feat/2": [{"number": 52, "state": "MERGED", "headRefOid": MERGED_OID["feat/2"]}],
        "feat/3": [{"number": 53, "state": "MERGED", "headRefOid": "0" * 40}],
        "feat/5": [{"number": 55, "state": "OPEN", "headRefOid": "1" * 40}],
        "feat/6": None,
        "feat/12": [],
    }[branch]


# ---- the fixtures ------------------------------------------------------------

wt1 = add_worktree(1)                                   # fresh, nothing beyond origin/main
wt2 = add_worktree(2)                                   # squash-merged: local SHA ahead, PR merged
MERGED_OID["feat/2"] = commit(wt2)
wt3 = add_worktree(3)                                   # merged PR whose head is not our HEAD
commit(wt3)
wt4 = add_worktree(4)                                   # dirty: an untracked file
(wt4 / "scratch.txt").write_text("x", encoding="utf-8")
wt5 = add_worktree(5)                                   # unmerged: open PR
commit(wt5)
wt6 = add_worktree(6)                                   # PR state not established
commit(wt6)
wt7 = add_worktree(7)                                   # clean, but a live session sits in it
(wt7 / "sub").mkdir()
wt8 = add_worktree(8)                                   # only a gitignored file (a copied live config)
(work / ".git" / "info" / "exclude").write_text("secret.cfg\n_owner_out/\n__pycache__/\n.pytest_cache/\n",
                                               encoding="utf-8")
(work / "secret.cfg").write_text("token", encoding="utf-8")      # the primary holds the original
(wt8 / "secret.cfg").write_text("token", encoding="utf-8")
wt11 = add_worktree(11)                                 # clean, a live active-issue marker names it
wt12 = add_worktree(12)                                 # commits, no PR at all
commit(wt12)
wt13 = add_worktree(13, age_s=30)                       # clean, no marker, created seconds ago
wt14 = add_worktree(14)                                 # clean, no marker, a chief-managed lane is on work#14
wt15 = add_worktree(15)                                 # clean, but an ignored folder the primary lacks
(wt15 / "_owner_out").mkdir()
(wt15 / "_owner_out" / "result.bin").write_text("only copy", encoding="utf-8")
wt16 = add_worktree(16)                                 # clean, only regenerable ignored caches
(wt16 / "__pycache__").mkdir()
(wt16 / "__pycache__" / "m.pyc").write_text("x", encoding="utf-8")
(wt16 / ".pytest_cache").mkdir()
(wt16 / ".pytest_cache" / "v").write_text("x", encoding="utf-8")
(TMP / "work-wt-9").mkdir()                             # empty, not a worktree
(TMP / "work-wt-10").mkdir()                            # not a worktree, not empty
(TMP / "work-wt-10" / "left.txt").write_text("x", encoding="utf-8")
(TMP / "not-a-worktree").mkdir()                        # name does not match: never scanned

LIVE_MARKER = {"work#11": {"owner_host": "box", "owner_pid": 4242, "owner_session_id": "s11"}}


MANAGED = {"lane14": {"repo": "work", "number": 14}}


def proc(pid, name, exe="", cmdline=""):
    return {"ProcessId": pid, "ParentProcessId": 1, "Name": name, "ExecutablePath": exe, "CommandLine": cmdline}


def other_spelling(path):
    """The fleet root is junctioned between two drive letters: the same folder under the other one."""
    return [path, "Z:" + os.path.splitdrive(path)[1]]


def own(path):
    return [path]



def sweep(dirs=(), markers=None, session_ids=frozenset(), pid_probe=lambda _p: False, managed=MANAGED,
          processes=(), spellings=own):
    found = cs.scan(
        TMP,
        dirs=None if dirs is None else [cs._norm(d) for d in dirs],
        markers=LIVE_MARKER if markers is None else markers,
        session_ids=session_ids, pr_lookup=pr_lookup, host="box", pid_probe=pid_probe, managed=managed,
        processes=None if processes is None else list(processes), spellings=spellings,
    )
    LISTED.append(len(found))
    return {f.name: f for f in found}


LISTED = []


def cls(found, n):
    return found[f"work-wt-{n}"].cls


# ---- classification ------------------------------------------------------------

found = sweep(dirs=[wt7 / "sub"], pid_probe=lambda _p: True)
check("not-a-worktree" not in found and "work" not in found and "upstream" not in found,
      "scan: neither a primary nor an unregistered other folder is classified")
check(LISTED[-1] == len(found) == 16,
      f"scan: a worktree found both by folder name and by registration is listed once ({sorted(found)})")
check(cls(found, 1) == cs.FINISHED and "nothing beyond origin/main" in found["work-wt-1"].evidence,
      "finished: a clean worktree with no commits beyond origin/main")
check(cls(found, 2) == cs.FINISHED and "pr=#52 merged" in found["work-wt-2"].evidence
      and "ahead=1" in found["work-wt-2"].evidence,
      "finished: a squash-merged branch (local SHA ahead, PR merged) is finished")
check(cls(found, 3) == cs.HAS_WORK, "has-work: a merged PR whose head is not the local HEAD (commits it never saw)")
check(cls(found, 4) == cs.HAS_WORK and "dirty=1" in found["work-wt-4"].evidence,
      "has-work: a dirty tree, with the dirty count as evidence")
check(cls(found, 5) == cs.HAS_WORK and "#55 open" in found["work-wt-5"].evidence,
      "has-work: commits in an open PR are not finished")
check(cls(found, 6) == cs.UNKNOWN and "PR state not established" in found["work-wt-6"].evidence,
      "unknown: a failed PR lookup is its own state, never finished")
check(cls(found, 7) == cs.IN_USE and "live session cwd" in found["work-wt-7"].evidence,
      "in-use: a live session's cwd inside the worktree")
check(cls(found, 8) == cs.FINISHED, "finished: a gitignored copied config does not make the tree dirty")
check(cls(found, 15) == cs.HAS_WORK and "ignored=1" in found["work-wt-15"].evidence
      and "_owner_out" in found["work-wt-15"].evidence,
      f"has-work: an ignored file nothing regenerates keeps the tree ({found['work-wt-15'].evidence})")
check(cls(found, 16) == cs.FINISHED, "finished: ignored caches alone are regenerable")
check(cls(found, 9) == cs.ORPHAN_EMPTY, "orphan-empty: an empty non-git folder")
check(cls(found, 10) == cs.UNKNOWN and "not empty" in found["work-wt-10"].evidence,
      "unknown: a non-empty non-git folder is not removed on a guess")
check(cls(found, 11) == cs.IN_USE and "work#11" in found["work-wt-11"].evidence,
      "in-use: a live active-issue marker names the worktree")
check(cls(found, 12) == cs.HAS_WORK and "pr=none" in found["work-wt-12"].evidence,
      "has-work: commits with no PR at all")

def single(path, markers=LIVE_MARKER, session_ids=frozenset(), pid_probe=lambda _p: False):
    """One folder under `sweep`'s lookups, so these checks do not rescan every worktree."""
    return cs.classify_worktree(path, dirs=[], markers=markers, session_ids=session_ids, processes=[],
                                pr_lookup=pr_lookup, host="box", pid_probe=pid_probe, managed=MANAGED)


check(single(wt11).cls == cs.FINISHED, "finished: a marker whose owner is dead no longer holds the worktree")
unknown_owner = single(wt11, markers={"work#11": {"owner_host": "elsewhere", "owner_pid": 1}})
check(unknown_owner.cls == cs.UNKNOWN, "unknown: a marker owner on another host cannot be called dead")

check(cls(found, 13) == cs.IN_USE and "younger than 10 min" in found["work-wt-13"].evidence,
      "in-use: a tree younger than the grace period is never finished, marker or not")
check(cls(found, 14) == cs.FINISHED,
      "finished: a chief-managed row whose session is not live does not hold the tree")
live_lane = single(wt14, session_ids=frozenset({"lane14"}), pid_probe=lambda _p: True)
check(live_lane.cls == cs.IN_USE and "live session lane14" in live_lane.evidence,
      "in-use: a live chief-managed session for the tree's repo#N holds it without a marker")
check(cs.classify_worktree(wt14, dirs=[], markers={}, session_ids={"lane14"}, processes=[], pr_lookup=pr_lookup,
                           managed={"lane14": {"repo": "work", "number": 15}}).cls == cs.FINISHED,
      "finished: a live chief-managed session on a different issue does not hold the tree")
check(cs.classify_worktree(wt13, dirs=[], markers={}, session_ids=set(), processes=[], pr_lookup=pr_lookup,
                         grace_s=0).cls == cs.FINISHED,
      "finished: the same fresh tree past a zero grace period, so only the grace period held it")

blind = sweep(dirs=None)
check(cls(blind, 1) == cs.UNKNOWN and "live sessions not established" in blind["work-wt-1"].evidence,
      "unknown: an unreadable board never lets a worktree read as finished")
check(cls(blind, 9) == cs.UNKNOWN, "unknown: an unreadable board also holds back orphan-empty")
check(cls(blind, 4) == cs.HAS_WORK, "has-work stands on git evidence alone, board or not")

# ---- live processes (fleet-config#2198) -----------------------------------------


def judge(path, processes, spellings=own):
    """One folder through the classifier, so these checks do not rescan every worktree."""
    return cs.classify_worktree(path, dirs=[], markers={}, session_ids=set(), processes=processes,
                                pr_lookup=pr_lookup, spellings=spellings)


slash = str(wt1).replace(chr(92), "/")
app = [
    proc(101, "python.exe", exe=str(wt1 / ".venv" / "Scripts" / "python.exe"), cmdline="python launcher.py --tray"),
    proc(102, "node.exe", exe="C:/Program Files/nodejs/node.exe", cmdline=f'node "{slash}/server.js"'),
    proc(103, "python.exe", exe=str(wt1 / ".venv" / "Scripts" / "python.exe"), cmdline="python -m other"),
]
held_by_proc = judge(wt1, app)
check(held_by_proc.cls == cs.IN_USE, "in-use: a process running from the worktree holds it though no session or marker does")
check("node.exe, python.exe" in held_by_proc.evidence,
      "in-use: the reason names each process once, sorted, by name")
check("launcher.py" not in held_by_proc.evidence and "server.js" not in held_by_proc.evidence
      and "--tray" not in held_by_proc.evidence and str(TMP) not in held_by_proc.evidence,
      "in-use: the reason never carries a command line or a path")
check(judge(wt1, []).cls == cs.FINISHED, "finished: with no process naming it the same tree is finished")
sibling = [proc(104, "python.exe", exe=str(TMP / "work-wt-15" / "python.exe"), cmdline=f"python {TMP}/work-wt-10/x.py")]
check(judge(wt1, sibling).cls == cs.FINISHED, "finished: a sibling sharing a name prefix (-wt-15, -wt-10) is not a holder")

tail = os.path.splitdrive(str(wt1))[1]
elsewhere = [proc(201, "python.exe", cmdline=f"python Z:{tail.replace(chr(92), '/')}/launcher.py")]
check(judge(wt1, elsewhere).cls == cs.FINISHED,
      "finished: a process naming only the other drive spelling is invisible to a one-spelling match")
check(judge(wt1, elsewhere, other_spelling).cls == cs.IN_USE,
      "in-use: a process naming the other drive spelling of the junctioned root holds the worktree")
check(judge(wt1, app, other_spelling).cls == cs.IN_USE,
      "in-use: the drive's own spelling still matches when other spellings are tried too")

blind_1 = judge(wt1, None)
check(blind_1.cls == cs.UNKNOWN and "process list not established" in blind_1.evidence,
      "unknown: an unreadable process list never lets a worktree read as finished")
check(judge(wt2, None).cls == cs.UNKNOWN, "unknown: an unreadable process list also holds back a squash-merged tree")
check(judge(TMP / "work-wt-9", None).cls == cs.UNKNOWN, "unknown: an unreadable process list also holds back orphan-empty")
check(judge(wt4, None).cls == cs.HAS_WORK, "has-work stands on git evidence alone, process list or not")

# ---- apply ---------------------------------------------------------------------

found_list = list(sweep(dirs=[wt7 / "sub"], pid_probe=lambda _p: True).values())
stuck = cs.apply_findings(found_list, worktree_claim.remove_worktree)
check(stuck == 0, "apply: nothing stuck on a clean teardown")
gone = {n for n in (1, 2, 8, 9, 16) if not (TMP / f"work-wt-{n}").exists()}
check(gone == {1, 2, 8, 9, 16}, f"apply: finished and orphan-empty folders are removed (gone={sorted(gone)})")
kept = [n for n in (3, 4, 5, 6, 7, 10, 11, 12, 15) if (TMP / f"work-wt-{n}").exists()]
check(kept == [3, 4, 5, 6, 7, 10, 11, 12, 15],
      f"apply: has-work, in-use and unknown folders are never touched (kept={kept})")
check(all(f.outcome == "REMOVED" for f in found_list if f.cls in cs.REMOVABLE),
      "apply: every removed folder is recorded REMOVED")
check(all(f.outcome == "" for f in found_list if f.cls not in cs.REMOVABLE),
      "apply: a non-removable folder carries no outcome")
check(not re.search(r"work-wt-1\s", run_git(work, "worktree", "list", check=check)),
      "apply: the worktree is deregistered from the primary")

# The remover refuses the same tree for any caller, not only the sweep.
check(worktree_claim.remove_worktree(wt15) == 2 and (wt15 / "_owner_out" / "result.bin").is_file(),
      "remove-worktree: refuses a tree holding an ignored file nothing regenerates, touching nothing")
check(worktree_claim.remove_worktree(wt15, allow_ignored=True) == 0 and not wt15.exists(),
      "remove-worktree: allow_ignored removes it when the caller says so")

wt_busy = add_worktree(20)
(TMP / "work-wt-21").mkdir()
busy = [cs.Finding("work-wt-20", wt_busy, cs.FINISHED, "e"), cs.Finding("work-wt-21", TMP / "work-wt-21", cs.ORPHAN_EMPTY, "e")]


def held(_path):
    raise OSError("in use by another process")


stuck = cs.apply_findings(busy, lambda _wt: 1, rmdir=held)
check(stuck == 2 and busy[0].outcome.startswith("STAYS") and "busy" in busy[1].outcome
      and wt_busy.exists() and (TMP / "work-wt-21").exists(),
      "apply: a folder that will not go stays and is reported, not counted as removed")

# ---- stale lane sessions -------------------------------------------------------


def card(sid, status="idle-finished", alive=True):
    return {"session_id": sid, "status": status, "alive": alive}


managed = {"aaaa1111x": {"repo": "r", "number": 1}, "bbbb2222x": {"repo": "r", "number": 2},
           "cccc3333x": {"repo": "r", "number": 3}, "dddd4444x": {"repo": "r", "number": 4},
           "eeee5555x": {"repo": "r", "number": 5}}
issue_states = {1: {"state": "CLOSED"}, 2: {"state": "OPEN"}, 3: {"error": "gh error"}}
lines = cs.stale_sessions(
    [card("aaaa1111x"), card("bbbb2222x"), card("cccc3333x"), card("dddd4444x", status="working"),
     card("eeee5555x", alive=False), card("ffff6666x")],
    managed, lambda _repo, n: issue_states[n],
)
check(len(lines) == 3, f"sessions: only alive idle-finished chief-managed cards are listed ({lines})")
check("aaaa1111 r#1" in lines[0] and lines[0].endswith("-> stoppable"), "sessions: a closed issue is stoppable")
check(lines[1].endswith("-> idle-open"), "sessions: an open issue is the chief's call, not stoppable")
check(lines[2].endswith("-> unknown") and "gh error" in lines[2], "sessions: a failed issue lookup is unknown")

# ---- CLI ------------------------------------------------------------------------

board = {"columns": {"claude_turn": [{"session_id": "s", "alive": True, "project_dir": str(TMP / "work-wt-7")}]}}
saved_request, saved_table = co.launcher._request, cs.process_table
co.launcher._request = lambda *_a, **_k: board
cs.process_table = lambda: []
try:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = co.main(["sweep", "--root", str(TMP)])
    text = out.getvalue()
    check(code == 0 and "in-use       work-wt-7" in text and "SUMMARY" in text and "read-only" in text,
          "CLI: read-only sweep prints one line per worktree plus a SUMMARY")
    check((TMP / "work-wt-20").exists(), "CLI: read-only touches nothing")
    check("STALE_PRIMARIES" not in text, "CLI: a --root scan never reads the fleet's primaries")

    saved_root, saved_stale = cs.default_root, co.commands.primaries.stale_lines
    cs.default_root = lambda: TMP
    co.commands.primaries.stale_lines = lambda: ["BEHIND x  2 commit(s) behind origin", "STALE_PRIMARIES=1: x"]
    try:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = co.main(["sweep"])
    finally:
        cs.default_root, co.commands.primaries.stale_lines = saved_root, saved_stale
    check(code == 0 and out.getvalue().rstrip().endswith("STALE_PRIMARIES=1: x") and "SUMMARY" in out.getvalue(),
          "CLI: the real sweep ends with the behind-primaries listing and its STALE_PRIMARIES= line")

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = co.main(["sweep", "--root", str(TMP), "--apply"])
    check(code == 0 and not (TMP / "work-wt-20").exists() and not (TMP / "work-wt-21").exists()
          and (TMP / "work-wt-7").exists() and "-> REMOVED" in out.getvalue(),
          "CLI: --apply removes the finished and orphan-empty folders and keeps the in-use one")

    def unreachable(*_a, **_k):
        raise OSError("connection refused")

    co.launcher._request = unreachable
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = co.main(["sweep", "--root", str(TMP), "--apply"])
    check(code == 0 and "work-wt-7" in out.getvalue() and (TMP / "work-wt-7").exists()
          and (TMP / "work-wt-4").exists() and "unknown      work-wt-7" in out.getvalue(),
          "CLI: with the board unreadable --apply removes nothing and says unknown")

    co.launcher._request = lambda *_a, **_k: {"columns": {}}
    solo = TMP / "solo"                                  # one empty folder: the wiring needs no git facts
    (solo / "work-wt-22").mkdir(parents=True)
    cs.process_table = lambda: None
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = co.main(["sweep", "--root", str(solo), "--apply"])
    check(code == 0 and (solo / "work-wt-22").exists() and "unknown      work-wt-22" in out.getvalue()
          and "process list not established" in out.getvalue(),
          "CLI: with the process list unreadable --apply removes nothing and says unknown")

    cs.process_table = lambda: []
    for state_path in (co.commands.active_issue.state_file(), co.commands.chief_managed.state_file()):
        state_path.parent.mkdir(parents=True, exist_ok=True)
        before = state_path.read_bytes() if state_path.exists() else None
        state_path.write_text("{truncated", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = co.main(["sweep", "--root", str(solo), "--apply"])
        check(code == 0 and (solo / "work-wt-22").exists() and "unknown      work-wt-22" in out.getvalue()
              and f"{state_path.name} is not JSON" in err.getvalue(),
              f"CLI: with {state_path.name} corrupt --apply removes nothing, says unknown and names the file")
        if before is None:
            state_path.unlink()
        else:
            state_path.write_bytes(before)
finally:
    co.launcher._request, cs.process_table = saved_request, saved_table

# ---- squash-merged, branch deleted (fleet-config#2278) --------------------------
# Last, because it moves the fixture's origin/main: the squash commit carries
# wt12's tree under a new SHA, and each lane is left on its own commits. wt12,
# wt3 and wt5 are the survivors of `--apply` above, reused to spare spawns.

squash = run_git(wt12, "commit-tree", "HEAD^{tree}", "-p", "origin/main", "-m", "squash", check=check)
run_git(work, "update-ref", "refs/remotes/origin/main", squash, check=check)
commit(wt3, "unlanded.txt")                             # a patch main never got
run_git(wt3, "checkout", "-q", "--detach", check=check)
run_git(wt12, "checkout", "-q", "--detach", check=check)

identical = judge(wt12, [])
check(identical.cls == cs.FINISHED and "ahead=1" in identical.evidence
      and "tree identical to origin/main" in identical.evidence,
      f"finished: a clean detached HEAD whose tree equals origin/main is finished ({identical.cls}: {identical.evidence})")

run_git(work, "reset", "-q", "--hard", squash, check=check)
commit(work, "later.txt")                               # main moves on: no tree equals it any more
run_git(work, "update-ref", "refs/remotes/origin/main", "HEAD", check=check)

mixed = judge(wt3, [])
check(mixed.cls == cs.HAS_WORK and "ahead=2" in mixed.evidence,
      f"has-work: one commit upstream and one not stays has-work ({mixed.cls}: {mixed.evidence})")
(wt12 / "scratch.txt").write_text("x", encoding="utf-8")
dirty_12 = judge(wt12, [])
check(dirty_12.cls == cs.HAS_WORK and "dirty=1" in dirty_12.evidence,
      "has-work: an upstream commit with an uncommitted change stays has-work")
(wt12 / "scratch.txt").unlink()
branched = judge(wt5, [])
check(branched.cls == cs.FINISHED and "branch=feat/5" in branched.evidence,
      f"finished: a branch whose commits are all upstream needs no PR ({branched.cls}: {branched.evidence})")
(work / ".git" / "worktrees" / "work-wt-5" / "locked").write_text("pinned", encoding="utf-8")
locked = judge(wt5, [])
check(locked.cls == cs.IN_USE and "locked" in locked.evidence,
      f"in-use: a `git worktree lock` holds an otherwise finished tree ({locked.cls}: {locked.evidence})")
landed = judge(wt12, [])
check(landed.cls == cs.FINISHED and "(detached)" in landed.evidence and "by patch" in landed.evidence,
      f"finished: a clean detached HEAD squash-merged before main moved on is finished ({landed.cls}: {landed.evidence})")
cs.apply_findings([landed], worktree_claim.remove_worktree)
check(not wt12.exists(), "apply: the upstream-patch clean worktree is removed")

# ---- tree carried by an earlier commit on main (fleet-config#2283) --------------
# wt3 holds several commits, so none matches its squash by patch-id. It takes main
# in, is squash-merged, and main moves on again.

run_git(wt3, "merge", "-q", "--no-edit", "origin/main", check=check)
squash3 = run_git(wt3, "commit-tree", "HEAD^{tree}", "-p", "origin/main", "-m", "squash", check=check)
run_git(work, "reset", "-q", "--hard", squash3, check=check)
commit(work, "later2.txt")
run_git(work, "update-ref", "refs/remotes/origin/main", "HEAD", check=check)

carried = judge(wt3, [])
check(carried.cls == cs.FINISHED and "(detached)" in carried.evidence
      and f"tree identical to origin/main commit {squash3[:7]}" in carried.evidence,
      f"finished: a clean tree an earlier default-branch commit carries is finished ({carried.cls}: {carried.evidence})")
(wt3 / "scratch.txt").write_text("x", encoding="utf-8")
dirty_3 = judge(wt3, [])
check(dirty_3.cls == cs.HAS_WORK and "dirty=1" in dirty_3.evidence,
      f"has-work: a carried tree with an uncommitted change stays has-work ({dirty_3.cls}: {dirty_3.evidence})")

# ---- registered worktrees under any name ----------------------------------------
# A second root holding one clone, scanned through a junction to it: git records
# the worktrees under the real spelling, the sweep is asked about the other one.

real_root, alias_root = TMP / "odd", TMP / "odd-alias"
real_root.mkdir()
run_git(TMP, "clone", "-q", str(upstream), str(real_root / "repo"), check=check)
revendor, pinned = real_root / "repo-wt-revendor-48d2354", TMP / "elsewhere" / "known-good"
for wt in (revendor, pinned):
    run_git(real_root / "repo", "worktree", "add", "-q", "--detach", str(wt), check=check)
    os.utime(wt / ".git", (time.time() - 3600,) * 2)
_winapi.CreateJunction(str(real_root), str(alias_root))
try:
    odd = {f.name: f for f in cs.scan(alias_root, dirs=[], markers={}, session_ids=set(), processes=[],
                                      pr_lookup=pr_lookup, spellings=own)}
    pinned_name = next((n for n in odd if n.endswith("elsewhere/known-good")), "")
    listed = odd.get(revendor.name)
    check(listed is not None and listed.cls == cs.FINISHED and listed.path == alias_root / revendor.name,
          f"scan: a registered <repo>-wt-revendor-<sha> worktree appears, under the root's spelling ({sorted(odd)})")
    check(len(odd) == 2 and pinned_name != "" and odd[pinned_name].cls == cs.FINISHED,
          f"scan: a registered worktree outside the root is listed by its full path ({sorted(odd)})")
    stuck = cs.apply_findings(list(odd.values()), worktree_claim.remove_worktree)
    check(stuck == 0 and not revendor.exists(), "apply: a finished <repo>-wt-<anything> worktree is removed")
    check(pinned.exists() and pinned_name != "" and odd[pinned_name].outcome.startswith("KEPT"),
          "apply: a worktree not named <repo>-wt-* is reported and kept, never counted as stuck")
finally:
    os.rmdir(alias_root)

(TMP / "broken-root" / "repo" / ".git" / "worktrees").mkdir(parents=True)
broken = cs.scan(TMP / "broken-root", dirs=[], markers={}, session_ids=set(), processes=[], pr_lookup=pr_lookup)
check([f.cls for f in broken] == [cs.UNKNOWN] and "registered worktrees unreadable" in broken[0].evidence,
      "unknown: a primary whose worktree list cannot be read is reported, never silently skipped")

_h.report_and_exit("test_chief_sweep")
