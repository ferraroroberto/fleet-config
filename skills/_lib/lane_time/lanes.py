"""Find the lane transcripts of a window and read them."""

from __future__ import annotations

import glob
import os
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from worktree_residue import WT_SEP

from lane_time.transcript import MIN_BYTES, read_lane

BUSIEST = 6
_PROJECT = re.compile(rf"^[a-z]--automation-(.+?)(?:{WT_SEP}\d+.*)?$", re.I)


def candidates(root: Path, since: float, repos: Optional[Sequence[str]]) -> Tuple[List[Tuple[str, str]], Counter]:
    """(repo, transcript) pairs changed since `since`, and per repo how many were too small to be a lane."""
    found: List[Tuple[str, str]] = []
    small: Counter = Counter()
    for path in glob.glob(str(root / "*" / "*.jsonl")):
        match = _PROJECT.match(os.path.basename(os.path.dirname(path)))
        if not match or (repos and match.group(1) not in repos):
            continue
        try:
            stat = os.stat(path)
        except OSError:
            continue
        if stat.st_mtime < since:
            continue
        if stat.st_size <= MIN_BYTES:
            small[match.group(1)] += 1
            continue
        found.append((match.group(1), path))
    return sorted(found, key=lambda pair: pair[1]), small


def collect(root: Path, since: float, until: float, repos: Optional[Sequence[str]],
            workers: int = 1) -> Dict[str, Any]:
    """The window's lanes for `repos`, or for the busiest repos when none are named."""
    found, small = candidates(root, since, repos)
    reader = partial(read_lane, since=since, until=until)
    paths = [path for _, path in found]
    if workers > 1 and len(paths) > 1:
        with ProcessPoolExecutor(workers) as pool:
            results = list(pool.map(reader, paths, chunksize=2))
    else:
        results = [reader(path) for path in paths]
    lanes, unreadable = [], 0
    for (repo, _), lane in zip(found, results):
        if lane is None:
            continue
        if "error" in lane:
            unreadable += 1
            continue
        lanes.append(dict(lane, repo=repo))
    counts = Counter(lane["repo"] for lane in lanes)
    chosen = list(repos) if repos else [repo for repo, _ in counts.most_common(BUSIEST)]
    return {
        "repos": chosen,
        "lanes": [lane for lane in lanes if lane["repo"] in chosen],
        "root_readable": root.is_dir(),
        "unreadable": unreadable,
        "too_small": sum(small[repo] for repo in chosen),
    }
