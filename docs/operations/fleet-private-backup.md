# Daily fleet-private backup

`hooks/backup_private.py` backs up everything git ignores — the files that
exist on this machine and nowhere else. Design record plus the restore
procedure; the engine itself lives in the `hooks/backup/` package
(`config.py`/`select.py`/`snapshot.py`/`retention.py`/
`report.py`/`progress.py`/`tree.py`, wired together by `cli.py`), `hooks/backup_private.py` is the
thin CLI shim invoked below, and `hooks/run-backup-daily.bat` is its
scheduled launcher.

`hooks/backup_private.py` is **not a hook** — it is a plain scheduled program (`hooks/run-backup-daily.bat` → an app-launcher Job → Task Scheduler, daily at 03:00) that lives here because `hooks/` is this repo's junctioned Python-tool tier: `projects.toml`, `_lib.NO_WINDOW`, and the Telegram transport are all already in it. It exists because life-os's gitignored personal content — `identity/`, per-skill `context/`/`memory/`/`conversations/`, `.env` — exists by design in exactly one place, and was once permanently deleted from it. **Anything git tracks is already safe on GitHub; anything git ignores lives on this machine and nowhere else**, and that ignored set is what this backs up.

**Selection is git-derived, in three layers.** `git ls-files --others --ignored --exclude-standard` per repo is the exact ignored set — nothing is hand-listed, so a personal file created tomorrow is covered without editing anything. A deny-list plus a per-file size cap (`max_file_mb`) drops the obvious rubbish. Then a **bulk-directory guard** drops what those two cannot: the deny-list and cap alone still select ~11.8 GB across 108k files, roughly 200× the genuinely irreplaceable set, because gitignore is also where every repo parks its generated output. So any **top-level** directory whose surviving subtree exceeds `bulk_dir_mb` is excluded whole, named with its size in the run report and the manifest, and re-admitted permanently with a per-repo `backup_include`. Top-level only and a single size threshold, deliberately: an operator has to be able to predict what this keeps without simulating an algorithm. A file-*count* threshold was tried alongside it and removed — "small but numerous" is the shape of precious data here (`whatsapp-radar/auth/` is 1,353 tiny files holding the WhatsApp session keys), not of bulk. The live selection is 5,689 files / 183 MB across 32 repos.

**Four legs, every one crossing volumes**, so each drive holds the other's crown jewels: repo residue `E:` → `C:/Users/rober/backup/fleet-private`; Claude Code's native sessions (`~/.claude/projects/`) `C:` → `E:/backup/claude-transcripts`; Codex's allowlisted native session state (`~/.codex`) `C:` → `E:/backup/codex-sessions`; and the relocated runtime-data root `C:/sqlite` → `E:/backup/fleet-runtime-data`. A destination sharing a volume with its source is refused outright. The Codex allowlist includes active and archived rollouts, `history.jsonl`, `session_index.jsonl`, and safely snapshotted `state_*.sqlite`/`thread_history_*.sqlite`; it deliberately excludes `auth.json`, caches, logs, model metadata, and unrelated app state. All use the singular `backup`, matching the `E:/backup` that already held this machine's disk images: a sibling `E:/backups` one letter away is what gets restored from by mistake under pressure.

**The third leg exists because relocation escapes git-derived selection.** `project-scaffolding` moved every always-on service's SQLite database *out* of its repo's working tree to `C:/sqlite/<app>/` — the SSD, so seven services `fsync`-ing at a poll interval stop hammering the spinning `E:` drive. That root is outside every git working tree, so `git ls-files` cannot see it at all: the databases were not size-capped or deny-listed, they were simply absent, with nothing in any report to say so. Hence a leg of its own. Two of its properties are deliberate and load-bearing:

- **No `max_file_mb` cap on session or runtime-data legs, ever.** A long transcript or growing database is exactly the payload those legs exist to preserve. Their manifests record `"max_file_mb": null` plus a `size_cap_exempt` reason rather than claiming a cap they did not apply. The size cap remains limited to gitignored repo residue.
- **Databases are snapshotted, not copied.** Every `*.sqlite3` / `*.sqlite` / `*.db` goes through SQLite's online backup API (`snapshot_sqlite`) into a temp staging tree, which the generic hardlink engine then treats as ordinary files; the staging tree is removed on every path, success or failure. A live WAL database's main file can be a near-empty shell with every committed row sitting in its `-wal` — a plain copy of it restores an *empty* table while looking like a successful backup, and copying `.sqlite3` + `-wal` + `-shm` non-atomically can produce one that will not open at all. The `-wal`/`-shm` sidecars are therefore excluded from selection: the snapshot already contains their committed contents, so a restored file needs no companions. `tests/unit/fleet_private_backup/test_fleet_private_backup.py` proves both halves against a real database with a writer connection held open — the snapshot has all 50 rows, the byte copy does not. A database that cannot be snapshotted (locked, corrupt, unreadable) is recorded as an **error** on its group, which fails the group, prints in the run report and exits non-zero — never a quiet omission. A *missing* `C:/sqlite`, by contrast, is a clean skip with a log line, not a failure: the fleet's migration to that root is still in flight, and an absent directory means "nothing has moved here yet". Once the root exists and holds databases, a zero-file result trips `check_zero_file_regressions` like any other group.

