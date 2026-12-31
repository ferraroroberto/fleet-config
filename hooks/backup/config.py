"""Backup engine configuration: exit/freshness/name constants, `BackupConfig`,
per-repo `RepoOverrides`, and their projects.toml loaders.

The lowest module in `hooks/backup/` -- every sibling
module imports constants and/or `BackupConfig`/`RepoOverrides` from here, and
this module imports nothing from them. Split out of the former 1768-line
`hooks/backup_private.py` alongside `select.py`, `snapshot.py`, `retention.py`,
`report.py`, and the thin `cli.py` orchestrator -- the same shape `design_lint`
was split into.
"""

from __future__ import annotations

import enum
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _lib  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src import fleet_paths, runtime_data  # noqa: E402

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - older interpreters
    import tomli as tomllib  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Exit codes. Distinct conditions get distinct codes (global CLAUDE.md: "Distinct
# error messages for distinct conditions"), and the run exits with the most
# severe one it hit rather than the first.
# ---------------------------------------------------------------------------
EXIT_OK = 0
EXIT_REPO_FAILURE = 1          # one or more repos hit IO errors; the rest still ran
EXIT_VERIFY_FAILED = 2         # the written snapshot does not match its own manifest
EXIT_DEST_UNUSABLE = 3         # destination missing, unwritable, or on the source volume
EXIT_ZERO_FILES_REGRESSION = 4 # a repo that had files last run backed up none this run
EXIT_CRASHED = 5               # an unhandled error ended the run early
EXIT_NOT_CONFIGURED = 6        # a leg has no destination (or no source root) in [backup]

#: What the run's last log line says about each code.
EXIT_REASONS = {
    EXIT_OK: "ok",
    EXIT_REPO_FAILURE: "a group had file errors",
    EXIT_VERIFY_FAILED: "a sample or session-archive check failed",
    EXIT_DEST_UNUSABLE: "a destination is unusable",
    EXIT_ZERO_FILES_REGRESSION: "a group backed up no files",
    EXIT_CRASHED: "unhandled error",
    EXIT_NOT_CONFIGURED: "a leg is not configured",
}

_SEVERITY = {
    EXIT_DEST_UNUSABLE: 40,
    EXIT_VERIFY_FAILED: 30,
    EXIT_ZERO_FILES_REGRESSION: 20,
    EXIT_NOT_CONFIGURED: 15,
    EXIT_REPO_FAILURE: 10,
    EXIT_OK: 0,
}

# `--check-freshness` never folds "could not establish" or "never set up" into ok
# (global CLAUDE.md: a check that cannot establish a fact must say so).
FRESHNESS_OK = "ok"
FRESHNESS_STALE = "stale"
FRESHNESS_UNKNOWN = "unknown"
FRESHNESS_NOT_CONFIGURED = "not-configured"
_FRESHNESS_EXIT = {FRESHNESS_OK: 0, FRESHNESS_STALE: 1, FRESHNESS_UNKNOWN: 2,
                   FRESHNESS_NOT_CONFIGURED: 3}



class LegStatus(enum.StrEnum):
    """How one leg's run (and each group inside it) ended; the manifest and the freshness check store the string."""

    UNKNOWN = "unknown"  # the run has not reached a verdict (a torn manifest stays here)
    DRY_RUN = "dry-run"  # listed, nothing written
    OK = "ok"            # written, verified, no regression, every group ok
    FAILED = "failed"    # any of the four checks above did not hold


def leg_status(verification_status: str, regressions: object, failed_groups: object,
               archive: Optional[Dict[str, Any]]) -> LegStatus:
    """The only place a finished leg's facts become a `LegStatus`: ok needs every fact to hold.

    `archive` is the session-archive reconcile result, empty or None when the leg keeps none.
    """
    if verification_status not in {"pass", "empty"} or regressions or failed_groups:
        return LegStatus.FAILED
    if archive and archive.get("status") != "pass":
        return LegStatus.FAILED
    return LegStatus.OK


MANIFEST_NAME = "manifest.json"
RUN_MARKER_NAME = ".run-in-progress"
LATEST_DIR = "latest"
DATE_FMT = "%Y-%m-%d"

# The relocated-runtime-data leg. Its name is load-bearing in
# three places — the manifest's `leg`, `policy_summary`'s cap exemption, and the
# restore note's per-leg blurb — so it is a constant, not a repeated literal.
RUNTIME_DATA_LEG = "runtime-data"
RUNTIME_DATA_GROUP = "sqlite"
CLAUDE_SESSIONS_LEG = "transcripts"
CODEX_SESSIONS_LEG = "codex-sessions"
CODEX_SESSIONS_GROUP = "codex"
SESSION_ARCHIVE_DIR = "archive"
ARCHIVE_MANIFEST_NAME = "archive-manifest.json"

#: Extensions treated as a SQLite database: snapshotted through the online
#: backup API rather than copied byte-for-byte.
DB_SUFFIXES: Tuple[str, ...] = (".sqlite3", ".sqlite", ".db")
#: A database's companion files. Excluded from selection because the online
#: backup already folds their committed contents into the snapshot — and
#: because copying them out of step with the main file is what *creates* a
#: corrupt restore.
DB_SIDECAR_MARKERS: Tuple[str, ...] = ("-wal", "-shm", "-journal")
#: How long a snapshot waits on a writer's lock before giving up and reporting
#: the database as a failure. Long enough for an ordinary transaction, short
#: enough that one wedged service cannot stall the nightly run.
DB_LOCK_TIMEOUT_SECONDS = 30.0

# Selection defaults. projects.toml overrides any of them. Destinations have none:
# where a backup goes is a fact about the machine.
DEFAULT_DENY_DIRS: Tuple[str, ...] = (
    ".venv", "venv", "env", "node_modules", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".launcher-tmp", "site-packages", ".tox",
    "dist", "build", ".next", ".turbo", ".cache", ".parcel-cache", ".gradle",
    "target", "htmlcov", ".coverage", "playwright-report", "test-results",
    ".playwright", ".idea", ".vs", "logs", ".git", ".proof",
)
DEFAULT_DENY_GLOBS: Tuple[str, ...] = (
    "*.log", "*.pyc", "*.pyo", "*.pyd", "*.dll", "*.exe", "*.so", "*.dylib",
    "*.zip", "*.7z", "*.rar", "*.tar", "*.gz", "*.iso", "*.vhdx", "*.avhdx",
    "*.vmcx", "*.vmrs", "*.gguf", "*.bin", "*.safetensors", "*.pt", "*.onnx",
    "*.mp4", "*.mov", "*.avi", "*.mkv", "*.wav", "*.mp3", "*.m4a",
    "*.sqlite-wal", "*.sqlite-shm", "*.lock", "*.pid",
)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BackupConfig:
    """The `[backup]` table of projects.toml, with defaults filled in.

    `None` means not configured: an unset destination, or a source root the
    machine cannot resolve.

    A dedicated table rather than `[global]` keys: `_lib.load_registry` and
    `skills/_lib/fleet_core/fleet_repo_scan.fleet_repos` both enumerate projects.toml by
    "table carrying a `cwd_prefix`", so a `[backup]` table is invisible to them
    and adding one cannot perturb the fleet-membership list.
    """

    source_root: Optional[Path]
    dest: Optional[Path]
    transcripts_src: Path
    transcripts_dest: Optional[Path]
    codex_sessions_src: Path
    codex_sessions_dest: Optional[Path]
    # The runtime-data root and its destination, which has to be another volume:
    # `_preflight` refuses a same-volume snapshot.
    runtime_data_src: Path
    runtime_data_dest: Optional[Path]
    keep_daily: int = 14
    keep_weekly: int = 8
    max_file_bytes: int = 10 * 1024 * 1024
    bulk_dir_bytes: int = 25 * 1024 * 1024
    freshness_max_hours: int = 48
    deny_dirs: Tuple[str, ...] = DEFAULT_DENY_DIRS
    deny_globs: Tuple[str, ...] = DEFAULT_DENY_GLOBS

    @property
    def _deny_dirs_lower(self) -> frozenset:
        return frozenset(name.lower() for name in self.deny_dirs)

    def policy_summary(self, leg: str = "repos") -> Dict[str, Any]:
        """The selection policy, recorded in every manifest.

        A snapshot that is smaller than yesterday's should be explainable by
        looking at the two manifests, without a git archaeology session over
        this file. Which is why the runtime-data leg reports its size cap as
        `null` plus a reason rather than echoing a number it does not apply:
        a manifest that claims a 10 MB cap over an 18 MB database it did in
        fact keep is a manifest nobody can reason from.
        """
        summary: Dict[str, Any] = {
            "max_file_mb": round(self.max_file_bytes / 1024 / 1024, 3),
            "bulk_dir_mb": round(self.bulk_dir_bytes / 1024 / 1024, 3),
            "keep_daily": self.keep_daily,
            "keep_weekly": self.keep_weekly,
            "deny_dirs": list(self.deny_dirs),
            "deny_globs": list(self.deny_globs),
        }
        if leg in {CLAUDE_SESSIONS_LEG, CODEX_SESSIONS_LEG, RUNTIME_DATA_LEG}:
            summary["max_file_mb"] = None
            summary["size_cap_exempt"] = (
                f"{leg}: the session/database files ARE the payload, so the global "
                "max_file_mb cap is deliberately not applied"
            )
        if leg in {CLAUDE_SESSIONS_LEG, CODEX_SESSIONS_LEG}:
            summary["archive"] = "explicit-deletion-only"
        return summary


@dataclass(frozen=True)
class RepoOverrides:
    """Per-repo `backup*` keys, read from that repo's own projects.toml table."""

    enabled: bool = True
    exclude: Tuple[str, ...] = ()
    include: Tuple[str, ...] = ()
    # Basename globs exempted from the global deny_dirs/deny_globs check, for
    # this repo only — e.g. a *.log file that is actually
    # security-relevant automation state, not routine debug noise.
    include_globs: Tuple[str, ...] = ()
    # Relative paths (matched like `include`/`exclude`) exempted from the
    # global max_file_mb cap, for this repo only.
    always_include: Tuple[str, ...] = ()


def _projects_toml_path(explicit: Optional[Path] = None) -> Path:
    """Resolve projects.toml the same way the hooks do (env override, example fallback)."""
    if explicit is not None:
        return explicit
    return _lib.projects_toml_path()


def _read_toml(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("rb") as fh:
        return tomllib.load(fh)


def load_backup_config(path: Optional[Path] = None) -> BackupConfig:
    """Build a :class:`BackupConfig` from projects.toml's `[backup]` table."""
    table = _read_toml(_projects_toml_path(path)).get("backup", {})
    if not isinstance(table, dict):
        table = {}

    def _mb(key: str, default_bytes: int) -> int:
        raw = table.get(key)
        return int(float(raw) * 1024 * 1024) if raw is not None else default_bytes

    def _set(key: str) -> Optional[Path]:
        raw = str(table.get(key) or "")
        # A `<placeholder>` copied from the example is not a configured folder.
        if not raw or "<" in raw:
            return None
        return Path(os.path.expanduser(raw))

    return BackupConfig(
        source_root=_set("source_root") or fleet_paths.fleet_root().path,
        dest=_set("dest"),
        transcripts_src=_set("transcripts_src") or Path.home() / ".claude" / "projects",
        transcripts_dest=_set("transcripts_dest"),
        codex_sessions_src=_set("codex_sessions_src") or Path.home() / ".codex",
        codex_sessions_dest=_set("codex_sessions_dest"),
        runtime_data_src=_set("runtime_data_src") or runtime_data.fleet_data_root(),
        runtime_data_dest=_set("runtime_data_dest"),
        keep_daily=int(table.get("keep_daily", 14)),
        keep_weekly=int(table.get("keep_weekly", 8)),
        max_file_bytes=_mb("max_file_mb", 10 * 1024 * 1024),
        bulk_dir_bytes=_mb("bulk_dir_mb", 25 * 1024 * 1024),
        freshness_max_hours=int(table.get("freshness_max_hours", 48)),
        deny_dirs=tuple(table.get("deny_dirs", DEFAULT_DENY_DIRS)),
        deny_globs=tuple(table.get("deny_globs", DEFAULT_DENY_GLOBS)),
    )


def load_keep_whole(app_dir: Path) -> Tuple[str, ...]:
    """The folders of its runtime data an app wants copied whole, as paths inside that data.

    Read from `[backup] keep_whole` in the app's own `.fleet.toml`: the app knows
    which of its folders hold files that exist nowhere else, and the deny list
    would take a video in one for rubbish. Raises `ValueError` on a file that
    cannot be read as one, so the caller can report it; "nothing declared" and
    "could not tell" are different answers.
    """
    path = app_dir / ".fleet.toml"
    try:
        table = _read_toml(path).get("backup", {})
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    folders = table.get("keep_whole", []) if isinstance(table, dict) else None
    if not isinstance(folders, list) or not all(
            isinstance(item, str) and item.strip("/") and ".." not in item.split("/") for item in folders):
        raise ValueError(f"{path}: [backup] keep_whole must be a list of folders")
    return tuple(item.strip("/") for item in folders)


def _real_key(path: Path) -> str:
    """Comparison key for a repo path: resolved on both sides, so a fleet root behind
    a junction still matches a `cwd_prefix` written against the junction's path."""
    return str(path.resolve()).replace("\\", "/").rstrip("/").lower()


def load_repo_overrides(repo_dir: Path, path: Optional[Path] = None) -> RepoOverrides:
    """Read `backup` / `backup_exclude` / `backup_include` / `backup_include_globs` /
    `backup_always_include` for one repo.

    Follows the `capture = true` precedent: per-project nuance lives in that
    project's own projects.toml table, never in this module. Matching is by
    `cwd_prefix`, so a repo with no table simply takes the defaults (backed up,
    no overrides) — a new fleet repo is covered the day it is cloned.
    """
    data = _read_toml(_projects_toml_path(path))
    target = _real_key(repo_dir)
    for name, table in data.items():
        if name == "backup" or not isinstance(table, dict):
            continue
        prefix = table.get("cwd_prefix")
        if not isinstance(prefix, str):
            continue
        if _real_key(Path(prefix)) != target:
            continue
        return RepoOverrides(
            enabled=bool(table.get("backup", True)),
            exclude=tuple(table.get("backup_exclude", []) or []),
            include=tuple(table.get("backup_include", []) or []),
            include_globs=tuple(table.get("backup_include_globs", []) or []),
            always_include=tuple(table.get("backup_always_include", []) or []),
        )
    return RepoOverrides()

