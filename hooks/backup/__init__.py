"""Daily snapshot of every fleet repo's gitignored-but-precious residue.

The 2026-08-10 incident
permanently deleted life-os's gitignored personal content — `identity/`, per-skill
`context/`/`memory/`/`conversations/`, `.env` — which by design exists in exactly
one place. Recovery succeeded only by luck. Anything git *tracks* is already safe
on GitHub; anything git *ignores* lives on this machine and nowhere else. That
ignored set is what this backs up.

Not a hook — a plain scheduled program (`run-backup-daily.bat` → an app-launcher
Job → Task Scheduler). It lives in `hooks/` because that is this repo's junctioned
Python-tool tier: `projects.toml`, `_lib.NO_WINDOW`, and the Telegram transport it
needs are all already here, and the acceptance matrix's spawn-flag scanner and the
README-Layout gate already cover this directory.

Selection, in three layers
--------------------------
1. **git decides.** `git ls-files --others --ignored --exclude-standard` per repo
   is the exact ignored set. Nothing is hand-listed, so a personal file created
   tomorrow is covered without touching this file.
2. **A deny-list + per-file size cap** drops the obvious rubbish (`.venv`,
   `node_modules`, caches, `*.log`, `*.pyc`, anything over `max_file_mb`).
3. **A bulk-directory guard** drops what layers 1-2 cannot: the measurement behind
   this guard found layers 1-2 alone still select **11.8 GB across 108k files**, ~200x
   the genuinely irreplaceable set, because gitignore is also where every repo
   parks its generated output (content-management `planning/` 2.8 GB,
   voice-transcriber `archive/` 2.5 GB, app-launcher `webapp/` 2.3 GB). So any
   **top-level** directory in a repo whose surviving subtree exceeds
   `bulk_dir_mb` is excluded whole, **named with its size in the run report and
   the manifest**, and re-admitted permanently with a per-repo `backup_include`.
   Top-level only, and a single size threshold, on purpose: an operator has to be
   able to predict what this keeps without simulating an algorithm.

   A file-*count* threshold was tried alongside the size one and removed: measured
   over the real fleet, every directory it caught that size did not was ≤1.2 MB,
   and one of them was `whatsapp-radar/auth/` — 1,353 tiny files holding the
   WhatsApp session keys. "Small but numerous" is the shape of precious data here,
   not of bulk.

The guard is the one place this deviates from "no allow-list to go stale" — a
`backup_include` list is a small allow-list. It fails toward backing up *less*,
which is why every exclusion is reported rather than silent, and why a repo that
had files yesterday and has none today is a hard failure (`check_zero_file_regressions`).

Storage
-------
Dated snapshots `<dest>/<YYYY-MM-DD>/`, plus a `latest/` mirror. A file whose
content is unchanged since the previous snapshot is **hardlinked** to it rather
than copied (the `rsync --link-dest` shape), so every dated directory reads as a
complete plain-file tree in Explorer while 14 dailies cost about one copy plus
deltas. Plain files are deliberate: the restore has to need zero tooling,
because the incident restore was done by hand from plain sources.

Four legs run each night, and every one of them crosses volumes, so each drive
holds the other's crown jewels: repo residue E: -> C:; Claude Code's session
transcripts (`~/.claude/projects/`, prunable by Claude Code itself) C: -> E:;
Codex's allowlisted active/archived rollouts and safely-snapshotted thread
databases C: -> E:; and the relocated runtime-data root C: -> E:.

The third leg exists because project-scaffolding's convention moved every always-on
service's SQLite database *out* of its repo's working tree, to `C:/sqlite/<app>/`
(the SSD, so seven services fsync-ing at a poll interval stop hammering the
spinning E: drive). Selection here is git-derived, and that root is outside every
git working tree — so the relocation makes those databases invisible to layer 1
entirely: not dropped-and-reported, just absent. Two things
about this leg are deliberate and must not be "tidied":

- **No `max_file_mb` cap on session or runtime-data legs.** Those files are the
  payload; dropping the longest transcript or a growing database is data loss.
- **Databases are snapshotted, not copied.** These are live WAL-mode files under
  continuous write. Copying the `.sqlite3` alone yields a stale-to-last-checkpoint
  image at best; copying it together with `-wal`/`-shm` non-atomically can yield a
  corrupt one. `snapshot_sqlite` uses SQLite's online backup API into a temp
  staging tree, which the generic engine below then treats as ordinary files, and
  the `-wal`/`-shm` sidecars are skipped because that snapshot already contains
  their committed contents.

Honesty rules
-------------
Every run re-hashes a random sample of what it just wrote against its own
manifest; a repo that lost all its files since the last manifest fails the run;
`--check-freshness` reports `ok` / `stale` / `unknown` as three distinct states
and never folds "couldn't tell" into "fine". Failures are aggregated, not fatal
on first error — every remaining repo is still attempted — and the process exits
non-zero, which is what the app-launcher Job's `alert_on_failure` keys off.

A run interrupted mid-write (killed, machine shut down) leaves the dated
snapshot torn — half-rewritten but sitting next to a manifest that still
describes the *previous* run. `run_leg` writes `<snapshot>/.run-in-progress`
before the first file and clears it only after `manifest.json` lands, so
`freshness` can tell a torn newest snapshot apart from a genuinely fresh one
(`unknown`, never `ok`) and `_previous_snapshot` never hardlinks against one.
A stale marker is self-healing: the next run for that same
date overwrites the directory and clears it.

stdlib only. Never follows a junction or symlink (see `is_reparse_point` — on
Windows `Path.is_symlink()` returns **False** for a junction, so a symlink-based
guard walks straight into every worktree's `.venv`).

Run it as a **directory** -- `python <...>/hooks/backup_private.py` is a thin
shim that imports `main` from `.cli` and keeps that invocation unchanged; the
daily job (`hooks/run-backup-daily.bat`) and the docs need no edits.

Layout (the engine, the reporting, and the CLI are testable independently,
so each lives in its own module):

  config.py     BackupConfig / RepoOverrides, projects.toml loaders, every
                exit/freshness/name constant. The bottom of the DAG -- every
                sibling module imports from here, this one imports nothing
                from them.
  progress.py   The heartbeat every tree-sized loop beats, so no step goes
                silent long enough for the launcher to kill the job.
  tree.py       Listing-based walks and deletes of the large trees, file
                hashing.
  snapshot.py   Hardlink-vs-copy file writing, sample re-hash verification,
                zero-file-regression detection, and SQLite's online-backup
                snapshotting (a live WAL database has to be *snapshotted*,
                not byte-copied).
  select.py     The three-layer selection engine (git-ignored set, deny-list
                + size cap, bulk-directory guard) for the repos/transcripts
                legs, plus the runtime-data leg's selection (which calls into
                `snapshot.py` for the SQLite side).
  retention.py  The previous-snapshot lookup, run markers, the `latest/`
                mirror (full rebuild + incremental reconcile), explicit-
                deletion-only session archives, restore notes, and freshness.
  report.py     The per-leg human-readable report and the summary ping.
  priority.py   Windows background CPU/I-O priority for the run, so the nightly
                backup yields the data drive; never fatal, a no-op elsewhere.
  cli.py        The thin orchestrator: preflight, `run_leg`, `collect_repos`,
                exit-code aggregation, `run`, and `main`'s argument parsing.
                Everything above is wired together here; none of the actual
                selection/snapshot/retention logic lives in this file.

The names below are imported and listed in `__all__` so existing callers and
tests keep addressing this engine as `backup.<name>` / `backup_private.py`'s own
former flat namespace.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _lib as _lib  # noqa: E402  # tests read `backup._lib.NO_WINDOW`

from .cli import (  # noqa: E402
    _preflight,
    _same_volume,
    _worst,
    collect_repos,
    main,
    run,
    run_leg,
)
from .config import (  # noqa: E402
    ARCHIVE_MANIFEST_NAME,
    CLAUDE_SESSIONS_LEG,
    CODEX_SESSIONS_GROUP,
    CODEX_SESSIONS_LEG,
    DATE_FMT,
    DB_LOCK_TIMEOUT_SECONDS,
    DB_SIDECAR_MARKERS,
    DB_SUFFIXES,
    DEFAULT_DENY_DIRS,
    DEFAULT_DENY_GLOBS,
    EXIT_CRASHED,
    EXIT_NOT_CONFIGURED,
    EXIT_DEST_UNUSABLE,
    EXIT_OK,
    EXIT_REPO_FAILURE,
    EXIT_VERIFY_FAILED,
    EXIT_ZERO_FILES_REGRESSION,
    FRESHNESS_OK,
    FRESHNESS_STALE,
    FRESHNESS_UNKNOWN,
    LATEST_DIR,
    MANIFEST_NAME,
    RUN_MARKER_NAME,
    RUNTIME_DATA_GROUP,
    RUNTIME_DATA_LEG,
    SESSION_ARCHIVE_DIR,
    BackupConfig,
    LegStatus,
    RepoOverrides,
    _read_toml,
    leg_status,
    load_backup_config,
    load_keep_whole,
    load_repo_overrides,
)
from .report import _notify_summary, report  # noqa: E402
from .retention import (  # noqa: E402
    RESTORE_NOTE_NAME,
    _index_manifest,
    _previous_snapshot,
    audit_session_archive,
    clear_run_marker,
    dated_snapshots,
    freshness,
    has_run_marker,
    plan_retention,
    prune,
    read_manifest,
    read_run_marker,
    rebuild_latest,
    reconcile_latest,
    reconcile_session_archive,
    write_restore_note,
    write_run_marker,
)
from .select import (  # noqa: E402
    Selection,
    _apply_bulk_guard,
    _dedupe_by_rel,
    _denied,
    _matches_any,
    git_ignored_entries,
    is_reparse_point,
    iter_repos,
    select_codex_sessions,
    select_repo,
    select_runtime_data,
    select_transcripts,
    walk_files,
)
from .snapshot import (  # noqa: E402
    check_zero_file_regressions,
    is_sqlite_sidecar,
    runtime_data_staging,
    sha256_file,
    snapshot_sqlite,
    verify_sample,
    write_group,
)

logger = logging.getLogger("backup_private")

__all__ = [
    "BackupConfig", "RepoOverrides", "Selection", "LegStatus", "leg_status",
    "EXIT_OK", "EXIT_REPO_FAILURE", "EXIT_VERIFY_FAILED", "EXIT_DEST_UNUSABLE",
    "EXIT_ZERO_FILES_REGRESSION", "EXIT_CRASHED", "EXIT_NOT_CONFIGURED", "FRESHNESS_OK", "FRESHNESS_STALE", "FRESHNESS_UNKNOWN",
    "MANIFEST_NAME", "RUN_MARKER_NAME", "LATEST_DIR", "DATE_FMT", "RUNTIME_DATA_LEG",
    "RUNTIME_DATA_GROUP", "DB_SUFFIXES", "DB_SIDECAR_MARKERS", "DB_LOCK_TIMEOUT_SECONDS",
    "CLAUDE_SESSIONS_LEG", "CODEX_SESSIONS_LEG", "CODEX_SESSIONS_GROUP",
    "SESSION_ARCHIVE_DIR", "ARCHIVE_MANIFEST_NAME",
    "DEFAULT_DENY_DIRS", "DEFAULT_DENY_GLOBS", "RESTORE_NOTE_NAME",
    "load_backup_config", "load_keep_whole", "load_repo_overrides",
    "is_reparse_point", "sha256_file", "git_ignored_entries",
    "walk_files", "select_repo", "select_transcripts", "select_codex_sessions",
    "select_runtime_data", "iter_repos",
    "is_sqlite_sidecar", "snapshot_sqlite", "runtime_data_staging",
    "write_group", "verify_sample", "check_zero_file_regressions",
    "dated_snapshots", "read_manifest", "has_run_marker", "read_run_marker",
    "write_run_marker", "clear_run_marker", "write_restore_note", "rebuild_latest",
    "reconcile_latest", "reconcile_session_archive", "audit_session_archive",
    "plan_retention", "prune", "freshness",
    "collect_repos", "run_leg", "run", "main",
    "report", "logger",
    # Private helpers tests/unit/fleet_private_backup/test_fleet_private_backup.py reaches as `backup.<name>`.
    "_apply_bulk_guard", "_dedupe_by_rel", "_denied", "_index_manifest", "_matches_any",
    "_notify_summary", "_preflight", "_previous_snapshot", "_read_toml", "_same_volume",
    "_worst",
]
