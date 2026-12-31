"""Unit tests for skills/_lib/listsync_prune.py (fleet-config#2172).

Every case runs `main` against a throwaway LOCALAPPDATA, so the real OneDrive folder is never read.

Run: `.venv/Scripts/python.exe tests/unit/listsync_prune/test_listsync_prune.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import io
import logging
import os
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import listsync_prune as lp  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

_h = CheckHarness()
check = _h.check


def run(local_app_data: str, *argv: str) -> Tuple[int, str]:
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    lp.log.addHandler(handler)
    lp.log.setLevel(logging.INFO)
    try:
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": local_app_data}):
            code = lp.main(list(argv))
    finally:
        lp.log.removeHandler(handler)
    return code, out.getvalue()


def put(path: Path, days_old: float, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    stamp = time.time() - days_old * 86400
    os.utime(path, (stamp, stamp))
    return path


def junction(link: Path, target: Path) -> Optional[str]:
    """Make a directory junction; the reason when this machine cannot."""
    try:
        import _winapi

        link.parent.mkdir(parents=True, exist_ok=True)
        _winapi.CreateJunction(str(target), str(link))
    except (ImportError, AttributeError, OSError) as exc:
        return str(exc)
    return None


def tree() -> Tuple[Path, Path, List[Path], List[Path]]:
    """(LOCALAPPDATA, the ListSync folder, files past the limit, files that must survive)."""
    base = throwaway_dir("listsync-")
    root = base.joinpath(*lp.SUBTREE)
    old = [put(root / "a.log", 30), put(root / "sub" / "b.log", 15)]
    kept = [
        put(root / "new.log", 1),
        put(root / "sub" / "almost.log", 13),
        put(root.parent / "sibling.log", 400),
        put(base / "Microsoft" / "OneDrive" / "logs" / "Business1" / "other.log", 400),
    ]
    return base, root, old, kept


def test_dry_run_and_real_run() -> None:
    base, root, old, kept = tree()
    code, text = run(str(base), "--dry-run")
    check(code == 0, f"dry run exits 0: {code}")
    check("would delete a.log" in text and f"would delete sub{os.sep}b.log" in text, f"dry run lists old files: {text}")
    check("new.log" not in text and "almost.log" not in text, "dry run does not list recent files")
    check("Would delete: 2" in text and "Would free: 20 B" in text, f"dry run totals: {text}")
    check(all(p.exists() for p in old + kept), "dry run deletes nothing")

    code, text = run(str(base))
    check(code == 0, f"real run exits 0: {code}")
    check(not any(p.exists() for p in old), "files older than 14 days are deleted")
    check(all(p.exists() for p in kept), "recent files and everything outside the folder survive")
    check("Files deleted: 2" in text and "Space freed: 20 B" in text, f"report totals: {text}")
    check("Folder size now: 20 B" in text, f"remaining size is the recent files: {text}")


def test_file_in_use_is_skipped() -> None:
    base, root, old, _ = tree()
    real_remove = os.remove

    def busy(path: str) -> None:
        if path.endswith("a.log"):
            raise PermissionError("in use")
        real_remove(path)

    with mock.patch.object(lp.os, "remove", busy):
        code, text = run(str(base))
    check(code == 0, f"a file in use is not fatal: {code}")
    check(old[0].exists() and not old[1].exists(), "the busy file stays, the rest goes")
    check("Files deleted: 1" in text and "(in use or protected): 1" in text, f"the skip is counted: {text}")
    check("Folder size now: 30 B" in text, f"a skipped file counts in the remaining size: {text}")


def test_missing_folder_and_refusals() -> None:
    empty = throwaway_dir("listsync-empty-")
    code, text = run(str(empty))
    check(code == 0 and "Nothing to do" in text, f"a missing folder is clean: {code} {text}")
    for value in ("", "relative\\path"):
        code, text = run(value)
        check(code == lp.EXIT_REFUSED and "Refused" in text, f"LOCALAPPDATA={value!r} is refused: {code} {text}")


def test_unreadable_folder_is_not_confirmed() -> None:
    base, root, _, _ = tree()
    real_scandir = os.scandir

    def denied(path: str):
        if str(path).endswith("sub"):
            raise PermissionError("denied")
        return real_scandir(path)

    with mock.patch.object(lp.os, "scandir", denied):
        code, text = run(str(base))
    check(code == lp.EXIT_UNCONFIRMED, f"an unread folder is not a pass: {code}")
    check("Folder size now: at least" in text and "Not confirmed" in text, f"the report says so: {text}")


def test_junctions_are_never_followed() -> None:
    base, root, _, _ = tree()
    outside = throwaway_dir("listsync-outside-")
    victim = put(outside / "victim.log", 400)
    why = junction(root / "linked", outside)
    if why:
        _h.skip(f"junctions cannot be made here, so link handling was not checked: {why}")
        return
    code, text = run(str(base))
    check(code == 0 and victim.exists(), "a junction inside the folder is not followed")
    check("Links left alone: 1" in text, f"the link is reported: {text}")

    redirected = throwaway_dir("listsync-redirect-")
    junction(redirected.joinpath(*lp.SUBTREE), outside)
    code, text = run(str(redirected))
    check(code == lp.EXIT_REFUSED and victim.exists(), f"a redirected ListSync folder is refused: {code} {text}")


test_dry_run_and_real_run()
test_file_in_use_is_skipped()
test_missing_folder_and_refusals()
test_unreadable_folder_is_not_confirmed()
test_junctions_are_never_followed()
_h.report_and_exit("test_listsync_prune")
