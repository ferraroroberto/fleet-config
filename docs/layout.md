# Layout

Where code goes in this repo. `fleet_ratchets.structure_ratchet` enforces it (shape `skills-governance`, declared in `.fleet.toml`); the rules are in project-scaffolding's repo-layout and structure-ratchet references. The README's layout tree describes every file at the root and the hooks; this page is the map of the folders and where a new file belongs.

## Top-level folders

- `skills/` — one folder per fleet skill (`skills/<name>/SKILL.md`, plus the helpers private to that one skill). `skills/_lib/` holds the shared library: CLIs that a `SKILL.md` invokes by path (`skills/_lib/<entry>.py`, which keep their path) and packages shared by two or more skills (`skills/_lib/<pkg>/`).
- `hooks/` — one module per hook, the shared core (`_lib.py`, `hook_wire/`) and the helpers a hook family owns (`secret_scan/`, `lane_compact/`, `lane_background/`). `hooks/agents/<agent>/` holds one agent's integration of the hook layer (`agents/agy/` holds the Antigravity plugins, one per folder, and `agents/copilot/` the Copilot CLI hook definition, both installed by copy; `agents/copilot/default-model.txt` is the Copilot model id the installer saves as the CLI default; `agents/codex/` holds the Codex agent definitions and the model catalog the policy writer merges; `agents/pi/extensions/` is junctioned to `~/.pi/agent/extensions`). Linked into `~/.claude/hooks` and `~/.codex/hooks` by `install.ps1`.
- `scripts/` — this repo's own shell scripts, in subfolders; the ratchets are not copied here but come from the pinned `fleet-ratchets` package (`scripts/shell/` holds the PowerShell profile snippet `install.ps1` wires into `$PROFILE` and `fleet_home.ps1`, the `~/.fleet` helpers both installers dot-source; `scripts/standby/` holds the first step of a standby machine, which runs before Python exists; `scripts/tray/` holds `tray_lifecycle.ps1`, the shared tray restart helper every fleet repo's `tray.bat` runs from the `~/.claude/tray/` junction).
- `tests/` — the standalone suites the gate runs, as `tests/<level>/<domain>/`: one domain folder per hook family, skill or `skills/_lib` package (for example `tests/unit/hooks/`, `tests/unit/chief_ops/`), and the two browser suites under `tests/e2e/`. Beside the levels: `tests/acceptance/` (the gate's own dispatcher and checks), `tests/_lib/` (shared helpers), `tests/harness/` (manual probes of live agent harnesses), `tests/web_review/` and `tests/fixtures/`.
- `docs/` — durable reference, one file per topic, grouped by type:
  - `agents/`: the coding agents and what configures them (hooks, skills index, harness parity, model tiers, transcripts, quota).
  - `chief/`: the Chief, its lanes and its reports.
  - `operations/`: what runs on the machine (scheduled runs, probes, backups, notifications, passwords).
  - `standards/`: rules every fleet repo or change follows, and the gotchas behind them.
  - `ratchets/<group>/`: one page per ratchet, vendored from project-scaffolding, with the same group names in every repo; `docs/ratchets.md` is the index.
  - `skills/`: the operating notes for individual skills.
  - The root keeps the entry pages, this repo's diagram and the pages that public articles or another app's configuration link by path (`chief-journal.md`, `chief-mailbox.md`, `chief-plan.md`, `fleet-guide.md`, `grok-bot-skill-pack.md`, `owner-check.md`, `ratchets.md`, `structure-census.md`); moving one of those breaks a link this repo cannot fix.
- `architecture/` — the generated fleet and config maps and the contract docs beside them (allowed by the shape).
- `.claude/` — this repo's own project skills and workflows (hidden, so not a layout folder).

## Exceptions recorded in the baseline

These shrink with each move and are not allowed to grow.

- **Root files.** The design specs and rubrics, `global-CLAUDE.md`, the statusline and config-writer scripts, `settings.template.json`, `codex-hooks.json` and `uninstall.ps1` sit at the root because `install.ps1` and the agent homes link them by that path. Moving one means changing the installer, the links on every machine and the docs that cite it, so each move is its own change.
- **Folder type.** `tests/acceptance/` holds JSON expectations beside its code.

A new exception needs its reason in this file and in `.fleet.toml`.

## Where new code goes

- A helper used by one skill stays in that skill's folder; at its second caller it moves to `skills/_lib/`.
- A new hook is `hooks/<name>.py`; code two hooks share goes in `hooks/_lib.py` or a package beside it.
- A new test lands in `tests/unit/<domain>/` (or `tests/api/`, `tests/e2e/`), the domain mirroring the code it covers.
- New or changed chief orchestration code (`skills/_lib/chief/`, `chief_ops.py`, `chief_plan.py`, `chief_managed.py`, `hooks/chief_*.py`) is checked against [the concurrency checklist](chief/chief-concurrency.md).
- A new document is `docs/<group>/<topic>.md`, in the group above that fits, named for its topic and never dated.
