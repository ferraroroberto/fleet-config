"""Delete OneDrive's old Microsoft Lists sync logs, which OneDrive never removes itself.

A weekly app-launcher Job runs this with no arguments. It deletes files older than
14 days under one folder, ``%LOCALAPPDATA%\\Microsoft\\OneDrive\\logs\\ListSync\\Local``,
and nothing else: there is no option that points it at another path.

    listsync_prune.py              delete, then report
    listsync_prune.py --dry-run    list what would go; delete nothing

Exit 0: done (files in use are skipped and counted), or no folder to prune.
Exit 2: refused, because the folder resolves to somewhere else.
Exit 3: not confirmed, because part of the folder could not be read.
"""

from __future__ import annotations

import argparse
import logging
import os
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

log = logging.getLogger("listsync_prune")

SUBTREE = ("Microsoft", "OneDrive", "logs", "ListSync", "Local")
# Two weeks keeps enough history to diagnose a recent sync fault.
MAX_AGE_DAYS = 14
# The folder can hold hundreds of thousands of files; a line this often shows the run is alive.
PROGRESS_EVERY = 100_000

EXIT_OK, EXIT_REFUSED, EXIT_UNCONFIRMED = 0, 2, 3


class Refused(Exception):
    """The folder to prune is not provably the one this script owns."""


@dataclass
class Totals:
    deleted: int = 0
    freed: int = 0
    skipped: int = 0
    links: int = 0
    remaining: int = 0
    seen: int = 0
    unread: int = 0


def target_folder() -> Path:
    """The one folder this script may prune, resolved for the user running it."""
    base = os.environ.get("LOCALAPPDATA", "")
    if not base or not Path(base).is_absolute():
        raise Refused("LOCALAPPDATA is not set to an absolute path")
    expected = Path(base).resolve().joinpath(*SUBTREE)
    actual = Path(base).joinpath(*SUBTREE).resolve()
    if os.path.normcase(actual) != os.path.normcase(expected):
        raise Refused(f"the ListSync folder is redirected to {actual}")
    return actual


def _is_link(info: os.stat_result) -> bool:
    """A symlink or junction: following one would leave the folder."""
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(reparse) or stat.S_ISLNK(info.st_mode)


def prune(root: Path, *, dry_run: bool, now: float) -> Totals:
    """Walk ``root`` once, deleting (or listing) every file past the age limit."""
    cutoff = now - MAX_AGE_DAYS * 86400
    totals = Totals()
    pending: List[str] = [str(root)]
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    _visit(entry, root, cutoff, dry_run, totals, pending)
        except OSError as exc:
            totals.unread += 1
            log.warning("⚠️ could not read %s: %s", folder, exc)
    return totals


def _visit(entry: os.DirEntry, root: Path, cutoff: float, dry_run: bool, totals: Totals, pending: List[str]) -> None:
    try:
        info = entry.stat(follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as exc:
        totals.unread += 1
        log.warning("⚠️ could not read %s: %s", entry.path, exc)
        return
    if _is_link(info):
        totals.links += 1
        return
    if stat.S_ISDIR(info.st_mode):
        pending.append(entry.path)
        return

    totals.seen += 1
    if totals.seen % PROGRESS_EVERY == 0:
        log.info("ℹ️ %s files checked", f"{totals.seen:,}")
    if info.st_mtime >= cutoff:
        totals.remaining += info.st_size
        return
    if dry_run:
        log.info("would delete %s", os.path.relpath(entry.path, root))
        totals.remaining += info.st_size
    else:
        try:
            os.remove(entry.path)
        except FileNotFoundError:
            return
        except OSError:
            totals.skipped += 1
            totals.remaining += info.st_size
            return
    totals.deleted += 1
    totals.freed += info.st_size


def _size(count: int) -> str:
    value = float(count)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def report(totals: Totals, *, dry_run: bool) -> None:
    deleted, freed = ("Would delete", "Would free") if dry_run else ("Files deleted", "Space freed")
    log.info("%s: %s", deleted, f"{totals.deleted:,}")
    log.info("%s: %s", freed, _size(totals.freed))
    log.info("Files skipped (in use or protected): %s", f"{totals.skipped:,}")
    if totals.links:
        log.info("Links left alone: %s", f"{totals.links:,}")
    floor = "at least " if totals.unread else ""
    log.info("Folder size now: %s%s", floor, _size(totals.remaining))
    if totals.unread:
        log.warning("⚠️ Not confirmed: %s item(s) could not be read", f"{totals.unread:,}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="list what would go; delete nothing")
    args = parser.parse_args(argv)
    try:
        root = target_folder()
        root.stat()
    except Refused as exc:
        log.error("❌ Refused: %s", exc)
        return EXIT_REFUSED
    except FileNotFoundError:
        log.info("✅ Nothing to do: the ListSync log folder does not exist")
        return EXIT_OK
    except OSError as exc:
        log.warning("⚠️ Not confirmed: the ListSync log folder could not be read: %s", exc)
        return EXIT_UNCONFIRMED

    log.info("ℹ️ %s files older than %d days under %s",
             "Listing" if args.dry_run else "Deleting", MAX_AGE_DAYS, root)
    totals = prune(root, dry_run=args.dry_run, now=time.time())
    report(totals, dry_run=args.dry_run)
    return EXIT_UNCONFIRMED if totals.unread else EXIT_OK


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    sys.exit(main())
