# Start here: install and run fleet-config

This page takes fleet-config from a fresh clone to linked hooks, skills and global instructions, one step at a time. Each step has a command, a check that it worked, and what to do if it did not. How the repo works once it is installed: [quick-reference.md](quick-reference.md). Link mechanics, migrating an existing agent home and the opt-in switches: [install.md](install.md).

fleet-config has no server and no port. "Running" it means the agent homes link to this checkout and the agent loads the hooks.

## 1. Check the prerequisites

You need Windows 10 or 11 with PowerShell, `git`, Python 3.12 or newer through the `py` launcher, and Node (`npx`) for the static-analysis stage of the gate. An agent such as Claude Code must already be installed, because the hooks and skills are loaded by it.

```powershell
git --version
py -3 --version
node --version
```

- **Check:** all three print a version, and Python is 3.12 or newer.
- **If it fails:** install the missing tool (git from git-scm.com, Python from python.org with the `py` launcher ticked, Node from nodejs.org), open a new terminal and run the check again.

## 2. Clone and create the virtual environment

```powershell
git clone https://github.com/ferraroroberto/fleet-config.git
cd fleet-config
py -3 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The runtime is stdlib-only; `requirements.txt` holds the dev tools the gate calls (`ruff`). Always run Python by the `.venv` path, never from an activated shell.

- **Check:** `& .\.venv\Scripts\python.exe -m ruff --version` prints a version.
- **If it fails:** a `pip` error names the package; fix the network or proxy problem and run the `pip install` line again, which is safe to repeat.

## 3. Link the repo into the agent homes

```powershell
.\install.ps1
```

The installer creates junctions for directories and symlinks for single files under `~/.claude`, `~/.agents`, `~/.codex`, `~/.pi/agent` and `~/.copilot`, and seeds the machine-local `hooks/projects.toml` from `hooks/projects.toml.example`. It asks for one UAC prompt the first time it creates a symlink.

- **Check:** the run ends with `Done. created=<n> skipped=<n> blocked=0` and exits 0; a second run reports every link as skipped.
- **If it fails:** a `BLOCKED` line names a real file or directory that sits where a link belongs. Rename it as [install.md](install.md#migrating-an-existing-agent-home) describes and run `.\install.ps1` again.

## 4. Secrets (human)

Copy `.env.example` to `.env` and fill only what you use: `TELEGRAM_BOT_TOKEN` (hook and workflow notifications, from the Telegram bot you create with BotFather) and the Board link key the example names (the phone-reachable address of your own app-launcher). Skip this step if you want no notifications.

- **Check:** the key names you need are present in `.env`; never print the values.
- **If it fails:** with a key missing, notifications are skipped silently and everything else works.

## 5. Wire the hooks into the agent (human)

Merge the `hooks`, `env`, `cleanupPeriodDays`, `feedbackSurveyRate` and `attribution` blocks of `settings.template.json` into `~/.claude/settings.json`, make `statusLine.command` run `~/.claude/statusline-command.ps1`, then restart Claude Code. The shim paths in that file use forward slashes.

- **Check:** a new Claude Code session starts with no `Hook module not found` line, and a commit message with a `Co-Authored-By` trailer is refused by the no-trailer hook.
- **If it fails:** a `Hook module not found` line means the path in `settings.json` does not resolve through the `~/.claude/hooks` junction; run step 3 again and compare the command string with `settings.template.json`.

## 6. Run the gate

```powershell
& .\.venv\Scripts\python.exe skills/_lib/gate_evidence.py run --label gate -- .\.venv\Scripts\python.exe tests/run_acceptance.py
```

- **Check:** the run exits 0 and its last summary line reads `Failed: 0`.
- **If it fails:** the failing unit is named in the output; read the ratchet or hook doc it points to ([docs/ratchets.md](ratchets.md), [docs/agents/hooks.md](agents/hooks.md)) before changing code, and never raise a baseline to pass.

## Next

- How the repo works behind the scenes: [quick-reference.md](quick-reference.md).
- Update, migrate, uninstall: [install.md](install.md).

## For an agent

Work the steps in order and run each success check before the next step. Stop and ask the owner at every step marked **human**: step 4 (the `.env` values) and step 5 (editing the live `~/.claude/settings.json`). Never edit the live `settings.json` yourself, never invent a secret, never write a value into `.env` the owner has not given, and never delete a file or a link to get past a failed step.
