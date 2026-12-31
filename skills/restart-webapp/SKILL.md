---
name: restart-webapp
description: "Safely restart the current project's webapp and verify the new build is live."
---

# /restart-webapp

Restart the webapp for the **current project** (based on `cwd`), then confirm the new build is serving.

## What this does

This invokes `~/.claude/hooks/restart_and_verify_webapp.py`, which:

1. Detects the project from the current working directory (looks it up in `~/.claude/hooks/projects.toml`).
2. Reads the project's `webapp_port`, `restart_cmd`, and `tray_cmd` from `projects.toml`.
3. Kills **only** the app's own listener on `webapp_port` (wildcard or loopback) — never blanket-kills `python.exe`. No other port is targeted. `[global].never_kill_ports` is not consulted, so a project whose own `webapp_port` is listed there (local-llm-hub, :8000) is still restarted.
4. Brings the webapp back. For **tray-owned apps** an idempotent `tray.bat` no-ops while the tray lives, so those projects declare a `restart_cmd`: the restart the repo itself documents (its restart check, or `tray.bat --restart`), which keeps the app's saved settings and leaves the `:8446` session-host alone. A just-killed port can linger in `TIME_WAIT`, so the restart settles and retries. Projects without a `restart_cmd` fall back to running `tray_cmd` (`tray.bat`).
5. Polls `<api_version_path>` (default `/api/version`) until `git_sha` matches `git rev-parse HEAD`.
6. Compares the scheme that answers and the addresses the app listens on with what they were before the restart.
7. Reports the new `asset_hash` so I know the build I'm looking at is the one I just shipped. On an unrecoverable failure it prints the manual-recovery commands instead of a bare `nothing listening`.

Exit codes: **0** the live `git_sha` was read and matches HEAD · **1** the project isn't in `projects.toml` · **2** the kill/restart failed, or the live build never converged to HEAD · **3** `UNCONFIRMED` — the webapp is up but its build identity could not be established (HEAD unreadable, or the version payload carries no `git_sha`; or the app was listening before and its scheme could not be read on both sides) · **4** `CHANGED` — the app came back on another scheme or listening address, so report both and do not call it live. **3 is not a success**: report it as "restarted, build identity unverified" and say which build is live is unknown — never as a verified restart (fleet-config#562).

## How to invoke it

Run this from the project root (so `cwd` resolves to the right project in `projects.toml`):

```powershell
& E:/automation/fleet-config/.venv/Scripts/python.exe "C:/Users/rober/.claude/hooks/restart_and_verify_webapp.py"
```

Report the script's output verbatim — the user wants to see the build line (`git_sha=... asset_hash=...`) before considering the restart done. If the script exits non-zero, surface the stderr and stop.

## When NOT to use this

- During a long debug loop where the user is iterating on backend code and watching logs — restarting yanks their session.
- For projects that aren't registered in `projects.toml` — add them first (or use the manual ritual for one-off projects).
