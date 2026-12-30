"""List the newest screenshots for the `/screen` skill.

The folder is `[global] screenshot_dir` in the machine-local hooks/projects.toml:
where screenshots land is a fact about the machine, so there is no default.

Prints one absolute path per line, oldest first. Each way of having nothing to
list has its own message and exit code: 2 not configured, 3 folder missing,
4 no matching file.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fleet_core import fleet_repo_scan  # noqa: E402

EXIT_NOT_CONFIGURED = 2
EXIT_NO_FOLDER = 3
EXIT_NO_FILES = 4
SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")
_SPEC = re.compile(r"^(\d+)(m?)$")


def configured_dir(projects_toml: Optional[Path] = None) -> Optional[Path]:
    """The screenshot folder, or None when the key is unset or still a `<placeholder>`."""
    path = projects_toml or fleet_repo_scan._DEFAULT_PROJECTS_TOML
    try:
        toml = fleet_repo_scan.load_projects_toml(path)
    except fleet_repo_scan.ProjectsTomlMissing:
        return None
    raw = str(toml.get("global", {}).get("screenshot_dir") or "")
    if not raw or "<" in raw:
        return None
    return Path(raw).expanduser()


def pick(folder: Path, count: Optional[int] = None, minutes: Optional[int] = None,
         now: Optional[float] = None) -> List[Path]:
    """The newest `count` images, or those modified in the last `minutes`; oldest first."""
    images = sorted(
        (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUFFIXES),
        key=lambda p: p.stat().st_mtime,
    )
    if minutes is not None:
        cutoff = (time.time() if now is None else now) - minutes * 60
        return [p for p in images if p.stat().st_mtime > cutoff]
    return images[-count:] if count else []


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("spec", nargs="?", default="1",
                        help="N for the newest N files, Nm for the last N minutes.")
    parser.add_argument("--config", type=Path, help="Path to projects.toml.")
    args = parser.parse_args(argv)
    spec = _SPEC.match(args.spec)
    if not spec or int(spec.group(1)) < 1:
        parser.error(f"spec must be N or Nm with N >= 1, got {args.spec!r}")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    folder = configured_dir(args.config)
    if folder is None:
        print("❌ Screenshot folder not configured: set screenshot_dir in the [global] "
              "table of hooks/projects.toml.")
        return EXIT_NOT_CONFIGURED
    if not folder.is_dir():
        print(f"❌ Screenshot folder does not exist: {folder}")
        return EXIT_NO_FOLDER

    number = int(spec.group(1))
    minutes = number if spec.group(2) else None
    files = pick(folder, count=None if minutes else number, minutes=minutes)
    if not files:
        what = f"modified in the last {number} minutes" if minutes else f"found in {folder}"
        print(f"❌ No screenshots {what}.")
        return EXIT_NO_FILES
    for path in files:
        print(path.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