**An app names the folders of its runtime data that are kept whole.** The deny list also applies to the runtime-data leg, and it takes a video, a sound file or a log for rubbish. That is right for an app's own state and wrong for a folder of media that exists nowhere else, so the app declares such folders in its own `.fleet.toml`, as paths inside its runtime data:

```toml
[backup]
keep_whole = ["archive/media", "media"]
```

A file in one is copied whatever its name, and one with a database ending is copied as the file it is. For such an app the run report and the manifest (`listed`, in the group) name each top-level folder and each kept folder with its number of files and its size; a declared folder that does not exist shows as 0 files. A declaration that cannot be read fails the group, so it is never taken for "nothing declared". The declaration is read from the app's primary checkout under `source_root`.

**Storage is plain files with hardlink dedup.** Dated snapshots `<dest>/<YYYY-MM-DD>/<group>/<relpath>` plus a `latest/` mirror; a file whose sha256 is unchanged since the previous snapshot is hardlinked to it rather than copied (the `rsync --link-dest` shape), so every dated directory reads as a complete tree in Explorer while 14 dailies cost about one copy plus deltas. `latest/` is itself a hardlink mirror rather than a junction, so it stays valid after retention prunes the snapshot it was built from. Retention keeps 14 dailies plus one snapshot per ISO week for 8 weeks. Plain files are the point: **the restore has to need zero tooling**, because the incident restore was done by hand from plain sources.

**Session archives do not mirror deletion.** Each session destination also has `archive/` plus `archive-manifest.json`. Every current native file is added or atomically replaced from a completed dated snapshot; files missing from a later source remain in the archive. The manifest merges native session IDs and records when each file/session was last observed without logging transcript content. The rotating dated snapshots remain useful operational history, while `archive/` is the explicit-deletion-only recovery set: normal Claude cleanup, Codex migration/archive operations, and snapshot pruning cannot erase its last copy. Removal from `archive/` is a manual user operation.

**`latest/` is reconciled incrementally, not rebuilt from scratch.** Once a run has a readable previous manifest to diff against, `reconcile_latest` compares it to the manifest just written and touches only what changed — relinking an added or modified file, unlinking one that dropped out, leaving everything else exactly as it sits (checked against one directory listing of `latest/` rather than a `stat` per file, so a file that went missing by some other means is relinked rather than silently trusted). The archive reconcile reads file sizes from listings the same way. The transcripts leg alone used to re-`os.link()` all ~14.7k files every night for a delta of a few hundred — the dominant cost that walked a 2026-08-31 run into app-launcher's watchdog ceiling. The first run ever against a destination, or one with no readable previous manifest, falls back to a full rebuild — also reachable on demand as a repair path via `--rebuild-latest-full`. Each run's report line names which mode it took and, for an incremental run, the added/updated/removed counts.

**A run is never silent for long, and always says how it ended.** The launcher kills a job whose log stops growing for an hour; that kill shows as exit 15 with reason `no_output`, and no line from the engine, because a terminated process gets no say. So every loop that scales with a tree reports progress at most once a minute (step name and counts, never paths), including snapshot pruning, which deletes entry by entry. The lines come from finished work, not from a timer, so a wedged run is still killed; the longest possible silence is one opaque call, such as copying a single large file. Every other exit ends on a line naming its code and reason: `0` ok, `1` a group had file errors, `2` a sample or session-archive check failed, `3` a destination is unusable, `4` a group backed up no files, `5` an unhandled error.

**Restore procedure.** Copy the files back — there is nothing to install and nothing to decrypt:

```powershell
# Most recent copy of one repo's private files
Copy-Item -Recurse "C:\Users\rober\backup\fleet-private\latest\life-os\*" "E:\automation\life-os\"

# A specific day instead
Copy-Item -Recurse "C:\Users\rober\backup\fleet-private\2026-08-11\life-os\identity" "E:\automation\life-os\"

# Claude Code native sessions (restore while Claude Code is stopped)
Copy-Item -Recurse "E:\backup\claude-transcripts\archive\projects\*" "$env:USERPROFILE\.claude\projects\"

# Codex native session state (stop Codex CLI/Desktop/app-server first). Restore
# active/archived rollouts and JSONL files; replace SQLite files only after
# deleting stale -wal/-shm sidecars, because each archived DB is complete.
Copy-Item -Recurse "E:\backup\codex-sessions\archive\codex\*" "$env:USERPROFILE\.codex\"

# One service's runtime database — stop the service first, and delete any stale
# -wal/-shm beside it: the snapshot is complete on its own, and an orphaned WAL
# from the old file would be applied on top of the restored one.
Copy-Item "E:\backup\fleet-runtime-data\latest\sqlite\home-automation\telemetry.sqlite3" "C:\sqlite\home-automation\"
```

