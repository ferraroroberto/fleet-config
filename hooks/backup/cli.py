"""Daily snapshot of every fleet repo's gitignored-but-precious residue.

The thin CLI entry point: preflight, per-leg orchestration, exit-code
aggregation, and argument parsing. `main`'s `--help` description is this
docstring's first line, same contract as before the split.

Split out of `hooks/backup_private.py` -- everything below
is orchestration wiring `config.py`, `select.py`, `snapshot.py`,
`retention.py`, and `report.py` together; none of the actual selection,
snapshotting, or retention logic lives here. `hooks/backup_private.py` is now
a several-line shim that imports `main` from here, so the daily job's
invocation (`python hooks/backup_private.py [--dry-run|...]`) is unchanged.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import runtime_files

from .config import (
    _FRESHNESS_EXIT,
    _SEVERITY,
    CLAUDE_SESSIONS_LEG,
    CODEX_SESSIONS_GROUP,
    CODEX_SESSIONS_LEG,
    DATE_FMT,
    EXIT_CRASHED,
    EXIT_DEST_UNUSABLE,
    EXIT_NOT_CONFIGURED,
    EXIT_OK,
    EXIT_REASONS,
    EXIT_REPO_FAILURE,
    EXIT_VERIFY_FAILED,
    EXIT_ZERO_FILES_REGRESSION,
    FRESHNESS_NOT_CONFIGURED,
    FRESHNESS_OK,
    LATEST_DIR,
    MANIFEST_NAME,
    RUNTIME_DATA_GROUP,
    RUNTIME_DATA_LEG,
    BackupConfig,
    LegStatus,
    leg_status,
    load_backup_config,
    load_repo_overrides,
)
from .priority import background_priority
from .report import _notify, report
from .retention import (
    _index_manifest,
    _previous_snapshot,
    audit_session_archive,
    clear_run_marker,
    freshness,
    prune,
    read_run_marker,
    rebuild_latest,
    reconcile_latest,
    reconcile_session_archive,
    write_restore_note,
    write_run_marker,
)
from .select import (
    Selection,
    iter_repos,
    select_codex_sessions,
    select_repo,
    select_runtime_data,
    select_transcripts,
)
from .snapshot import (
    check_zero_file_regressions,
    runtime_data_staging,
    verify_sample,
    write_group,
)

logger = logging.getLogger("backup_private")


def _same_volume(a: Path, b: Path) -> bool:
    """True when two paths sit on the same volume.

    Drive-letter comparison on Windows, device id elsewhere. Used to enforce
    The hard constraint: a snapshot on the source volume dies with it.
    """
    if sys.platform == "win32":
        return os.path.splitdrive(str(a.resolve()))[0].lower() == \
            os.path.splitdrive(str(b.resolve()))[0].lower()
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def _volume_problem(source: Path, dest: Path) -> Optional[str]:
    """The same-volume refusal alone, writing nothing, so a dry-run reports it too."""
    if _same_volume(source, dest):
        return (f"destination {dest} is on the same volume as {source} — "
                "a same-volume snapshot dies with the volume")
    return None


def _preflight(source: Path, dest: Path) -> Optional[str]:
    """Refuse to write a snapshot that shares a volume with its source."""
    try:
        runtime_files.make_dirs(dest, parents=True, exist_ok=True)
    except OSError as exc:
        return f"destination {dest} is not writable: {exc}"
    return _volume_problem(source, dest)


def run_leg(leg: str, groups: Dict[str, Selection], source: Path, dest_root: Path,
            cfg: BackupConfig, today: str, dry_run: bool,
            force_rebuild_latest: bool = False) -> Dict[str, Any]:
    """Snapshot one leg's already-selected groups and return its manifest."""
    started = datetime.now(timezone.utc)
    manifest: Dict[str, Any] = {
        "leg": leg,
        "date": today,
        "started_at": started.isoformat(),
        "finished_at": None,
        "source": str(source),
        "dest": str(dest_root),
        "policy": cfg.policy_summary(leg),
        "groups": {},
        "totals": {},
        "verification": {},
        "status": LegStatus.UNKNOWN,
        "recovered_marker": None,
        "skipped_interrupted": [],
    }

    snapshot_dir = dest_root / today
    if dry_run:
        prev_dir, prev_manifest, skipped_interrupted = None, {}, []
    else:
        # The marker goes down before the first file write, so a death anywhere
        # between here and the manifest write below leaves `.run-in-progress`
        # behind as unambiguous proof the tree is torn. A
        # marker already sitting here belongs to an earlier run for this same
        # date that never finished — self-healing: this run overwrites the
        # directory and clears it on success, but the report names it first.
        runtime_files.make_dirs(snapshot_dir, parents=True, exist_ok=True)
        manifest["recovered_marker"] = read_run_marker(snapshot_dir) or None
        write_run_marker(snapshot_dir, leg)
        prev_dir, prev_manifest, skipped_interrupted = _previous_snapshot(dest_root, today)
    prev_index = _index_manifest(prev_manifest)
    manifest["skipped_interrupted"] = skipped_interrupted

    logger.info("▶️ %s: snapshotting %d files across %d groups", leg,
                sum(len(selection.files) for selection in groups.values()), len(groups))
    linked, copied = _snapshot_groups(groups, manifest, snapshot_dir, prev_dir, prev_index,
                                      dry_run)

    total_files = sum(len(payload["files"]) for payload in manifest["groups"].values())
    manifest["totals"] = _leg_totals(manifest, total_files, linked, copied)

    if dry_run:
        manifest["status"] = LegStatus.DRY_RUN
        manifest["finished_at"] = datetime.now(timezone.utc).isoformat()
        return manifest

    logger.info("⏳ %s: verifying the sample", leg)
    manifest["verification"] = verify_sample(snapshot_dir, manifest)
    manifest["regressions"], manifest["regression_warnings"] = check_zero_file_regressions(
        manifest, prev_manifest, cfg.deny_dirs)
    failed_groups = [
        name for name, payload in manifest["groups"].items() if payload["status"] == LegStatus.FAILED
    ]
    logger.info("⏳ %s: reconciling the archive", leg)
    manifest["archive"] = reconcile_session_archive(dest_root, snapshot_dir, manifest)
    manifest["status"] = leg_status(manifest["verification"]["status"], manifest["regressions"],
                                    failed_groups, manifest["archive"])
    manifest["finished_at"] = datetime.now(timezone.utc).isoformat()

    runtime_files.save_text(snapshot_dir / MANIFEST_NAME,
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    # The manifest now describes this directory (even a "failed" one) — the
    # marker's job, proving the tree is torn, is done.
    clear_run_marker(snapshot_dir)
    logger.info("⏳ %s: updating latest/", leg)
    # A full rebuild is the only correct move with nothing to diff against — no
    # `latest/` yet, or no readable previous manifest — and is always available
    # as an explicit repair path via `force_rebuild_latest`.
    if force_rebuild_latest or not (dest_root / LATEST_DIR).is_dir() or not prev_manifest.get("groups"):
        manifest["latest_files"] = rebuild_latest(dest_root, snapshot_dir)
        manifest["latest_mode"] = "full"
    else:
        added, updated, removed = reconcile_latest(dest_root, snapshot_dir, manifest, prev_manifest)
        manifest["latest_files"] = total_files
        manifest["latest_mode"] = "incremental"
        manifest["latest_delta"] = {"added": added, "updated": updated, "removed": removed}
    logger.info("⏳ %s: pruning old snapshots", leg)
    manifest["pruned"] = prune(dest_root, cfg)
    write_restore_note(dest_root, leg, source)
    return manifest


def _snapshot_groups(groups: Dict[str, Selection], manifest: Dict[str, Any], snapshot_dir: Path,
                     prev_dir: Optional[Path], prev_index: Dict[str, Any],
                     dry_run: bool) -> Tuple[int, int]:
    """Write (or, dry, list) every group into the snapshot; returns files hard-linked and copied."""
    linked = copied = 0
    for name, selection in sorted(groups.items()):
        errors = list(selection.errors)
        vanished = list(selection.vanished)
        if dry_run:
            entries = [
                {"path": rel, "sha256": None, "size": size, "mtime": None}
                for _, rel, size in selection.files
            ]
        else:
            entries, group_linked, group_copied = write_group(
                selection.files, name, snapshot_dir, prev_dir, prev_index, errors, vanished,
            )
            linked += group_linked
            copied += group_copied
        manifest["groups"][name] = {
            "status": LegStatus.FAILED if errors else LegStatus.OK,
            "files": entries,
            "bytes": sum(entry["size"] for entry in entries),
            "bulk_excluded": selection.bulk_excluded,
            "oversize": selection.oversize,
            "errors": errors,
            "vanished": vanished,
            "sessions": selection.sessions,
            "listed": _listed(selection.listed, entries),
        }
    return linked, copied


def _listed(folders: Sequence[str], entries: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The files and bytes that landed under each folder the selection asked to have named."""
    listed = []
    for folder in folders:
        sizes = [entry["size"] for entry in entries if entry["path"].startswith(folder + "/")]
        listed.append({"path": folder, "files": len(sizes), "bytes": sum(sizes)})
    return listed


def _leg_totals(manifest: Dict[str, Any], total_files: int, linked: int,
                copied: int) -> Dict[str, Any]:
    """The leg's roll-up across its groups."""
    return {
        "files": total_files,
        "sessions": sum(
            len(payload["sessions"]) for payload in manifest["groups"].values()
        ),
        "bytes": sum(payload["bytes"] for payload in manifest["groups"].values()),
        "linked": linked,
        "copied": copied,
        "groups": len(manifest["groups"]),
        "bulk_excluded_dirs": sum(
            len(payload["bulk_excluded"]) for payload in manifest["groups"].values()
        ),
        "vanished": sum(len(payload["vanished"]) for payload in manifest["groups"].values()),
    }


def collect_repos(cfg: BackupConfig, only: Optional[str],
                  toml_path: Optional[Path]) -> Tuple[Dict[str, Selection], List[str]]:
    groups: Dict[str, Selection] = {}
    skipped: List[str] = []
    for repo_dir in iter_repos(cfg.source_root):
        if only and repo_dir.name != only:
            continue
        overrides = load_repo_overrides(repo_dir, toml_path)
        if not overrides.enabled:
            skipped.append(repo_dir.name)
            continue
        logger.info("   ⏳ selecting %s", repo_dir.name)
        # An enabled repo stays in `groups` even when it selected nothing: only
        # a present-and-empty group lets `check_zero_file_regressions` see a repo
        # that silently lost every backed-up file.
        groups[repo_dir.name] = select_repo(repo_dir, cfg, overrides)
    return groups, skipped


def _selecting(leg: str) -> float:
    """Log that `leg`'s selection is starting; return its start time."""
    logger.info("⏳ %s: selecting files", leg)
    return time.monotonic()


def _selected(leg: str, groups: Dict[str, Selection], started: float) -> None:
    """Log that `leg`'s selection finished, with what it found."""
    logger.info("   %s: selected %d files across %d groups in %.1fs", leg,
                sum(len(selection.files) for selection in groups.values()),
                len(groups), time.monotonic() - started)


def _unset_keys(cfg: BackupConfig) -> Dict[str, str]:
    """Each leg that cannot run for want of a folder, mapped to the `[backup]` key to set."""
    needed = {
        "repos": (("source_root", cfg.source_root), ("dest", cfg.dest)),
        CLAUDE_SESSIONS_LEG: (("transcripts_dest", cfg.transcripts_dest),),
        CODEX_SESSIONS_LEG: (("codex_sessions_dest", cfg.codex_sessions_dest),),
        # The source root too: each app declares its kept folders under it.
        RUNTIME_DATA_LEG: (("source_root", cfg.source_root),
                           ("runtime_data_dest", cfg.runtime_data_dest)),
    }
    return {leg: next(key for key, path in pairs if path is None)
            for leg, pairs in needed.items() if any(path is None for _, path in pairs)}


def _not_configured(key: str) -> str:
    return f"not configured: set {key} in the [backup] table of projects.toml"


def _worst(codes: Sequence[int]) -> int:
    return max(codes, key=lambda code: _SEVERITY.get(code, 0), default=EXIT_OK)


def _select_legs(cfg: BackupConfig, only: Optional[str], toml_path: Optional[Path],
                 stack: contextlib.ExitStack) -> Tuple[
                     List[Tuple[str, Dict[str, Selection], Path, Path]], List[str]]:
    """Select every leg that can run; returns `(legs, names of the legs not configured)`.

    Staging trees are entered on `stack`, which must outlive the writing of the legs.
    """
    unset = _unset_keys(cfg)
    not_configured: List[str] = []
    legs: List[Tuple[str, Dict[str, Selection], Path, Path]] = []

    def _configured(leg: str) -> bool:
        if leg not in unset:
            return True
        logger.error("❌ %s leg: %s", leg, _not_configured(unset[leg]))
        not_configured.append(leg)
        return False

    if _configured("repos"):
        leg_started = _selecting("repos")
        repo_groups, skipped = collect_repos(cfg, only, toml_path)
        _selected("repos", repo_groups, leg_started)
        if skipped:
            logger.info("ℹ️ opted out via projects.toml: %s", ", ".join(skipped))
        legs.append(("repos", repo_groups, cfg.source_root, cfg.dest))

    if not only:
        if _configured(CLAUDE_SESSIONS_LEG):
            leg_started = _selecting(CLAUDE_SESSIONS_LEG)
            transcript_groups = {"projects": select_transcripts(cfg)}
            _selected(CLAUDE_SESSIONS_LEG, transcript_groups, leg_started)
            legs.append((CLAUDE_SESSIONS_LEG, transcript_groups,
                         cfg.transcripts_src, cfg.transcripts_dest))
        if not cfg.codex_sessions_src.is_dir():
            logger.info("ℹ️ %s leg skipped: %s does not exist", CODEX_SESSIONS_LEG,
                        cfg.codex_sessions_src)
        elif _configured(CODEX_SESSIONS_LEG):
            codex_staging = stack.enter_context(runtime_data_staging())
            leg_started = _selecting(CODEX_SESSIONS_LEG)
            codex_groups = {CODEX_SESSIONS_GROUP: select_codex_sessions(cfg, codex_staging)}
            _selected(CODEX_SESSIONS_LEG, codex_groups, leg_started)
            legs.append((CODEX_SESSIONS_LEG, codex_groups,
                         cfg.codex_sessions_src, cfg.codex_sessions_dest))
        if not cfg.runtime_data_src.is_dir():
            # A skip, not a failure: the fleet's move to this root
            # is still in flight, so an absent
            # directory means "nothing has migrated yet", not "the backup
            # broke". Said out loud, because a leg that quietly does nothing
            # is indistinguishable from one that quietly stopped working.
            logger.info(
                "ℹ️ %s leg skipped: %s does not exist yet — no runtime data "
                "has been relocated here (project-scaffolding#243)",
                RUNTIME_DATA_LEG, cfg.runtime_data_src,
            )
        elif _configured(RUNTIME_DATA_LEG):
            # `--dry-run` still takes the snapshots (into the temp staging
            # tree it then throws away): "which databases can actually be
            # snapshotted right now" is the one question a dry run of this
            # leg exists to answer, and a report that assumed the answer
            # would be worth nothing.
            staging = stack.enter_context(runtime_data_staging())
            leg_started = _selecting(RUNTIME_DATA_LEG)
            runtime_groups = {RUNTIME_DATA_GROUP: select_runtime_data(cfg, staging)}
            _selected(RUNTIME_DATA_LEG, runtime_groups, leg_started)
            legs.append((RUNTIME_DATA_LEG, runtime_groups,
                         cfg.runtime_data_src, cfg.runtime_data_dest))
    return legs, not_configured


def run(cfg: BackupConfig, *, dry_run: bool = False, only: Optional[str] = None,
        toml_path: Optional[Path] = None, notify: bool = True,
        today: Optional[str] = None,
        rebuild_latest_full: bool = False) -> Tuple[int, List[Dict[str, Any]]]:
    """Run both legs. Returns `(exit_code, manifests)`."""
    today = today or datetime.now().strftime(DATE_FMT)
    codes: List[int] = []
    manifests: List[Dict[str, Any]] = []

    # Breadcrumbs from the first second: every leg is
    # selected before the first one is written, so without these a healthy run
    # printed nothing for ~5 minutes and a wedged one nothing at all until the
    # launcher's no-output watchdog killed it. Each long wait names itself
    # first, so a kill always leaves the step it reached in the log.
    logger.info("▶️ backup started for %s%s", today, " (dry run)" if dry_run else "")
    # The runtime-data leg's database snapshots live in a temp tree that has to
    # outlive selection and survive until `run_leg` has copied out of it — hence
    # an ExitStack around the whole loop rather than a `with` per leg. It is
    # removed on every path out of here, including an exception.
    with contextlib.ExitStack() as stack:
        legs, not_configured = _select_legs(cfg, only, toml_path, stack)
        if not_configured:
            codes.append(EXIT_NOT_CONFIGURED)

        for leg, groups, source, dest_root in legs:
            problem = _volume_problem(source, dest_root) if dry_run else _preflight(source, dest_root)
            if problem:
                logger.error("❌ %s leg: %s", leg, problem)
                codes.append(EXIT_DEST_UNUSABLE)
                # A dry-run writes nothing either way, so it still lists the leg.
                if not dry_run:
                    continue
            manifest = run_leg(leg, groups, source, dest_root, cfg, today, dry_run,
                               force_rebuild_latest=rebuild_latest_full)
            manifests.append(manifest)
            report(manifest)
            if dry_run:
                # A dry run takes the real SQLite snapshots (see above), so a
                # database it could not snapshot must not exit green.
                if any(payload["status"] == LegStatus.FAILED for payload in manifest["groups"].values()):
                    codes.append(EXIT_REPO_FAILURE)
                continue
            if manifest["verification"]["status"] == "fail":
                codes.append(EXIT_VERIFY_FAILED)
            if manifest.get("archive") and manifest["archive"].get("status") != "pass":
                codes.append(EXIT_VERIFY_FAILED)
            if manifest.get("regressions"):
                codes.append(EXIT_ZERO_FILES_REGRESSION)
            if any(payload["status"] == LegStatus.FAILED for payload in manifest["groups"].values()):
                codes.append(EXIT_REPO_FAILURE)

    exit_code = _worst(codes)
    if notify and not dry_run:
        _notify(manifests, exit_code, not_configured)
    return exit_code, manifests


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="Report what would be snapshotted; write nothing.")
    parser.add_argument("--check-freshness", action="store_true",
                        help="Report BACKUP_FRESHNESS=ok|stale|unknown and exit.")
    parser.add_argument("--audit-sessions", action="store_true",
                        help="Read-only audit that every current native Claude/Codex "
                             "session is present in its durable archive.")
    parser.add_argument("--only", help="Limit the repo leg to one repo (debugging).")
    parser.add_argument("--config", type=Path, help="Path to projects.toml.")
    parser.add_argument("--no-notify", action="store_true", help="Suppress the Telegram ping.")
    parser.add_argument("--json", action="store_true", help="Print the run summary as JSON.")
    parser.add_argument("--rebuild-latest-full", action="store_true",
                        help="Force a full rebuild of latest/ instead of the incremental "
                             "reconcile — the repair path if latest/ is ever suspect.")
    args = parser.parse_args(argv)

    # stdout, line-buffered, for the app-launcher Jobs pane.
    # Two separate defects, both invisible until a run went through the real
    # scheduler path: `logging.basicConfig` defaults to **stderr**, and the Jobs
    # pane captured 0 bytes for a 35-minute run (stdout 0 / stderr 1615, measured);
    # and stdout is block-buffered when it is a pipe rather than a console, so
    # even on the right stream the whole log would only surface at exit. An
    # unattended job whose failure leaves no reason behind cannot be diagnosed.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
        sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)

    started = time.monotonic()
    try:
        with background_priority():
            return _dispatch(args, started)
    except BaseException as exc:  # every exit path ends on a line naming its reason
        logger.error("❌ unhandled error", exc_info=True)
        return _final_line(EXIT_CRASHED, started, f": {type(exc).__name__}")


