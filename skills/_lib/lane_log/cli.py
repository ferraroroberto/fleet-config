"""`python skills/_lib/lane_log/cli.py <command>` reads and writes the finished-lane log.

- ``summary --since YYYY-MM-DD --public-repos-file <path>``: the by-model markdown table for the window,
  over the repos the file names (one per line, as ``learning-log``'s gather writes it). When the file
  cannot be read or names no repo the output is ``LANE_SUMMARY=unknown reason=...`` and nothing is counted.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402

from lane_log import report, store  # noqa: E402


def _public_repos(path: str) -> Optional[List[str]]:
    """The repo names in ``path``, None when it cannot be read or names none."""
    try:
        names = [line.strip() for line in Path(path).read_text(encoding="utf-8").splitlines()]
    except (OSError, UnicodeError):
        return None
    return [name for name in names if name] or None


def cmd_summary(args: argparse.Namespace) -> int:
    try:
        since = datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc)
    except ValueError:
        print(f"LANE_SUMMARY=unknown reason=--since must be YYYY-MM-DD, got {args.since!r}")
        return 2
    names = _public_repos(args.public_repos_file)
    if names is None:
        print("LANE_SUMMARY=unknown reason=the public repo list could not be read")
        return 3
    today = datetime.now(timezone.utc)
    rows = report.rows_since(store.read_rows(store.log_file()), since, set(names))
    print(report.render(report.summarize(rows), since, today))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    summary = sub.add_parser("summary", help="the weekly by-model table")
    summary.add_argument("--since", required=True)
    summary.add_argument("--public-repos-file", required=True, help="one public repo name per line")
    summary.set_defaults(func=cmd_summary)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