`manifest.json` in each snapshot lists every file with its sha256, size and mtime, plus what was excluded and why. Session manifests also carry native session IDs; `archive-manifest.json` is the cumulative no-delete inventory. Each destination root carries a plain-text `HOW-TO-RESTORE.txt`, rewritten every run. Transcripts are sensitive plaintext that can contain prompts, source, tool output, and printed credentials: keep the existing local OS access boundary, never commit them, and never send them to another service.

**It checks its own work rather than assuming.** Each run re-hashes a random sample (5%, floor 20, cap 500) of what it just wrote against its own manifest; a repo that had files in the previous manifest and backed up none this run is a hard failure, not a quiet success — unless every file it had now sits inside a bulk-guard directory named in this run's report or a denied directory (e.g. `.proof/`), which is a warning, not a failure; failures aggregate across repos (every remaining repo is still attempted) and the process exits non-zero with a distinct code per condition — `1` repo IO failure, `2` verification mismatch, `3` unusable destination, `4` zero-file regression, `6` a leg not configured — which is what the Job's `alert_on_failure` keys off. `--audit-sessions` is read-only and reports `SESSION_ARCHIVE_AUDIT=ok|incomplete|unknown` by comparing every currently discoverable native Claude/Codex file and session ID with the durable archives. `--check-freshness` reports `BACKUP_FRESHNESS=ok|stale|unknown|not-configured` and never folds "couldn't tell" or "never set up" into "fine" — a run interrupted mid-write (killed, machine shut down) leaves `.run-in-progress` in the dated snapshot, so a torn newest snapshot reports `unknown` ("last run did not finish") instead of the previous run's stale `ok`, and is never hardlinked against as a source.

```powershell
E:/automation/fleet-config/.venv/Scripts/python.exe hooks/backup_private.py --dry-run   # report selection and any same-volume destination (exit 3), write nothing
E:/automation/fleet-config/.venv/Scripts/python.exe hooks/backup_private.py --audit-sessions
E:/automation/fleet-config/.venv/Scripts/python.exe hooks/backup_private.py --check-freshness
E:/automation/fleet-config/.venv/Scripts/python.exe hooks/backup_private.py --rebuild-latest-full   # force a full latest/ rebuild (repair path)
```

Configuration is the `[backup]` table in `hooks/projects.toml` (its own table, not `[global]` keys: both `_lib.load_registry` and `skills/_lib/fleet_core/fleet_repo_scan.fleet_repos` enumerate that file by "table carrying a `cwd_prefix`", so a `[backup]` table cannot perturb the fleet-membership list). **`[backup]` is the last table in that file deliberately** — a TOML table header claims every bare key that follows it, and placing it above `architecture_ignore` silently re-parented that list out of `[global]` and dropped four repos off the architecture map. New `[global]` keys go above it. Per-repo nuance follows the `capture = true` precedent and lives in that repo's own table. Session paths are `transcripts_src`/`transcripts_dest` for Claude and `codex_sessions_src`/`codex_sessions_dest` for Codex; runtime data uses `runtime_data_src`/`runtime_data_dest`. No destination has a default: an unset one (or a `<placeholder>`) makes its leg report `not configured` by name, skip, and fail the run. `source_root` defaults to the fleet root (`src/fleet_paths.py`) and `runtime_data_src` to the runtime-data root (`src/runtime_data.py`), so `FLEET_DATA_ROOT` moves what is backed up. `--check-freshness` reports every active leg separately, and reports an absent optional source as `not-yet-active` rather than folding it into `ok` or `unknown`.

**Background priority.** On Windows the backup enters process background mode (`SetPriorityClass` with `PROCESS_MODE_BACKGROUND_BEGIN`, in `hooks/backup/priority.py`) when it starts and leaves it at exit, which drops its CPU, I/O and memory priority to very low. It reads and rewrites the whole private tree for about two hours, and at normal priority that saturated the data drive (the machine health watch raised `disk_load` critical events at the backup's hour); at background priority the drive serves everything else first and the backup takes what is left, so it may run longer. The run logs one info line when the mode is entered, or one warning with the error when Windows refuses; a refusal never fails the backup. It is a no-op on other platforms. During a real run the process shows "Very low" I/O priority in Resource Monitor.

**Scheduling.** The daily 03:00 Job is registered in app-launcher's Jobs registry (machine-local `config/jobs.json`, so it is not committed here). It can only be created once `hooks/run-backup-daily.bat` exists at the primary checkout — the launcher's save-time preflight refuses a `script_path` that is not on disk, which is why this is a post-merge step rather than part of the branch:

```powershell
$body = @{ id = 'fleet-private-backup-daily'; name = 'Fleet Private Backup'
           script_path = 'E:\automation\fleet-config\hooks\run-backup-daily.bat'; args = ''
           schedule = @{ type = 'daily'; at = '03:00' }
           alert_on_failure = $true; visible = $true } | ConvertTo-Json -Depth 5
Invoke-RestMethod -Uri 'https://127.0.0.1:8445/api/jobs' -Method Post -Body $body `
  -ContentType 'application/json' -SkipCertificateCheck
```
