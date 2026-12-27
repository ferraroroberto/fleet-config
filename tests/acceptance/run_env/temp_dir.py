"""The gate runs checks under one private temp folder and fails when any leaves a folder behind.

Pointing `TEMP`, `TMP`, `TMPDIR` and Python's `tempfile.tempdir` at a per-run directory keeps
concurrent lanes from colliding with the check and keeps a failing run from polluting the host's
system temp folder. Each unit's leftover folders are recorded as it finishes, `_temp_dir_leak_check`
fails naming the offending unit(s) and folder(s), and leaving the context removes the per-run root
with read-only attributes cleared so even committed git fixtures vanish.
"""

from __future__ import annotations

import contextlib
import os
import stat
import sys
import tempfile
from pathlib import Path
from typing import Iterator, List, Optional, Set, Tuple

from acceptance.shared import REPO, _Checker

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from throwaway_dir import remove_dir  # noqa: E402

TEMP_ENV_VARS = ("TEMP", "TMP", "TMPDIR")
# Names the per-run root so the check confirms isolation came from this context, not an outer var.
ISOLATED_ENV = "FLEET_GATE_TEMP_DIR"
# Singleton tool caches created once per temp root by external runtimes (Node, Semgrep, pytest).
SINGLETON_TOOL_DIRS = frozenset({"node-compile-cache", "semgrep-mcp"})
PYTEST_DIR_PREFIX = "pytest-of-"

_active_root: Optional[Path] = None
_recorded_leaks: List[Tuple[str, List[str]]] = []
_seen_names: Set[str] = set()


def is_leaked_dir(entry: Path) -> bool:
    """True for a directory entry that is not a known singleton tool cache."""
    if not entry.is_dir():
        return False
    return entry.name not in SINGLETON_TOOL_DIRS and not entry.name.startswith(PYTEST_DIR_PREFIX)


def leaked_dirs(root: Path) -> List[str]:
    """Sorted names of leftover directories under `root`, excluding singleton tool caches."""
    if not root.is_dir():
        return []
    return sorted(entry.name for entry in root.iterdir() if is_leaked_dir(entry))


def record_unit_leaks(unit_name: str) -> List[str]:
    """Attribute any newly leftover directories in the active temp root to `unit_name`."""
    if _active_root is None or not _active_root.is_dir():
        return []
    added = [name for name in leaked_dirs(_active_root) if name not in _seen_names]
    if added:
        _seen_names.update(added)
        _recorded_leaks.append((unit_name, added))
    return added


def unit_leaks(unit_name: str) -> List[str]:
    """The folders `record_unit_leaks` attributed to `unit_name`: what a gate worker reports to its parent."""
    return [name for unit, names in _recorded_leaks if unit == unit_name for name in names]


def add_unit_leaks(unit_name: str, names: List[str]) -> None:
    """Record folders a gate worker's unit left in the worker's own temp root, for this run's leak check."""
    if names:
        _recorded_leaks.append((unit_name, names))


@contextlib.contextmanager
def isolated_temp_dir() -> Iterator[Path]:
    """Point this process and every child at one short per-run temp directory, removed on exit."""
    global _active_root, _recorded_leaks, _seen_names
    run_tmp = Path(tempfile.mkdtemp(prefix="fc-gate-tmp-"))
    before_env = {name: os.environ.get(name) for name in (*TEMP_ENV_VARS, ISOLATED_ENV)}
    before_tempdir = tempfile.tempdir
    prev_state = (_active_root, _recorded_leaks, _seen_names)

    for name in (*TEMP_ENV_VARS, ISOLATED_ENV):
        os.environ[name] = str(run_tmp)
    tempfile.tempdir = str(run_tmp)
    _active_root = run_tmp
    _recorded_leaks = []
    _seen_names = set()
    try:
        yield run_tmp
    finally:
        _active_root, _recorded_leaks, _seen_names = prev_state
        tempfile.tempdir = before_tempdir
        for name, value in before_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        remove_dir(run_tmp)


def _format_leaks(by_unit: List[Tuple[str, List[str]]], extra: List[str]) -> str:
    lines = [f"{unit}: {', '.join(names)}" for unit, names in by_unit]
    if extra:
        lines.append(f"(unattributed): {', '.join(extra)}")
    return "\n".join(lines) + "\nuse throwaway_dir / temp_dir / remove_dir so tests clean up on exit"


def _temp_dir_leak_check() -> Tuple[int, int]:
    """Runs after every check inside `isolated_temp_dir`, so any leaked folder is named by unit."""
    check = _Checker()
    root = _active_root
    isolated = (
        root is not None
        and os.environ.get(ISOLATED_ENV) == str(root)
        and all(os.environ.get(name) == str(root) for name in TEMP_ENV_VARS)
        and tempfile.tempdir == str(root)
    )
    check("temp_dir: the run's checks use an isolated temp folder, not the host temp dir", isolated)
    if isolated and root is not None:
        extra = [name for name in leaked_dirs(root) if name not in _seen_names]
        check(
            "temp_dir: no check left a folder behind in the temp dir",
            not _recorded_leaks and not extra,
            _format_leaks(_recorded_leaks, extra),
        )

    # Self-checks: the filter names leaked dirs while skipping singleton caches, and leaving a nested
    # context deletes read-only files inside it and restores the outer temp root.
    with isolated_temp_dir() as inner:
        (inner / "leaked-fixture").mkdir()
        (inner / "node-compile-cache").mkdir()
        (inner / "semgrep-mcp").mkdir()
        (inner / "pytest-of-demo").mkdir()
        (inner / "note.txt").write_text("x", encoding="utf-8")
        ro_file = inner / "leaked-fixture" / "obj"
        ro_file.write_text("git-object", encoding="utf-8")
        os.chmod(ro_file, stat.S_IREAD)
        check(
            "temp_dir: leaked_dirs names leftover folders and skips singleton tool caches and files",
            leaked_dirs(inner) == ["leaked-fixture"],
        )
    check(
        "temp_dir: leaving isolated_temp_dir deletes read-only contents and restores the outer root",
        not inner.exists() and (not isolated or tempfile.tempdir == str(root)),
    )
    return check.failures, check.total
