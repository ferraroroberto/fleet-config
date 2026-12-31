# Standby machine

A second Windows machine kept ready to replace the main one. It holds every fleet repo, its `.venv`s and a copy of the main machine's private state, with every service off. One command makes it live.

Only one machine may be live. Two of them would poll the same bots and run every Job twice, so `promote` refuses while the main machine answers, and the drill refuses on a machine where anything is running.

| Command | What it does |
| --- | --- |
| `bootstrap` | Clone or update the repos, create the `.venv`s, restore the private state, run `install.ps1`, prove nothing is running |
| `drill` | The same refresh without the installer, once a week |
| `status` | Is anything able to run here, and how did the last drill end |
| `promote` | Go live: register the Jobs, start the launcher at logon and now |
| `demote` | Back to standby, once nothing is running |

All of them are `skills/_lib/standby/cli.py <command>`, run from the fleet-config checkout with its `.venv` Python. Each step prints one line, `pass`, `fail` or `unknown`. Exit 0 means every step passed, 1 a step failed, 2 the command refused before changing anything, 3 a fact could not be established.

## Where the state comes from

The restore reads the folders the [daily private backup](fleet-private-backup.md) writes: the repos' ignored files (config, `.env`), the Claude Code and Codex sessions, and the databases. There is no cloud copy. The standby must reach those folders while the main machine is still well: over a network share, or on a disk carried over.

That makes the weekly drill the real protection. After the main machine is lost, its shares are lost too, and the standby goes live with what the last good drill put in place. The backup folders are plain text and hold credentials and conversations, so share them read-only with one account, on the private network only.

## Set up

1. **Give the standby the same fleet path as the main machine.** Restored config, Jobs and session folders name it. A junction or `subst` is enough when the drives differ. The `paths` step fails until it is right.
2. **Check the disk.** The sessions and databases are the bulk of it. A restore that would leave under 5 GB free does not start.
3. **Run the bootstrap** from Windows PowerShell, with the script copied from this repo:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1 -FleetRoot <fleet folder> -Owner <GitHub account>
   ```

   It installs git, the GitHub CLI, Python, Node, Tailscale and the coding-agent CLIs, asks you to sign in to GitHub, and clones fleet-config. The first run then stops after writing `%LOCALAPPDATA%\fleet-standby\config.toml`.
4. **Fill in that file:** the four backup folders, the main machine's address and ports, and one or more witnesses. A witness is another always-on machine on the same private network. It is how `promote` tells "the main machine is off" from "this machine is cut off".
5. **Run the same command again.** It does the rest and is safe to repeat. `install.ps1` asks for one administrator prompt the first time.
6. **Do the steps only a person can do:** sign in to Tailscale and to each coding agent, and follow step 5 of [start-here.md](../start-here.md#5-wire-the-hooks-into-the-agent-human) for the hooks. Claude Code asks once per repo folder whether you trust it.
7. **Install the GPU runtime:** the NVIDIA driver, then the installers in local-llm-hub's `scripts` folder (`install_llama_cpp.py`, `install_whisper_cpp.py`, `install_tts.py`, `download_models.py`). Models are too large for the backup and are downloaded again.
8. **Node repos** need `npm ci` in their folder; the bootstrap only builds Python environments.
9. **Schedule the drill,** away from the main machine's backup run: `cli.py schedule --day SUN --at 12:00`. It runs while you are logged on.

**Check:** `cli.py status` prints `pass quiet` and `pass last drill`.

## The weekly drill

The task writes to `drill.log` and `last-drill.json` in `%LOCALAPPDATA%\fleet-standby`. It sends no message, so look at `cli.py status` now and then: it fails when the last drill failed or is more than 8 days old.

| Step | What `fail` means |
| --- | --- |
| `repos` | A repo could not be cloned or fast-forwarded; it is named |
| `paths` | The main machine's fleet path does not lead here |
| `venvs` | A `pip install` failed; it is tried again next time |
| `restore <leg>` | The backup folder is out of reach, its newest snapshot did not end `ok` or is older than `max_age_hours`, a file does not match its recorded hash, or the disk is too small |
| `quiet` | A fleet task, startup entry, port or process exists on the standby |

Files already in place with the right size and time are not copied again, and 50 of them are re-read each run. Files the snapshot does not name are never deleted. A file git tracks is never restored.

## Promote

1. Make sure the main machine is off and will stay off: unplug it, or take it off the network.
2. Rehearse without changing anything: `cli.py promote --dry-run`.
3. Run `cli.py promote`. It asks the main machine three times, and a refused connection counts as an answer. When the machine cannot be asked, or no witness replies, it refuses too.
4. Register by hand the Jobs it lists: those need an elevated shell, and app-launcher's `docs/jobs/jobs-tab.md` has the steps. A service with its own logon task (fleet-database) needs its installer run once.
5. Open the launcher at the standby's own private-network name, not the old one. Certificates restored from the main machine carry its name, so issue new ones. Then open a session and check that its history is there.

Work done on the main machine after the last good drill is not on the standby, except what was pushed to GitHub.

## Back to standby

Never start the repaired main machine while the standby is live. First stop the standby:

1. Quit every tray and turn off "start at logon" in the launcher's settings.
2. Remove the Jobs' tasks: `Get-ScheduledTask -TaskPath '\AppLauncher\*' | Unregister-ScheduledTask`.
3. Run `cli.py demote`. It refuses, and lists what is left, until nothing is running.

The next drill overwrites the standby's state with the main machine's backup. Copy across anything new from the time it was live **before** you run it.

## Why it is built this way

- **Its config lives outside every repo and outside `~/.fleet`.** In a repo, the restore would overwrite it with the main machine's file; `install.ps1` refuses a `~/.fleet` holding files it did not write.
- **A machine without that config refuses every command.** Running the drill on the main machine by mistake would replace live state with last night's. The `quiet` check before the restore is the second guard.
- **Restored databases lose their old `-wal` and `-shm` files.** The backup holds a complete database; an old log applied over it would damage it.
