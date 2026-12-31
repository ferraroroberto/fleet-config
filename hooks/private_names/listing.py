"""Which repos are private, from a machine-local cache of `gh repo list`.

The names live only in `<hooks state>/private-repos.json`, never in the tree:
this repo is public, so a tracked list would be the leak the rule exists to
stop. A listing that cannot be established is `None` with a reason, never an
empty set.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import FrozenSet, Optional, Tuple

import _lib

CACHE_NAME = "private-repos.json"
# How long a repo made private or created since the last listing can go unseen.
# A refresh costs about a second, paid by one `gh` post an hour.
CACHE_TTL_S = 3600
# `gh` answers in about a second; past this the listing counts as unreadable.
LIST_TIMEOUT_S = 20
LIST_LIMIT = 1000
# A listing file used as it is, with no expiry and no `gh` call (the test suites).
PINNED_FILE_ENV = "FLEET_PRIVATE_REPOS_FILE"

Listing = Tuple[Optional[FrozenSet[str]], str]


def _read(path: Path, now: Optional[float]) -> Optional[FrozenSet[str]]:
    """The slugs in `path`, or None when it is absent, malformed or, given `now`, expired."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        repos = frozenset(str(slug).lower() for slug in data["repos"])
        age = 0.0 if now is None else now - float(data["fetched_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return repos if repos and 0 <= age < CACHE_TTL_S else None


def _fetch() -> Listing:
    try:
        res = _lib.run_gh(["repo", "list", "--visibility", "private", "--limit", str(LIST_LIMIT),
                           "--json", "nameWithOwner"], timeout=LIST_TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"`gh repo list` did not run ({type(exc).__name__})"
    if res.returncode != 0:
        return None, f"`gh repo list` exited {res.returncode}"
    try:
        repos = frozenset(str(row["nameWithOwner"]).lower() for row in json.loads(res.stdout))
    except (ValueError, KeyError, TypeError):
        return None, "`gh repo list` answered something other than a list of repos"
    if not repos:
        # A token without private-repo scope answers an empty list with exit 0.
        return None, "`gh repo list` found no private repo, which a token without private scope also answers"
    if len(repos) >= LIST_LIMIT:
        return None, f"`gh repo list` was cut off at {LIST_LIMIT} repos"
    return repos, ""


def private_repos() -> Listing:
    """`(lowercased owner/name slugs, "")`, or `(None, why)` when the listing is unknown."""
    pinned = os.environ.get(PINNED_FILE_ENV)
    if pinned:
        repos = _read(Path(pinned), None)
        return repos, "" if repos else "the pinned listing file is unreadable"
    path = _lib.state_dir() / CACHE_NAME
    cached = _read(path, time.time())
    if cached is not None:
        return cached, ""
    repos, why = _fetch()
    if repos is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _lib.atomic_write_text(path, json.dumps({"fetched_at": time.time(), "repos": sorted(repos)}))
        except OSError as exc:
            _lib.logger.info("ℹ️ private_names: listing not cached (%s)", exc)
    return repos, why
