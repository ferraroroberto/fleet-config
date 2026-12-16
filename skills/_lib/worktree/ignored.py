"""Ignored files in a worktree that a teardown would destroy and nothing rebuilds.

`git status --porcelain` hides ignored files, and `git worktree remove --force`
deletes them, so a lane's deliberate uncommitted output under `.gitignore` or
`.git/info/exclude` reads as a clean tree and is lost with it. This module
names those files so the sweep can keep the tree and the remover can refuse.

An ignored entry is regenerable, and so not counted, when any path component is
a known cache or environment folder (`REGENERABLE_NAMES`), or when the primary
checkout holds the same path: setup junctions `.venv` and any declared extra
target from the primary and copies `.env` and runtime config from it, and a
folder such as `logs/` exists there too. Git collapses a wholly ignored folder
to one entry, so the primary check is per entry: a new file inside a folder the
primary also holds counts as that folder, which is the trade for not walking
every cache on each sweep.

stdlib only (plus the sibling helpers).
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import List, Optional

import git_run

# Folders every fleet tool rebuilds on demand: interpreter environments,
# bytecode and test/lint caches, package installs and build output.
REGENERABLE_NAMES = frozenset({
    ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache",
    ".tox", "node_modules", "build", "dist", "htmlcov",
})


def _regenerable(rel: str, primary: Path) -> bool:
    if any(part in REGENERABLE_NAMES for part in PurePosixPath(rel).parts):
        return True
    return (primary / rel).exists()


def _primary(wt: Path) -> Optional[Path]:
    """The primary checkout of linked worktree `wt`, read from its gitfile and
    the admin folder's `commondir` (git's own layout) so a sweep over every
    tree pays no extra git call; None when either is missing or unreadable."""
    try:
        pointer = (wt / ".git").read_text(encoding="utf-8", errors="replace").strip()
        if not pointer.startswith("gitdir:"):
            return None
        admin = wt / pointer[len("gitdir:"):].strip()
        common = admin / (admin / "commondir").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return common.resolve().parent


def precious_ignored(wt: Path) -> Optional[List[str]]:
    """Ignored paths in `wt`, relative and `/`-separated, that nothing regenerates.

    Empty when there are none; None when git could not list them or the primary
    could not be resolved, which a caller must treat as not established rather
    than as clean.
    """
    listed = git_run.run_git(["-C", str(wt), "ls-files", "--others", "--ignored",
                              "--exclude-standard", "--directory", "-z"])
    primary = _primary(wt)
    if listed.returncode != 0 or primary is None:
        return None
    return [rel for rel in (e.rstrip("/") for e in listed.stdout.split("\0") if e)
            if not _regenerable(rel, primary)]
