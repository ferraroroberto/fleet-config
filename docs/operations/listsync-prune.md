# ListSync log prune

OneDrive's Microsoft Lists sync engine writes diagnostic logs of about 1 MB into `%LOCALAPPDATA%\Microsoft\OneDrive\logs\ListSync\Local` and never removes them, so the folder grows without limit. `skills/_lib/listsync_prune.py` deletes the files there that are older than 14 days, and a weekly app-launcher Job runs it with no arguments.

## Run it by hand

```powershell
& E:/automation/fleet-config/.venv/Scripts/python.exe E:/automation/fleet-config/skills/_lib/listsync_prune.py --dry-run
& E:/automation/fleet-config/.venv/Scripts/python.exe E:/automation/fleet-config/skills/_lib/listsync_prune.py
```

The dry run prints every file that would go and deletes nothing. A real run prints the files deleted, the space freed, the files skipped and the folder's size afterwards. That report is what the Jobs tab shows.

## What it will not do

- It has no option to prune another path. It refuses (exit 2) when `LOCALAPPDATA` is not an absolute path, or when the `ListSync\Local` folder is redirected elsewhere by a link.
- It never follows a junction or symlink inside the folder, and it leaves empty subfolders in place.
- A file in use or protected is skipped and counted, not an error.
- A missing folder is "nothing to do" (exit 0).
- When part of the folder cannot be read, the run exits 3 (not confirmed) and reports the size as a floor.

The Job runs `script_path` = this file, with no `args`, on a weekly schedule; the launcher picks this repo's `.venv` interpreter.
