"""Ignored files in a worktree that a teardown would destroy and nothing rebuilds.

`git status --porcelain` hides ignored files, and `git worktree remove --force`
deletes them, so a lane's deliberate uncommitted output under `.gitignore` or
`.git/info/exclude` reads as a clean tree and is lost with it. This module
names those files so the sweep can keep the tree and the remover can refuse.
Both read them from the one `git status` the sweep already makes to count dirt
(`STATUS_ARGS`): its `!!` lines are the ignored entries, every other line dirt.

An ignored entry is regenerable, and so not counted, when any path component is
a known cache or environment folder (`REGENERABLE_NAMES`), when it matches a
glob the repo declares under `[worktree] disposable`, or when the primary
checkout holds the same path: setup junctions `.venv` and any declared extra
target from the primary and copies `.env` and runtime config from it, and a
folder such as `logs/` exists there too. Git collapses a wholly ignored folder
to one entry, so the primary check is per entry: a new file inside a folder the
primary also holds counts as that folder, which is the trade for not walking
every cache on each sweep. A path git still quotes (a `"` or control
character in it) never matches the primary, so it counts: kept, not deleted.

The disposable globs are read from the primary's `.fleet.toml`, not the
worktree's: a tree cut before the declaration landed is judged by it too, and a
branch cannot declare its own output away. They match git's entry segment by
segment, so `*` never crosses a `/`, and a folder git collapsed to one entry is
dropped only by a glob naming the folder itself.

stdlib only (plus the sibling helpers).
"""

from __future__ import annotations

import os
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import List, Optional, Tuple

import git_run

from worktree.worktree_config import worktree_disposable_globs

# Folders every fleet tool rebuilds on demand: interpreter environments,
# bytecode and test/lint caches, package installs and build output.
REGENERABLE_NAMES = frozenset({
    ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache",
    ".tox", "node_modules", "build", "dist", "htmlcov",
})

# `matching` names an ignored folder once rather than walking into it, and
# quotePath=false leaves non-ASCII names readable for the primary lookup.
STATUS_ARGS = ("-c", "core.quotePath=false", "status", "--porcelain", "--ignored=matching")


def split_status(text: str) -> Tuple[int, List[str]]:
    """`(dirty, ignored)` from `STATUS_ARGS` output: the count of non-`!!` lines,
    which is what plain `--porcelain` counts, and the `!!` paths without a
    trailing `/`."""
    dirty, ignored = 0, []
    for line in text.splitlines():
        if line.startswith("!! "):
            ignored.append(line[3:].rstrip("/"))
        elif line.strip():
            dirty += 1
    return dirty, ignored


def primary_of(wt: Path) -> Optional[Path]:
    """The primary checkout of linked worktree `wt`, read from its gitfile and
    the admin folder's `commondir` (git's own layout), so asking costs no git
    call; None when either is missing or unreadable."""
    try:
        pointer = (wt / ".git").read_text(encoding="utf-8", errors="replace").strip()
        if not pointer.startswith("gitdir:"):
            return None
        admin = wt / pointer[len("gitdir:"):].strip()
        common = admin / (admin / "commondir").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    # normpath, not resolve: following the fleet root's drive junction would
    # answer a different spelling of the primary than git does.
    return Path(os.path.normpath(common)).parent


def _matches(rel: str, glob: str) -> bool:
    """`rel` against `glob`, one path segment at a time."""
    parts, wanted = PurePosixPath(rel).parts, PurePosixPath(glob).parts
    return len(parts) == len(wanted) and all(map(fnmatchcase, parts, wanted))


def precious(ignored: List[str], primary: Optional[Path]) -> Optional[List[str]]:
    """The `ignored` entries nothing regenerates; None without a primary to compare against."""
    if primary is None:
        return None
    kept = [rel for rel in ignored
            if not any(part in REGENERABLE_NAMES for part in PurePosixPath(rel).parts)
            and not (primary / rel).exists()]
    if not kept:
        return kept
    globs = worktree_disposable_globs(primary)
    return [rel for rel in kept if not any(_matches(rel, glob) for glob in globs)]


def precious_ignored(wt: Path, primary: Optional[Path]) -> Optional[List[str]]:
    """`precious` for `wt` from one status call; None when git could not answer.
    Empty means none, never "not established"."""
    res = git_run.run_git(["-C", str(wt), *STATUS_ARGS])
    if res.returncode != 0:
        return None
    return precious(split_status(res.stdout)[1], primary)
