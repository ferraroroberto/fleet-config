"""Unit tests for ignored files a worktree teardown would destroy (fleet-config#2615).

`skills/_lib/worktree/ignored.py` reads the ignored entries from the one status
call the sweep makes to count dirt. A tree holding an ignored file nothing
regenerates (not a cache, not a path the primary also holds) must read
`has-work` in the sweep and survive `--apply`, and `remove_worktree` must refuse
it for every caller unless `allow_ignored` is set; a tree whose ignored files
are only caches, or copies of the primary's own files, stays `finished` and is
removed. Driven against real throwaway worktrees with the hooks state dir
pointed at a temp folder, so no live registry is touched.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/chief_ops/test_sweep_ignored.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import make_upstream_and_clone, run_git  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

TMP = throwaway_dir("sweep_ignored_")
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(TMP / "state")

import worktree_claim  # noqa: E402
from chief import chief_sweep as cs  # noqa: E402
from worktree import ignored  # noqa: E402

_h = CheckHarness()
check = _h.check

upstream, work = make_upstream_and_clone(TMP, check)
(work / ".git" / "info" / "exclude").write_text(
    "secret.cfg\n_owner_out/\n__pycache__/\n.pytest_cache/\n", encoding="utf-8")


def add_worktree(n: int) -> Path:
    """A real worktree whose `.git` file is backdated past the sweep's grace period."""
    wt = TMP / f"work-wt-{n}"
    run_git(work, "worktree", "add", "-q", "-b", f"feat/{n}", str(wt), "origin/main", check=check)
    stamp = time.time() - 3600
    os.utime(wt / ".git", (stamp, stamp))
    return wt


def write(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def judge(wt: Path) -> cs.Finding:
    return cs.classify_worktree(wt, dirs=[], markers={}, session_ids=set(), processes=[],
                                pr_lookup=lambda _remote, _branch: [], host="box")


# ---- the status split (pure) -----------------------------------------------------

dirty, found = ignored.split_status(" M a.py\n?? new/\n!! .venv/\n!! logs/run.log\n")
check(dirty == 2 and found == [".venv", "logs/run.log"],
      f"split_status: non-!! lines count as dirt as plain --porcelain does, !! lines are the ignored paths ({dirty}, {found})")
check(ignored.precious([".venv", "a/__pycache__", "_owner_out"], TMP / "no-primary") == ["_owner_out"],
      "precious: caches and environments are regenerable, anything else the primary lacks is not")
check(ignored.precious(["_owner_out"], None) is None, "precious: no primary to compare against is not established")

# ---- the fixtures ------------------------------------------------------------------

kept = add_worktree(1)                                  # an ignored folder the primary lacks
write(kept / "_owner_out" / "result.bin", "only copy")
copied = add_worktree(2)                                # an ignored config the primary lacks too
write(copied / "secret.cfg", "token")
caches = add_worktree(3)                                # only regenerable ignored caches
write(caches / "__pycache__" / "m.pyc")
write(caches / ".pytest_cache" / "v")

# ---- classification ----------------------------------------------------------------

held = judge(kept)
check(held.cls == cs.HAS_WORK and "ignored=1" in held.evidence and "_owner_out" in held.evidence,
      f"has-work: an ignored file nothing regenerates keeps the tree ({held.cls}: {held.evidence})")
lone = judge(copied)
check(lone.cls == cs.HAS_WORK and "secret.cfg" in lone.evidence,
      f"has-work: an ignored config with no copy in the primary is the only copy ({lone.cls}: {lone.evidence})")
check(judge(caches).cls == cs.FINISHED, "finished: ignored caches alone are regenerable")

# ---- apply and the remover ------------------------------------------------------------

findings = [judge(wt) for wt in (kept, copied, caches)]
cs.apply_findings(findings, worktree_claim.remove_worktree)
check(not caches.exists() and kept.exists() and copied.exists(),
      "apply: the cache-only tree is removed, the trees holding the only copy survive")
check(worktree_claim.remove_worktree(kept) == 2 and (kept / "_owner_out" / "result.bin").is_file(),
      "remove-worktree: refuses a tree holding an ignored file nothing regenerates, touching nothing")
check(worktree_claim.remove_worktree(kept, allow_ignored=True) == 0 and not kept.exists(),
      "remove-worktree: allow_ignored removes it when the caller says so")

_h.report_and_exit("test_sweep_ignored")
