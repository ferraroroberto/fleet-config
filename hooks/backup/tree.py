"""Whole-tree file operations that report progress and never cross a link.

The snapshot, `latest/` and `archive/` trees hold tens of thousands of files, so
they are read one directory listing at a time rather than one `stat` per file,
and every walk here beats the heartbeat (`progress.py`).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import stat
from pathlib import Path
from typing import Iterable, Iterator, List, Optional, Tuple

from .progress import beat


def tree_key(rel: str) -> str:
    """A relative path in the form two listings can be compared by (case-blind on Windows)."""
    return os.path.normcase(rel)


def sha256_file(path: Path, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for count, block in enumerate(iter(lambda: handle.read(chunk), b"")):
            digest.update(block)
            if count:
                beat("hashing a large file")
    return digest.hexdigest()


def _entry_is_link(entry: "os.DirEntry[str]") -> bool:
    """True for a symlink or a Windows junction, from the listing alone (no extra stat)."""
    if entry.is_symlink():
        return True
    attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def iter_files(root: Path, step: str,
               empty_dirs: Optional[List[Path]] = None) -> Iterator[Tuple[str, "os.DirEntry[str]"]]:
    """Yield `(relative_posix_path, entry)` for every file under `root`.

    A directory that cannot be listed contributes nothing, so a caller asking
    "is this file there?" hears no and redoes the work, where any real error
    surfaces. `empty_dirs`, when given, collects directories with no entries.
    """
    stack: List[Tuple[str, str]] = [(str(root), "")]
    seen = 0
    while stack:
        current, prefix = stack.pop()
        beat(step, seen)
        try:
            with os.scandir(current) as listing:
                entries = list(listing)
        except OSError:
            continue
        if not entries and prefix and empty_dirs is not None:
            empty_dirs.append(Path(current))
        for entry in entries:
            seen += 1
            beat(step, seen)
            if not entry.is_dir(follow_symlinks=False):
                yield f"{prefix}{entry.name}", entry
            elif not _entry_is_link(entry):
                stack.append((entry.path, f"{prefix}{entry.name}/"))


def remove_empty_dirs(root: Path, candidates: Iterable[Path], step: str) -> None:
    """Remove each candidate that is empty, then any parent that leaves empty, up to `root`.

    `rmdir` refuses a non-empty directory, so no listing is needed and the cost
    follows the candidates rather than the size of the tree.
    """
    for count, candidate in enumerate(candidates, 1):
        beat(step, count)
        current = candidate
        while current != root and root in current.parents:
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent


def remove_tree(root: Path, step: str) -> None:
    """Delete `root` entry by entry, ignoring what cannot be removed.

    `shutil.rmtree` is one silent call for however long a snapshot takes to
    delete. A link or junction is removed itself, its target never entered.
    """
    stack: List[Tuple[str, bool]] = [(str(root), False)]
    removed = 0
    while stack:
        current, emptied = stack.pop()
        beat(step, removed)
        if emptied:
            with contextlib.suppress(OSError):
                os.rmdir(current)
            continue
        try:
            with os.scandir(current) as listing:
                entries = list(listing)
        except OSError:
            continue
        stack.append((current, True))
        for entry in entries:
            if entry.is_dir(follow_symlinks=False) and not _entry_is_link(entry):
                stack.append((entry.path, False))
                continue
            with contextlib.suppress(OSError):
                os.unlink(entry.path)
                removed += 1
            beat(step, removed)
