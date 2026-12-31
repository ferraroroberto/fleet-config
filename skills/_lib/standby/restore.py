"""Restore the newest backup snapshot into place, checking every copied file against its manifest.

Reads the plain-file legs `hooks/backup_private.py` writes (`<leg>/latest/<group>/<path>` beside a
`manifest.json`). Only files that differ in size or time are copied, so a weekly run moves the week's
changes and not the whole history. Nothing is ever deleted except a restored database's stale sidecars.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple

import git_run

from standby.config import LEGS, Project, State, Step

COPY_WORKERS = 8
#: File systems store times at different precision (exFAT rounds to 2 s).
MTIME_SLACK_S = 2.0
#: Free space left alone, so a restore never fills the system drive.
SPARE_BYTES = 5 * 1024 ** 3
#: Files already in place are trusted by size and time; this many are re-read to prove that trust.
SAMPLE = 50
DB_SUFFIXES = (".sqlite3", ".sqlite", ".db")
SIDECARS = ("-wal", "-shm", "-journal")
TEMP_SUFFIX = ".standby-part"


@dataclass(frozen=True)
class Item:
    source: Path
    target: Path
    size: int
    mtime: float
    sha256: str


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _tracked(repo: Path) -> Optional[Set[str]]:
    listed = git_run.run_git(["-C", str(repo), "ls-files", "-z"])
    return {name.casefold() for name in listed.stdout.split("\0") if name} if listed.returncode == 0 else None


def _targets(leg: str, manifest: Dict[str, Any], projects: List[Project], user_home: Path) -> Dict[str, Path]:
    """Group name -> the folder its files belong in. A group with no home here is left out."""
    if leg == "repos":
        return {project.name: project.path for project in projects if (project.path / ".git").exists()}
    if leg == "claude_sessions":
        return {"projects": user_home / ".claude" / "projects"}
    if leg == "codex_sessions":
        return {"codex": user_home / ".codex"}
    return {"sqlite": Path(manifest["source"])}


def _safe(rel: str) -> bool:
    path = PurePosixPath(rel.replace("\\", "/"))
    return not path.is_absolute() and ".." not in path.parts and ":" not in rel


def _in_place(item: Item) -> bool:
    try:
        found = item.target.stat()
    except OSError:
        return False
    return found.st_size == item.size and abs(found.st_mtime - item.mtime) <= MTIME_SLACK_S


def _copy(item: Item) -> str:
    """Copy one file through a temporary name; the reason it failed, or an empty string."""
    part = item.target.with_name(item.target.name + TEMP_SUFFIX)
    try:
        # runtime-write-exempt: restores the machine's own ignored files into each repo, this one's hooks/ included
        item.target.parent.mkdir(parents=True, exist_ok=True)
        # runtime-write-exempt: restores the machine's own ignored files into each repo, this one's hooks/ included
        shutil.copyfile(item.source, part)
        if _sha256(part) != item.sha256:
            part.unlink()
            return "does not match its manifest hash"
        os.utime(part, (item.mtime, item.mtime))
        if item.target.suffix.lower() in DB_SUFFIXES:
            for suffix in SIDECARS:
                item.target.with_name(item.target.name + suffix).unlink(missing_ok=True)
        # runtime-write-exempt: restores the machine's own ignored files into each repo, this one's hooks/ included
        os.replace(part, item.target)  # must-use-exempt: moves a hash-checked copy into place; no text is written
    except OSError as exc:
        return str(exc)  # security-exempt: a local command prints it to the machine's owner; no server sends it
    return ""


def _collect(latest: Path, manifest: Dict[str, Any], targets: Dict[str, Path], leg: str) -> Tuple[List[Item], List[str]]:
    """The files to have in place, and why any listed one was refused."""
    items, refused = [], []
    for group, folder in targets.items():
        tracked = _tracked(folder) if leg == "repos" else set()
        if tracked is None:
            refused.append(f"{group}: its tracked files could not be listed")
            continue
        for entry in manifest["groups"].get(group, {}).get("files", []):
            rel = entry["path"]
            if not _safe(rel):
                refused.append(f"{group}/{rel}: leaves its folder")
            elif rel.replace("\\", "/").casefold() not in tracked:
                items.append(Item(latest / group / rel, folder / rel, entry["size"], entry["mtime"], entry["sha256"]))
    return items, refused


def _read_manifest(leg_root: Path, expected_leg: str) -> Tuple[Optional[Dict[str, Any]], str]:
    path = leg_root / "latest" / "manifest.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"no readable snapshot at {path.parent}: {exc}"
    if manifest.get("leg") != expected_leg:
        return None, f"{leg_root} holds the {manifest.get('leg')!r} leg, expected {expected_leg!r}"
    if manifest.get("status") != "ok":
        return None, f"the newest snapshot ended {manifest.get('status')!r}, so it is not restored"
    return manifest, ""


def _room_problem(items: List[Item]) -> str:
    """Space per destination drive: a restore that cannot finish does not start."""
    needed: Dict[str, int] = {}
    for item in items:
        needed[item.target.anchor] = needed.get(item.target.anchor, 0) + item.size
    for anchor, size in needed.items():
        free = shutil.disk_usage(anchor).free
        if free - size < SPARE_BYTES:
            return f"{anchor} has {free / 1e9:.0f} GB free and the restore needs {size / 1e9:.0f} GB plus a margin"
    return ""


def restore_leg(leg: str, leg_root: Path, projects: List[Project], max_age_hours: float,
                user_home: Optional[Path] = None, now: Optional[datetime] = None) -> Step:
    name = f"restore {leg}"
    manifest, why = _read_manifest(leg_root, LEGS[leg])
    if manifest is None:
        return Step(name, State.FAIL, why)
    try:
        targets = _targets(leg, manifest, projects, user_home or Path.home())
        items, problems = _collect(leg_root / "latest", manifest, targets, leg)
        finished = datetime.fromisoformat(manifest["finished_at"])
    except (KeyError, TypeError, ValueError) as exc:
        return Step(name, State.UNKNOWN, f"the manifest has an unexpected shape: {exc!r}")
    if not items:
        return Step(name, State.FAIL, "; ".join(problems[:5]) or "the snapshot lists no file that belongs here")

    with ThreadPoolExecutor(max_workers=COPY_WORKERS) as pool:
        placed = list(pool.map(_in_place, items))
        present = [item for item, there in zip(items, placed) if there]
        wanted = [item for item, there in zip(items, placed) if not there]
        room = _room_problem(wanted)
        if room:
            return Step(name, State.FAIL, room)
        problems += [f"{item.target}: {why}" for item, why in zip(wanted, pool.map(_copy, wanted)) if why]
        for item in random.sample(present, min(SAMPLE, len(present))):
            try:
                if _sha256(item.target) != item.sha256:
                    problems.append(f"{item.target}: has the snapshot's size and time but other content")
            except OSError as exc:
                problems.append(f"{item.target}: {exc}")

    age = ((now or datetime.now(timezone.utc)) - finished).total_seconds() / 3600
    detail = f"{len(wanted)} files to copy, {len(present)} already in place, snapshot {age:.0f} h old"
    left_out = sorted(set(manifest["groups"]) - set(targets))
    if left_out:
        detail += f", {len(left_out)} groups with no repo here"
    if problems:
        return Step(name, State.FAIL, f"{detail}; {len(problems)} problems, first: {'; '.join(problems[:3])}")
    if age > max_age_hours:
        return Step(name, State.FAIL, f"{detail}; restored, but older than the {max_age_hours:.0f} h limit")
    return Step(name, State.PASS, detail)