def _final_line(exit_code: int, started: float, detail: str = "") -> int:
    """Log the run's last line, naming why it ended; returns `exit_code`."""
    logger.info("%s in %.1fs (exit %d: %s%s)",
                "✅ backup complete" if exit_code == EXIT_OK else "❌ backup FAILED",
                time.monotonic() - started, exit_code, EXIT_REASONS[exit_code], detail)
    return exit_code


def _dispatch(args: argparse.Namespace, started: float) -> int:
    """Load the config and run whichever mode `args` asks for."""
    cfg = load_backup_config(args.config)

    if args.audit_sessions:
        return _audit_sessions(cfg)

    if args.check_freshness:
        return _check_freshness(cfg)

    exit_code, manifests = run(
        cfg, dry_run=args.dry_run, only=args.only, toml_path=args.config,
        notify=not args.no_notify, rebuild_latest_full=args.rebuild_latest_full,
    )
    if args.json:
        print(json.dumps(
            [{k: v for k, v in m.items() if k != "groups"} for m in manifests],
            indent=2, ensure_ascii=False,
        ))
    return _final_line(exit_code, started)


def _audit_sessions(cfg: BackupConfig) -> int:
    """Read-only: is every current native Claude/Codex session in its durable archive?"""
    audits: Dict[str, Dict[str, Any]] = {}
    with contextlib.ExitStack() as stack:
        unset = _unset_keys(cfg)
        if CLAUDE_SESSIONS_LEG in unset:
            audits[CLAUDE_SESSIONS_LEG] = {
                "status": "unknown", "reason": _not_configured(unset[CLAUDE_SESSIONS_LEG]),
            }
        elif cfg.transcripts_src.is_dir():
            audits[CLAUDE_SESSIONS_LEG] = audit_session_archive(
                cfg.transcripts_dest, {"projects": select_transcripts(cfg)},
            )
        else:
            audits[CLAUDE_SESSIONS_LEG] = {
                "status": "unknown", "reason": f"{cfg.transcripts_src} does not exist",
            }
        if cfg.codex_sessions_src.is_dir() and CODEX_SESSIONS_LEG in unset:
            audits[CODEX_SESSIONS_LEG] = {
                "status": "unknown", "reason": _not_configured(unset[CODEX_SESSIONS_LEG]),
            }
        elif cfg.codex_sessions_src.is_dir():
            staging = stack.enter_context(runtime_data_staging())
            audits[CODEX_SESSIONS_LEG] = audit_session_archive(
                cfg.codex_sessions_dest,
                {CODEX_SESSIONS_GROUP: select_codex_sessions(cfg, staging)},
            )
        else:
            audits[CODEX_SESSIONS_LEG] = {
                "status": "unknown", "reason": f"{cfg.codex_sessions_src} does not exist",
            }
    statuses = {detail["status"] for detail in audits.values()}
    overall = "unknown" if "unknown" in statuses else (
        "incomplete" if "incomplete" in statuses else "ok"
    )
    print(f"SESSION_ARCHIVE_AUDIT={overall}")
    for leg, detail in audits.items():
        print(f"  {leg}: {json.dumps(detail, ensure_ascii=False)}")
    return EXIT_OK if overall == "ok" else (
        EXIT_REPO_FAILURE if overall == "incomplete" else EXIT_VERIFY_FAILED
    )


