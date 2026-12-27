"""Fixture shared by the `branch_residue --delete` suites: a throwaway origin and clone with one branch per class.

Every scenario gets its own repos, because a delete mutates refs. `gh` lookups are injected through the fixture's
plain attributes, so a scenario changes one fact and asks again.
"""
from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "skills" / "_lib"))
import branch_residue as br  # noqa: E402
from residue_fixtures import isolated_git  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

# Past this a run is stalled, not slow: the longest of these suites takes minutes on a loaded box. The 1200 s is a guess to tune
# from the first dump, which names where every thread was stuck (this unit's stall is still undiagnosed).
STALL_DUMP_AFTER_S = 1200

git, commit = isolated_git("br-del")
real_lookups = br.make_gh_lookups


def table(rep):
    return {(r.ref.name, r.ref.where): (r.cls, r.reason) for r in rep.rows}


def cls_of(t, name, where="local"):
    return t.get((name, where), ("<missing>", ""))[0]


class Fx:
    pass


def make_fixture(tag: str) -> Fx:
    f = Fx()
    f.root = throwaway_dir(f"br-del-{tag}-").resolve()
    f.origin = f.root / "origin.git"
    git(f.root, "init", "-q", "--bare", "-b", "main", str(f.origin))
    f.primary = f.root / "gamma"
    git(f.root, "clone", "-q", str(f.origin), str(f.primary))
    git(f.primary, "checkout", "-q", "-b", "main")
    commit(f.primary, "a.txt", "one\n", "base")
    git(f.primary, "push", "-q", "-u", "origin", "main")
    git(f.primary, "remote", "set-head", "origin", "main")

    def dsquash(name: str, filename: str) -> None:
        git(f.primary, "checkout", "-q", "-b", name, "main")
        commit(f.primary, filename, f"{name}\n", f"work on {name}")
        git(f.primary, "push", "-q", "origin", name)
        git(f.primary, "checkout", "-q", "main")
        commit(f.primary, filename, f"{name}\n", f"squash of {name}")
        git(f.primary, "push", "-q", "origin", "main")

    git(f.primary, "branch", "feat/22-landed-anc", "main")
    git(f.primary, "branch", "feat/24-open", "main")
    git(f.primary, "push", "-q", "origin", "feat/22-landed-anc", "feat/24-open")
    for n, fn in (("feat/21-landed-sq", "s21.txt"), ("feat/25-openpr", "s25.txt"),
                  ("feat/26-checkedout", "s26.txt"), ("feat/27-remote-only", "s27.txt")):
        dsquash(n, fn)
    git(f.primary, "branch", "-D", "feat/27-remote-only")  # origin keeps it; the object stays local
    git(f.primary, "checkout", "-q", "-b", "feat/23-unlanded", "main")
    commit(f.primary, "u23.txt", "unshipped\n", "unshipped work")
    git(f.primary, "push", "-q", "origin", "feat/23-unlanded")
    git(f.primary, "checkout", "-q", "main")
    git(f.primary, "checkout", "-q", "-b", "housekeeping-2026", "main")
    commit(f.primary, "h2026.txt", "unshipped\n", "unshipped housekeeping")
    git(f.primary, "checkout", "-q", "main")
    git(f.primary, "worktree", "add", "-q", str(f.root / "gamma-wt-26"), "feat/26-checkedout")

    f.issues = {21: "closed", 22: "closed", 23: "closed", 24: "open", 25: "closed", 26: "closed", 27: "closed"}
    f.prs = {"feat/25-openpr"}
    f.closing = {}
    f.closing_ok = True
    f.closing_fn = lambda n: list(f.closing.get(n, [])) if f.closing_ok else None
    f.own = {}
    f.own_ok = True
    f.own_fn = lambda name: list(f.own.get(name, [])) if f.own_ok else None
    f.factory = lambda: (lambda n: f.issues.get(n), lambda: set(f.prs), f.closing_fn, f.own_fn)
    return f


def fx_report(f: Fx):
    return br.build_report(f.primary, fetch=False, issue_state_fn=lambda n: f.issues.get(n),
                           open_pr_heads_fn=lambda: set(f.prs), closing_prs_fn=f.closing_fn, own_prs_fn=f.own_fn)


def fx_local(f: Fx) -> set:
    return set(git(f.primary, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


def fx_remote(f: Fx) -> dict:
    return {ln.split("\t")[1][len("refs/heads/"):]: ln.split("\t")[0]
            for ln in git(f.primary, "ls-remote", "--heads", "origin").splitlines()}


def by_name(outcomes, where=None) -> dict:
    return {o.name: o for o in outcomes if where is None or o.where == where}


def cli(f: Fx, *argv: str):
    """Run the CLI with `f`'s lookups standing in for `gh`; (exit code, stdout)."""
    buf, err = io.StringIO(), io.StringIO()
    br.make_gh_lookups = lambda slug: f.factory()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            try:
                code = br.main(list(argv))
            except SystemExit as exc:
                code = exc.code
    finally:
        br.make_gh_lookups = real_lookups
    return code, buf.getvalue()
