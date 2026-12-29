"""Where gates ran, counted from the lane event stream (`lane_log/store.py`), and which merges relied on a host.

A merge is matched to its gate by tree: a squash merge whose tree is the one a passing gate ran on was proven
by that gate. A merge with no such row is `unmatched` (gated before the log began, or merged onto a moved
base), never counted as local. A row without a host is `unknown`, never local.
"""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from fleet_core.fleet_repo_scan import default_ref, iter_fleet_repos
from git_run import run_git
from lane_log import store

from gate_remote.route import GATE_LABEL

UNKNOWN = "unknown"
UNMATCHED = "unmatched"
GIT_TIMEOUT_S = 30


class Merge(NamedTuple):
    repo: str
    tree: str


def gates(events: Iterable[Dict[str, Any]], since: datetime) -> List[Dict[str, Any]]:
    """The runs of a repo's own gate since `since`."""
    return [e for e in events if e.get("kind") == store.KIND_GATE and e.get("label") == GATE_LABEL
            and (store.parse_ts(e.get("ts")) or since) >= since]


def _host(row: Dict[str, Any]) -> str:
    where = row.get("where")
    return where if isinstance(where, str) and where else UNKNOWN


def merges(root: Path, since: datetime, projects_toml: Optional[Path] = None) -> Tuple[List[Merge], List[str]]:
    """Commits on each active fleet repo's default branch since `since`, and the repos that could not be read."""
    found, unread = [], []
    for repo in iter_fleet_repos(root, projects_toml=projects_toml):
        ref = default_ref(repo)
        try:
            res = run_git(["-C", str(repo), "log", "--first-parent", f"--since={since.isoformat()}", "--format=%T",
                           ref or "HEAD"], timeout=GIT_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            res = None
        if ref is None or res is None or res.returncode != 0:
            unread.append(repo.name)
            continue
        found += [Merge(repo.name, tree) for tree in res.stdout.split()]
    return found, unread


def _share(counts: Dict[str, int]) -> str:
    total = sum(counts.values())
    return " ".join(f"{host}={n} ({100 * n / total:.0f}%)" for host, n in sorted(counts.items(), key=lambda c: (-c[1], c[0])))


def report(rows: List[Dict[str, Any]], landed: Optional[List[Merge]] = None, unread: Iterable[str] = ()) -> List[str]:
    """One line for the runs per host, one per host's median time, one for the merges."""
    if not rows:
        return ["GATE_HISTORY=unknown reason=no gate run recorded in that time"]
    runs: Dict[str, int] = {}
    times: Dict[str, List[float]] = {}
    passed: Dict[str, str] = {}
    for row in rows:
        host = _host(row)
        runs[host] = runs.get(host, 0) + 1
        if isinstance(row.get("seconds"), (int, float)):
            times.setdefault(host, []).append(float(row["seconds"]))
        if row.get("exit") == 0 and isinstance(row.get("wtree"), str):
            passed[row["wtree"]] = host
    lines = [f"GATE_HISTORY=ok runs={len(rows)} {_share(runs)}"]
    lines += [f"MEDIAN_SECONDS {host}={sorted(seen)[len(seen) // 2]:.0f}" for host, seen in sorted(times.items())]
    if landed:
        relied: Dict[str, int] = {}
        for merge in landed:
            host = passed.get(merge.tree, UNMATCHED)
            relied[host] = relied.get(host, 0) + 1
        lines.append(f"MERGES={len(landed)} {_share(relied)}")
    lines += [f"NOT_READ={name}" for name in unread]
    return lines