def _check_freshness(cfg: BackupConfig) -> int:
    """Print BACKUP_FRESHNESS for every active leg; the exit code is the worst state's."""
    worst = FRESHNESS_OK
    details = {}
    legs = [("repos", cfg.dest), (CLAUDE_SESSIONS_LEG, cfg.transcripts_dest)]
    if cfg.codex_sessions_src.is_dir():
        legs.append((CODEX_SESSIONS_LEG, cfg.codex_sessions_dest))
    else:
        details[CODEX_SESSIONS_LEG] = {
            "state": "not-yet-active", "reason": f"{cfg.codex_sessions_src} does not exist",
        }
    if cfg.runtime_data_src.is_dir():
        legs.append((RUNTIME_DATA_LEG, cfg.runtime_data_dest))
    else:
        # The leg does not run while its source root is absent, so it has no
        # snapshot to be fresh or stale about. Reported as its own state
        # rather than as `unknown` — "this leg is not active yet" is a fact
        # we established, not one we failed to.
        details[RUNTIME_DATA_LEG] = {
            "state": "not-yet-active",
            "reason": f"{cfg.runtime_data_src} does not exist",
        }
    unset = _unset_keys(cfg)
    for leg, dest_root in legs:
        if leg in unset:
            state, detail = FRESHNESS_NOT_CONFIGURED, {"reason": _not_configured(unset[leg])}
        else:
            state, detail = freshness(dest_root, cfg)
        details[leg] = {"state": state, **detail}
        if _FRESHNESS_EXIT[state] > _FRESHNESS_EXIT[worst]:
            worst = state
    print(f"BACKUP_FRESHNESS={worst}")
    for leg, detail in details.items():
        print(f"  {leg}: {json.dumps(detail, ensure_ascii=False)}")
    return _FRESHNESS_EXIT[worst]
