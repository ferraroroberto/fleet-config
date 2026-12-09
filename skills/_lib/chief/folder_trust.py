"""Whether Claude Code has been trusted in a repo's folder: the read-only preflight of a Claude lane.

A lane spawned into a folder Claude Code has never trusted stops at the workspace-trust prompt, which
nothing the chief runs can see or answer, so the lane idles with no transcript. Claude Code records
the answer per folder in the `projects` mapping of its own config (`hasTrustDialogAccepted`). This
module reads only that one key and never writes the file or prints another value from it.

Three states, never folded together: `trusted`, `untrusted` and `unknown` (the config or the key
cannot be read). Only `trusted` lets a dispatch proceed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from . import rails
from .models import AGY_FAMILIES, CODEX_FAMILIES, DISPATCH_MODEL_ALIASES

TRUSTED = "trusted"
UNTRUSTED = "untrusted"
UNKNOWN = "unknown"

_TRUST_KEY = "hasTrustDialogAccepted"


def is_claude_model(model: Optional[str]) -> bool:
    """True when a `--model` value (or none) starts a Claude lane. A Codex or Antigravity family, an alias for another
    agent and a launcher-qualified id (`codex:...`, `grok:...`) are other agents, whose trust state
    is not recorded in the Claude config."""
    if not model:
        return True
    key = model.lower()
    return (key not in CODEX_FAMILIES and key not in AGY_FAMILIES
            and key not in DISPATCH_MODEL_ALIASES and ":" not in key)


def config_file(environ: Optional[Dict[str, str]] = None, home: Optional[Path] = None) -> Path:
    """Claude Code's global config file: under `CLAUDE_CONFIG_DIR` when set, else the home folder."""
    env = os.environ if environ is None else environ
    base = env.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else (home or Path.home())) / ".claude.json"


def _project_key(folder: Path) -> str:
    # Claude Code keys the mapping by the folder path with forward slashes on every platform.
    return str(folder).replace("\\", "/")


def read_trust(folder: Path, config: Path) -> Tuple[str, str]:
    """`(state, reason)` for `folder`: trusted when it or an ancestor is marked trusted (Claude Code
    inherits trust down the tree, so an owner-trusted parent never prompts), untrusted when no such
    mark exists, unknown when the config or the folder's own trust key cannot be read. `reason` is
    generic text, never a path or a config value."""
    try:
        raw = config.read_text(encoding="utf-8")
    except OSError as exc:
        return UNKNOWN, f"config unreadable ({exc.strerror or 'read error'})"
    try:
        doc: Any = json.loads(raw)
    except ValueError:
        return UNKNOWN, "config malformed"
    projects = doc.get("projects") if isinstance(doc, dict) else None
    if not isinstance(projects, dict):
        return UNKNOWN, "config has no project table"
    own = projects.get(_project_key(folder))
    for candidate in (folder, *folder.parents):
        entry = projects.get(_project_key(candidate))
        if isinstance(entry, dict) and entry.get(_TRUST_KEY) is True:
            return TRUSTED, ""
    if isinstance(own, dict) and not isinstance(own.get(_TRUST_KEY), bool):
        return UNKNOWN, "trust key missing"
    return UNTRUSTED, ""


def check(repo: str, model: Optional[str] = None) -> Tuple[str, str]:
    """`(state, reason)` for a lane of `repo` started with `model`. A non-Claude lane is trusted here:
    its own trust state is out of scope. A repo that does not resolve to a folder is `unknown`."""
    if not is_claude_model(model):
        return TRUSTED, ""
    try:
        folder = rails.resolve_repo_path(repo)
    except (ValueError, OSError, RuntimeError):
        return UNKNOWN, "repo folder unresolved"
    return read_trust(folder, config_file())


def dispatch_refusal(repo: str, model: Optional[str] = None) -> Optional[str]:
    """The `REFUSED=` text for a dispatch that must not spawn, None when the folder is trusted."""
    state, reason = check(repo, model)
    if state == TRUSTED:
        return None
    if state == UNTRUSTED:
        return f"folder not trusted repo={repo}"
    return f"folder trust unknown repo={repo} reason={reason}"


def drain_skip_reason(repo: str, model: Optional[str] = None) -> Optional[str]:
    """The `DRAIN_SKIPPED` reason for a row that must not dispatch, None when the folder is trusted."""
    state, _ = check(repo, model)
    return {TRUSTED: None, UNTRUSTED: "folder-not-trusted"}.get(state, "folder-trust-unknown")
