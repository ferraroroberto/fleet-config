"""What a branch changed against its merge-base: paths, added lines, numstat, and a file's text at the base.

The one reader of that diff: `resting_check`, `debug_tags` and `instruction_delta` all read it here.

Working tree against the merge-base, so committed, staged, unstaged and new untracked files all
count -- the check runs before a commit as often as after one. Every reader returns `None` when
git could not answer, never an empty result: an unread diff is not a clean one.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import git_run  # noqa: E402

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class AddedLine(NamedTuple):
    number: int
    text: str


class BranchDiff(NamedTuple):
    base: str
    paths: List[str]
    added: Dict[str, List[AddedLine]]
    numstat: str
    untracked: List[str]


def merge_base(repo: Path, base: Optional[str] = None) -> Optional[str]:
    ref = base or git_run.resolve_default_branch_ref(repo)
    res = git_run.run_git(["-C", str(repo), "merge-base", ref, "HEAD"])
    return res.stdout.strip() if res.returncode == 0 and res.stdout.strip() else None


def parse_added(diff_text: str) -> Dict[str, List[AddedLine]]:
    """``{path: added lines with their new line numbers}`` from `git diff -U0` output; a deleted file has no entry."""
    added: Dict[str, List[AddedLine]] = {}
    current: Optional[str] = None
    number = 0
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            current = target[2:] if target.startswith("b/") else None
            if current is not None:
                added.setdefault(current, [])
        elif (hunk := HUNK_RE.match(line)) is not None:
            number = int(hunk.group(1))
        elif line.startswith("+") and current is not None:
            added[current].append(AddedLine(number, line[1:]))
            number += 1
    return added


def read(repo: Path, base: Optional[str] = None) -> "BranchDiff | str":
    """The branch's diff, or a reason string when git could not produce it."""
    sha = merge_base(repo, base)
    if sha is None:
        return f"no merge-base with {base or git_run.resolve_default_branch_ref(repo)}"
    names = git_run.run_git(["-C", str(repo), "diff", "--name-only", sha, "--"])
    if names.returncode != 0:
        return f"git diff failed ({names.returncode})"
    patch = git_run.run_git(["-C", str(repo), "diff", "-U0", "--no-color", "--no-ext-diff", sha, "--"])
    if patch.returncode != 0:
        return f"git diff failed ({patch.returncode})"
    stat = git_run.run_git(["-C", str(repo), "diff", "--numstat", sha, "--"])
    if stat.returncode != 0:
        return f"git diff failed ({stat.returncode})"
    untracked = git_run.run_git(["-C", str(repo), "ls-files", "--others", "--exclude-standard"])
    if untracked.returncode != 0:
        return f"git ls-files failed ({untracked.returncode})"
    paths = [p.strip() for p in names.stdout.splitlines() if p.strip()]
    added = parse_added(patch.stdout)
    new_files = [p.strip() for p in untracked.stdout.splitlines() if p.strip()]
    for path in new_files:
        paths.append(path)
        try:
            text = (repo / path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return f"cannot read {path}: {exc}"
        added[path] = [AddedLine(n, row) for n, row in enumerate(text.splitlines(), 1)]
    return BranchDiff(sha, sorted(set(paths)), added, stat.stdout, new_files)


def show(repo: Path, ref: str, path: str) -> Optional[str]:
    """`path`'s text at `ref`, or `None` when it did not exist there."""
    res = git_run.run_git(["-C", str(repo), "show", f"{ref}:{path}"])
    return res.stdout if res.returncode == 0 else None


def tracked(repo: Path) -> Optional[List[str]]:
    res = git_run.run_git(["-C", str(repo), "ls-files"])
    return [p for p in res.stdout.splitlines() if p] if res.returncode == 0 else None
