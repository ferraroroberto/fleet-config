"""Is a vendored copy that differs from the scaffold only behind it, or changed in the app?

The scaffold's git history tells the two apart: content the scaffold once
committed is a copy waiting for a re-vendor, anything else is the app's own
edit. The `vendored` lens reports the answer per differing file, so
`/design-sync`'s `filing` section and project-scaffolding's design lint gate
stage read one judgment instead of each making its own.

What git or the filesystem cannot establish is `unconfirmed`, with the reason --
never `behind`.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional

# Sibling top-level module in skills/_lib, reached as `files.py` reaches it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import git_run  # noqa: E402

from .files import VENDORED_GROUPS  # noqa: E402

BEHIND, EDITED, DELETED, UNCONFIRMED = "behind", "edited", "deleted", "unconfirmed"
#: File verdicts of the `vendored` lens that need a state; the others match the scaffold.
DIFFERING = ("FORKED", "MISSING", "UNREADABLE")

SPRITE_SYMBOL_RE = re.compile(
    r'<symbol\b[^>]*\bid=["\']([^"\']+)["\'][^>]*>.*?</symbol>', re.S)
_GIT_TIMEOUT_S = 60
_GROUP_RE = re.compile(rf"/_vendored/(?:{'|'.join(VENDORED_GROUPS)})/")


class _Unconfirmed(RuntimeError):
    """Git or the filesystem could not say whether a copy is behind or edited."""


def _git(repo: Path, *args: str, stdin_data: Optional[bytes] = None) -> bytes:
    try:
        out = git_run.run_git_bytes(["-C", str(repo), "-c", "core.quotepath=off", *args], timeout=_GIT_TIMEOUT_S,
                                    stdin_data=stdin_data)
    except (OSError, subprocess.SubprocessError) as exc:
        raise _Unconfirmed(f"git {args[0]} in {repo.name} could not run: {exc}") from exc
    if out.returncode != 0:
        raise _Unconfirmed(f"git {args[0]} in {repo.name} exited {out.returncode}")
    return out.stdout


def _lf(data: bytes) -> bytes:
    return data if b"\0" in data else data.replace(b"\r\n", b"\n")


def _published_versions(scaffold: Path, path: str) -> List[bytes]:
    """Every content the scaffold ever committed at `path`, on any ref.

    A component moved into a group keeps the versions it had before the move, so
    a copy that has not been re-vendored since still reads as behind.
    """
    if not (scaffold / ".git").exists():
        raise _Unconfirmed(f"{scaffold.name} is not a git checkout -- is it the scaffold checkout?")
    flat = _GROUP_RE.sub("/_vendored/", path)
    log = _git(scaffold, "log", "--all", "--no-renames", "--raw", "--no-abbrev", "--format=", "--",
               *sorted({path, flat}))
    blobs = {parts[3] for parts in (line.split() for line in log.decode("utf-8", "replace").splitlines())
             if len(parts) > 4 and parts[0].startswith(":") and set(parts[3]) != {"0"}}
    if not blobs:
        raise _Unconfirmed(f"{scaffold.name} has no history for {path} -- is it the scaffold checkout?")
    return _contents(scaffold, sorted(blobs))


def _contents(repo: Path, blobs: List[str]) -> List[bytes]:
    """The blobs' contents, CRLF folded, from one `cat-file` however long the file's history is."""
    out = _git(repo, "cat-file", "--batch", stdin_data="".join(f"{blob}\n" for blob in blobs).encode("ascii"))
    contents: List[bytes] = []
    at = 0
    for blob in blobs:
        end = out.find(b"\n", at)
        header = out[at:end].split() if end >= 0 else []
        if len(header) != 3:  # `<id> missing`, or cut-off output
            raise _Unconfirmed(f"{repo.name} could not read blob {blob}")
        size = int(header[2])
        contents.append(_lf(out[end + 1:end + 1 + size]))
        at = end + size + 2
    return contents


def was_published(app: bytes, versions: List[bytes], name: str) -> bool:
    """True when the app's content is some committed scaffold version.

    The icon sprite may be trimmed per app, so each of its symbols is looked up
    instead of the whole file; a symbol the scaffold never had is the app's own.
    """
    if app in versions:
        return True
    if name != "icons-sprite.html":
        return False
    mine = {m.group(1): m.group(0) for m in SPRITE_SYMBOL_RE.finditer(app.decode("utf-8", "replace"))}
    theirs: Dict[str, set] = {}
    for version in versions:
        for m in SPRITE_SYMBOL_RE.finditer(version.decode("utf-8", "replace")):
            theirs.setdefault(m.group(1), set()).add(m.group(0))
    return bool(mine) and all(body in theirs[sid] for sid, body in mine.items() if sid in theirs)


def _judge(root: Path, scaffold: Path, app_file: Path, ref: str, path: str, verdict: str) -> Dict[str, str]:
    if verdict == "UNREADABLE":
        raise _Unconfirmed(f"{path} could not be compared")
    if verdict == "MISSING":
        had = _git(root, "log", "-1", "--format=%H", "--", path).strip()
        return {"state": DELETED if had else BEHIND}
    try:
        app = _lf(app_file.read_bytes())
    except OSError as exc:
        raise _Unconfirmed(f"cannot read {path}: {exc}") from exc
    if was_published(app, _published_versions(scaffold, ref), PurePosixPath(ref).name):
        return {"state": BEHIND}
    if _git(scaffold, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise _Unconfirmed(f"{scaffold.name} is a shallow clone, so an older version of {path} cannot be ruled out")
    return {"state": EDITED, "digest": hashlib.sha256(app).hexdigest()[:16]}


def copy_state(root: Path, scaffold: Path, app_file: Path, ref: str, verdict: str) -> Dict[str, str]:
    """One differing file: `state`, its `ref` in the scaffold and its `path` in the app.

    `edited` adds `digest`, the content's sha256 prefix with CRLF folded to LF;
    `unconfirmed` adds `why`.
    """
    path = app_file.relative_to(root).as_posix()
    try:
        state = _judge(root, scaffold, app_file, ref, path, verdict)
    except _Unconfirmed as exc:
        state = {"state": UNCONFIRMED, "why": str(exc)}
    return {"ref": ref, "path": path, **state}
