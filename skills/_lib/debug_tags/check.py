"""Refuse a branch that still adds tagged temporary debug output.

A bug diagnosis may add temporary logs, each carrying one unique tag such as
`[DEBUG-` + `a4f2]` (an id of letters and digits in square brackets), so cleanup
is a single search. This check makes that cleanup provable before a PR opens: it
fails when the branch adds a line carrying such a tag.

  check.py [repo-path] [--base REF]

Prints exactly one of, with the exit code:
  DEBUG_TAGS=clean                                    exit 0
  DEBUG_TAGS=FOUND count=<n>, then FOUND=<path>:<line> per hit   exit 1
  DEBUG_TAGS=NOT_CONFIRMED reason=<text>               exit 2

`NOT_CONFIRMED` (no base ref, git failed, an unreadable file) is its own state and
never reads as clean. Scans the working tree against the merge-base with the
default branch, so committed, staged, unstaged and new untracked files all count.
stdlib only.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from resting_check import branch_diff  # noqa: E402
from resting_check.branch_diff import AddedLine  # noqa: E402

#: A real tag has a concrete id, so the placeholder `[DEBUG-<id>]` in docs never matches.
TAG_RE = re.compile(r"\[DEBUG-[0-9A-Za-z]+\]")
Hit = Tuple[str, int]


def tagged_lines(added: Dict[str, List[AddedLine]]) -> List[Hit]:
    return [(path, row.number) for path, rows in added.items() for row in rows if TAG_RE.search(row.text)]


def parse_added(diff: str) -> List[Hit]:
    """`(path, new line number)` for every added line carrying a tag in a `--unified=0` diff."""
    return tagged_lines(branch_diff.parse_added(diff))


def scan(repo: Path, base: Optional[str] = None) -> "List[Hit] | str":
    """Tagged added lines against the merge-base with `base`, or a reason string when it cannot be established."""
    diff = branch_diff.read(repo, base)
    return diff if isinstance(diff, str) else tagged_lines(diff.added)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("repo", nargs="?", default=".", type=Path)
    parser.add_argument("--base", default=None, help="ref to diff against (default: the default branch)")
    args = parser.parse_args(argv)
    result = scan(args.repo.resolve(), args.base)
    if isinstance(result, str):
        print(f"DEBUG_TAGS=NOT_CONFIRMED reason={result}")
        return 2
    if not result:
        print("DEBUG_TAGS=clean")
        return 0
    print(f"DEBUG_TAGS=FOUND count={len(result)} remove each tagged debug line before the PR")
    for path, line in result:
        print(f"FOUND={path}:{line}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
