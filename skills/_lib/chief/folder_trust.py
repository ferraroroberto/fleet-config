"""Whether a lane's agent has been trusted in a repo's folder: the read-only preflight of a Claude or Antigravity lane.

A lane spawned into a folder its agent has never trusted stops at the workspace-trust prompt, which
nothing the chief runs can see or answer, so the lane idles with no transcript. Claude Code records
the answer per folder in the `projects` mapping of its own config (`hasTrustDialogAccepted`);
Antigravity (`agy`) lists each trusted folder in the `trustedWorkspaces` array of its CLI settings.
This module reads only that one key of each file and never writes either or prints another value
from it. Codex and Grok lanes are not checked.

Three states, never folded together: `trusted`, `untrusted` and `unknown` (the file or the key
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
_AGY_TRUST_KEY = "trustedWorkspaces"

# What the owner does about an Antigravity folder the picker has not seen: the picker is the only place
# agy records the answer, and the chief never writes agy's settings.
AGY_TRY = ("TRY=open `agy` once in that folder and accept the 'trust this folder' picker, "
           "then dispatch again")


def is_claude_model(model: Optional[str]) -> bool:
    """True when a `--model` value (or none) starts a Claude lane. A Codex or Antigravity family, an alias for another
    agent and a launcher-qualified id (`codex:...`, `grok:...`) are other agents, whose trust state
    is not recorded in the Claude config."""
    if not model:
        return True
    key = model.lower()
    return (key not in CODEX_FAMILIES and key not in AGY_FAMILIES
            and key not in DISPATCH_MODEL_ALIASES and ":" not in key)


def is_agy_model(model: Optional[str]) -> bool:
    """True when a `--model` value starts an Antigravity lane: the `neon` family typed by the chief or a
    launcher-qualified `agy:` id (the saved Board default arrives in that form)."""
    key = (model or "").lower()
    return key in AGY_FAMILIES or key.startswith("agy:")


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


def agy_settings_file(environ: Optional[Dict[str, str]] = None, home: Optional[Path] = None) -> Path:
    """Antigravity's CLI settings file: under `ANTIGRAVITY_CLI_DIR` when set (the override the transcript
    backfill honours too), else `~/.gemini/antigravity-cli`."""
    env = os.environ if environ is None else environ
    base = env.get("ANTIGRAVITY_CLI_DIR")
    return (Path(base) if base else (home or Path.home()) / ".gemini" / "antigravity-cli") / "settings.json"


def _agy_key(path: str) -> str:
    # Windows paths compare case-insensitively and agy writes them with backslashes; one spelling of a folder.
    return path.replace("/", "\\").rstrip("\\").lower()


def read_agy_trust(folder: Path, settings: Path) -> Tuple[str, str]:
    """`(state, reason)` for `folder` in Antigravity's settings: trusted only when the folder itself is
    listed. A listed parent does not cover it (the live list holds folders under a listed parent), and
    `C:` and `E:` spellings of the same checkout are separate entries, so neither is matched.
    Unknown when the file or its `trustedWorkspaces` array cannot be read. `reason` is generic text,
    never a path or another setting."""
    try:
        raw = settings.read_text(encoding="utf-8")
    except OSError as exc:
        return UNKNOWN, f"agy settings unreadable ({exc.strerror or 'read error'})"
    try:
        doc: Any = json.loads(raw)
    except ValueError:
        return UNKNOWN, "agy settings malformed"
    listed = doc.get(_AGY_TRUST_KEY) if isinstance(doc, dict) else None
    if not isinstance(listed, list):
        return UNKNOWN, "agy settings have no trusted workspace list"
    want = _agy_key(str(folder))
    if any(isinstance(entry, str) and _agy_key(entry) == want for entry in listed):
        return TRUSTED, ""
    return UNTRUSTED, ""


def check(repo: str, model: Optional[str] = None) -> Tuple[str, str]:
    """`(state, reason)` for a lane of `repo` started with `model`. A Claude lane reads Claude's config and
    an Antigravity lane agy's settings; any other agent's lane is trusted here, its own trust state
    being out of scope. A repo that does not resolve to a folder is `unknown`."""
    agy = is_agy_model(model)
    if not agy and not is_claude_model(model):
        return TRUSTED, ""
    try:
        folder = rails.resolve_repo_path(repo)
    except (ValueError, OSError, RuntimeError):
        return UNKNOWN, "repo folder unresolved"
    return read_agy_trust(folder, agy_settings_file()) if agy else read_trust(folder, config_file())


def dispatch_refusal(repo: str, model: Optional[str] = None) -> Optional[str]:
    """The `REFUSED=` text for a dispatch that must not spawn, None when the folder is trusted. An
    Antigravity refusal carries a second line, `TRY=...`, naming the fix."""
    state, reason = check(repo, model)
    if state == TRUSTED:
        return None
    fix = f"\n{AGY_TRY}" if is_agy_model(model) else ""
    if state == UNTRUSTED:
        return f"folder not trusted repo={repo}{fix}"
    return f"folder trust unknown repo={repo} reason={reason}{fix}"


def drain_skip_reason(repo: str, model: Optional[str] = None) -> Optional[str]:
    """The `DRAIN_SKIPPED` reason for a row that must not dispatch, None when the folder is trusted."""
    state, _ = check(repo, model)
    return {TRUSTED: None, UNTRUSTED: "folder-not-trusted"}.get(state, "folder-trust-unknown")
