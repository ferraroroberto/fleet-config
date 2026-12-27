"""The other records of the window: gate outcomes, the unit ledger, phase histories and gate logs.

Every reader returns None when its source cannot be read, so the report can say unknown.
"""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from lane_log.store import checkout_key
from worktree_residue import WT_SEP

from lane_time.transcript import parse_ts

_PHASE = re.compile(r"(?m)^\[(\d\d):(\d\d):(\d\d) \+\s*[\d.,]+s\] "
                    r"(==> phase: .*|e2e gate: .*|e2e browser phase ended.*)$")
_DONE = re.compile(r"DONE\s+(\S+) \(([\d.]+)s\)")
_GATE_LOG_NAME = re.compile(r"gate|mac.*\.log$", re.I)


def _rows(path: Path) -> Optional[List[Dict[str, Any]]]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _inside(stamp: Any, since: float, until: float) -> bool:
    try:
        return since <= parse_ts(str(stamp)) <= until
    except ValueError:
        return False


def checkout_repos(repos_root: Path, repos: Sequence[str],
                   issues: Iterable[Tuple[str, Optional[int]]]) -> Dict[str, str]:
    """Checkout hash -> repo, for each primary checkout and each lane's issue worktree.

    A recorded gate names its checkout only by that hash.
    """
    names = [(repo, repo) for repo in repos]
    names += [(repo, f"{repo}{WT_SEP}{issue}") for repo, issue in issues if issue is not None]
    return {checkout_key(repos_root / folder): repo for repo, folder in names}


def gate_events(path: Path, since: float, until: float,
                keys: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """Recorded gate runs (`lane-events.jsonl`) in the window, with the first date on record.

    A run whose checkout matches no known folder keeps repo None.
    """
    rows = _rows(path)
    if rows is None:
        return None
    gates = [r for r in rows if r.get("kind") == "gate" and r.get("label") == "gate"]
    return {
        "first": min((str(r.get("ts")) for r in gates), default=None),
        "runs": [{"repo": r.get("repo") or keys.get(str(r.get("checkout_key"))), "red": bool(r.get("exit"))}
                 for r in gates if _inside(r.get("ts"), since, until)],
    }


def unit_ledger(path: Path, since: float, until: float) -> Optional[Dict[str, Any]]:
    """Seconds per unit and per whole gate run from the unit ledger in the window."""
    rows = _rows(path)
    if rows is None:
        return None
    units: Dict[str, List[float]] = defaultdict(list)
    runs = []
    for row in rows:
        if row.get("label") != "gate" or not _inside(row.get("utc"), since, until):
            continue
        if row.get("kind") == "unit" and row.get("seconds") is not None:
            units[str(row.get("unit"))].append(float(row["seconds"]))
        elif row.get("kind") == "run" and row.get("seconds") is not None:
            runs.append(float(row["seconds"]))
    return {"units": dict(units), "runs": runs}


def phase_history(path: Path, since: float, until: float) -> Optional[Dict[str, Any]]:
    """Seconds per gate phase and per test from a repo's `verify-progress-history.log`."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    phases: Dict[str, List[float]] = defaultdict(list)
    tests: Dict[str, List[float]] = defaultdict(list)
    runs = 0
    for run in re.split(r"(?m)^(?=verify-before-ship run started)", text)[1:]:
        started = re.search(r"started (\d{4}-\d\d-\d\d(?: \d\d:\d\d:\d\d)?)", run)
        if not started or not _inside(started.group(1), since, until):
            continue
        runs += 1
        marks = [(m.group(4), int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)))
                 for m in _PHASE.finditer(run)]
        for (name, a), (_, b) in zip(marks, marks[1:]):
            label = re.sub(r"\(.*|\b\d+\b", "", name.replace("==> phase: ", "")).strip(" .:")[:60]
            # Stamps are times of day, so a run that crosses midnight wraps.
            phases[label].append((b - a) % 86400)
        for done in _DONE.finditer(run):
            tests[done.group(1).split("[")[0]].append(float(done.group(2)))
    return {"runs": runs, "phases": dict(phases), "tests": dict(tests)}


def gate_logs(root: Path, repos: Sequence[str], since: float, until: float) -> Optional[Dict[str, Any]]:
    """Saved gate logs under the session temp folders: longest test phase per repo and queue waits.

    These folders are cleaned up over time, so an old window finds fewer logs.
    """
    if not root.is_dir():
        return None
    longest: Dict[str, List[float]] = defaultdict(list)
    waits: List[int] = []
    count = 0
    names = "|".join(re.escape(r) for r in sorted(repos, key=len, reverse=True))
    for folder, subfolders, files in os.walk(root):
        if len(Path(folder).relative_to(root).parts) >= 3:
            subfolders[:] = []
        for name in files:
            if not _GATE_LOG_NAME.search(name):
                continue
            path = os.path.join(folder, name)
            try:
                if not since <= os.path.getmtime(path) <= until or os.path.getsize(path) <= 1024:
                    continue
                with open(path, encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            except OSError:
                continue
            verdicts = re.findall(r"GATE-RESULT: (PASS|FAIL)", text)
            if len(verdicts) != 1:
                continue
            count += 1
            guard = re.search(r"PORT_GUARD=(?:ok|unknown|timeout) waited=(\d+)s", text)
            if guard:
                waits.append(int(guard.group(1)))
            repo = re.search(rf"automation[/\\]+({names}){WT_SEP}\d+", text) if names else None
            seconds = [float(x) for x in re.findall(r"\bin (\d+(?:\.\d+)?)s", text)]
            if repo and seconds and verdicts[0] == "PASS":
                longest[repo.group(1)].append(max(seconds))
    return {"logs": count, "longest": dict(longest), "waits": waits}
