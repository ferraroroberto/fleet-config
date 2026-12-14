# fleet-config

Versioned home for my user-scope [Claude Code](https://docs.claude.com/en/docs/claude-code) configuration — the hooks, helpers, skills, slash commands, statusline, and global `CLAUDE.md` that live in `~/.claude/` and shape how Claude behaves across every project on my machine.

The hooks here are project-aware via a single `hooks/projects.toml` registry: generic at code level, per-project nuance (ports, pre-ship gate triggers, "never kill these ports") in one TOML file.

## Why this repo exists

`~/.claude/` is a kitchen sink — cache, transcripts, plans — so it can't all be a git repo. But the *config* inside it (hooks, skills, the global `CLAUDE.md`) is real source code: it shapes every Claude session, breaks silently when typoed, and needs to be reviewed, diffed, and reverted like any other code. Before this repo, edits to `~/.claude/hooks/*` and friends were unversioned. Now they aren't.

## What's in here

Reference material lives in [`docs/`](docs), one file per topic, so starting
work in this repo doesn't cost the whole catalogue:

- **[`docs/fleet-guide.md`](docs/fleet-guide.md)** — the whole fleet explained
  to a newcomer: the layers, every repo in one line (generated from each
  `.fleet.toml`), how work flows from issue to merge, and the shared
  mechanisms. Start here.
- **[`docs/hooks.md`](docs/hooks.md)** — the Tier 1 hook reference: every hook
  in `hooks/`, what it blocks or nudges, its `projects.toml` keys, and why it
  exists. Also the tooling that ships in that tier: the context filter, the
  Telegram notify transport and the deterministic completion ping, the
  conversation-memory engine.
- **[`docs/skills.md`](docs/skills.md)** — the three skill tiers (global
  `skills/`, fleet-only `.claude/skills/`, and a subsystem's own
  directory-scoped `.claude/skills/`), the full per-skill inventory, the
  scheduled-run adapter, and the cross-skill `_lib/` primitives:
  claim-or-worktree concurrency, the issue lifecycle marker, the
  UX-conformance gate, the deploy-coverage gate, the design-review
  measure/rubric/scoring/judgment/report core with its run ledger, issue
  filing and fleet sweep, and stranded index locks.
- **[`docs/code-quality.md`](docs/code-quality.md)** — the portable
  explanation of how code quality is guaranteed: the principles, the life of
  a check, the hook / gate / audit layers, one section per ratchet, how to
  add a check and how to port the system to another codebase.
- **[`docs/ratchets.md`](docs/ratchets.md)** — the thirteen ratchets that gate
  the acceptance run: what each fails on, its gate, `.fleet.toml` options,
  baseline size and scaffold doc, and how to fix a hit or burn a baseline
  down.
- **[`docs/cross-agent-parity.md`](docs/cross-agent-parity.md)** — the
  per-agent capability matrix (Claude Code · Codex · Pi · Copilot · Grok ·
  Antigravity), what is wired and what is a documented non-goal, the
  verification probes, and statusline parity.
- **[`docs/install.md`](docs/install.md)** — the link table `install.ps1`
  creates, the other surface this repo ships (`scripts/tray/`), and
  the migration recipes for an agent home that already holds real files.
- **[`docs/fleet-scope.md`](docs/fleet-scope.md)** — which repos fleet-wide
  runs reach: the machine-local `hooks/projects.toml` and its tracked example,
  the `architecture_ignore` switch, the `fleet_status.py` writer, every
  enumeration route's treatment, and the rule that an active repo has a
  recognised gate (`fleet_gate.py`).
- **[`docs/fleet-private-backup.md`](docs/fleet-private-backup.md)** — the
  daily backup of everything git ignores, native Claude/Codex sessions, and
  the relocated runtime-data root (`C:/sqlite`), including explicit-deletion-
  only session archives and restore procedures.
- **[`docs/fleet-root-move.md`](docs/fleet-root-move.md)** — moving the fleet
  root to another volume behind a junction: the junction-sensitivity
  inventory, the cut-over, post-check and rollback scripts, and the runbook.
- **[`docs/architecture.mmd`](docs/architecture.mmd)** — this repo's own
  internal structure diagram, hand-authored and under a same-PR anti-staleness
  contract.

Per-topic references that the intro used to carry, one file each:

- **[`docs/adding-a-coding-harness.md`](docs/adding-a-coding-harness.md)** —
  how shared guards emit each harness's refusal format ([Codex refusal
  conformance](docs/adding-a-coding-harness.md#codex-refusal-conformance)),
  the [shared edit contract and Codex syntax
  feedback](docs/adding-a-coding-harness.md#shared-edit-events-and-codex-syntax-feedback)
  (renames included; unknown targets or outcomes are unverified), and [Pi
  policy conformance](docs/adding-a-coding-harness.md#pi-policy-conformance)
  (`hooks/agents/pi/extensions/policy_hooks.ts`).
- **[`docs/cross-agent-parity.md`](docs/cross-agent-parity.md#command-and-edit-policy-coverage)**
  — which command and edit policies Codex and Pi carry, with observed
  block/advice semantics and explicit unsupported surfaces.
- **[`docs/install.md`](docs/install.md#scoped-project-discovery)** — scoped
  per-project skill discovery links (`install.ps1 -ProjectRoot <checkout>`).
- **[`docs/workflow-capabilities.md`](docs/workflow-capabilities.md)** — the
  interactive capability contract binding delegation, collection and
  questions for shared issue/audit workflows; independent-review and
  human-review gates stay mandatory when tools are absent.
- **[`docs/quota-snapshots.md`](docs/quota-snapshots.md)** — the versioned
  Claude/Codex quota snapshot contract.
- **[`docs/stall-probe.md`](docs/stall-probe.md)** — the always-on host stall
  probe for whole-box freezes.
- **[`docs/dead-code-beacon.md`](docs/dead-code-beacon.md)** — the reversible
  `.pth` start beacon feeding the entry-point inventory
  (pilot: `automation`).
- **[`docs/scheduled-runners.md`](docs/scheduled-runners.md)** — the shared
  Claude/Codex scheduled-skill runner, with its ownership probe
  (`tests/harness/probe_scheduled_runner.py --ownership-only`). Pi/Grok and Codex
  delegated-child execution remain unverified.
- **[`docs/conversation-capture.md`](docs/conversation-capture.md)** —
  native Claude/Codex/Copilot transcript capture, the explicit Codex and
  Copilot opt-in and current limits.
- **[`docs/structure-census.md`](docs/structure-census.md)** — the read-only
  fleet code-structure census and its before-and-after comparison, with what
  each number means.
- **[`docs/agent-hosting-options.md`](docs/agent-hosting-options.md)** — where
  coding agents can run (server, own computer, hybrid, vendor cloud), how work
  and wake-ups reach them, and how a VPS + tmux setup compares with the tower +
  launcher model.
- **[`docs/grok-bot.md`](docs/grok-bot.md)** — keeping the Grok Bot desktop app
  running as a phone front door: status, ensure, the board token and the single
  outage ping.
- **[`docs/grok-bot-skill-pack.md`](docs/grok-bot-skill-pack.md)** — the Grok Bot
  instruction pack and the `relay.py` send/read helper behind it: the commands
  it may run, why Always allow makes the rules the only guard, and what the relay
  refuses.
- **[`docs/fleet-password.md`](docs/fleet-password.md)** — the owner-run script
  that sets one sign-in password in every app through its vendored setter.
- **[`docs/layout.md`](docs/layout.md)** — where code goes: the folders, the
  declared extra roots and the recorded exceptions.

The rest of `docs/` is one file per durable topic — see the directory.

## Layout

```
fleet-config/
├── README.md
├── CLAUDE.md                       # short — tells future-Claude how this repo works
├── global-CLAUDE.md                # exposed as ~/.claude/CLAUDE.md, ~/.codex/AGENTS.md, ~/.pi/agent/AGENTS.md, ~/.copilot/copilot-instructions.md (symlinks) and, as two generated size-capped parts, ~/.gemini/GEMINI.md + AGENTS.md for Antigravity — agent-neutral global instructions
├── design.md                       # exposed as ~/.claude/design.md (symlink) — fleet web-app design system (light); navigation + interaction contract (rationale + references: docs/design-system.md)
├── design.dark.md                  # exposed as ~/.claude/design.dark.md (symlink) — same token names, dark values (Vercel light/dark convention)
├── design.web.md                   # exposed as ~/.claude/design.web.md (symlink) — fleet web-page design contract (public static sites): token names and roles, layout, components, accessibility, search facts and budgets; each site sets its own brand values
├── design.web.rubric.toml          # the page rubric for web pages: design.rubric.toml's schema, rules for hierarchy, readability, touch, accessibility, trust, search and performance; scored by `design_review measure-web`, which starts the site's own preview and measures 390/800/1440 px
├── design.rubric.toml              # /design-review rule set (ids, thresholds, severities, penalties, grades, mock-up ids) + the [[judgment]] checklist a fresh-context judge answers, read by skills/_lib/design_review/ — versioned on its own; runs are diffed by rule id from a local ledger under hooks/state/design-review/ and filed as one managed design-review issue per repo on request
├── statusline-command.ps1          # exposed as ~/.claude/statusline-command.ps1 (symlink) — custom statusline (Claude only)
├── codex_statusline.py             # opt-in, comment-preserving merge of native Codex footer fields into ~/.codex/config.toml
├── grok_statusline.py              # Grok Build status line (command row, Claude's limits labelled as Claude's) + its opt-in ~/.grok/config.toml merge
├── codex_model_policy.py           # opt-in, atomic merge of the versioned Codex model policy (codex/) into ~/.codex/config.toml
├── session_retention.py            # opt-in, atomic ten-year Claude/Codex native-session retention config
├── config_edit.py                  # atomic_write, line-level TOML regexes and the quote/comment-aware TOML scanner shared by the three root config writers above
├── .gitignore
├── install.ps1                     # creates junctions/symlinks into the agent homes: ~/.claude, ~/.agents, ~/.codex, ~/.pi/agent, ~/.copilot; also wires scripts/shell/claude-otel-project.ps1 into $PROFILE
├── uninstall.ps1                   # mirror of install.ps1: the manifest links + the $PROFILE OTel block, agy plugin, copilot hook and copilot default model it writes outside it
├── hooks/                          # junction → ~/.claude/hooks AND ~/.codex/hooks (Codex)
│   ├── _lib.py                     # shared hook core (state, spawn flag, git/gh wrappers, payload accessors); re-exports hook_wire/ (harness_wire.py + registry.py + edit_events.py) so no hook's import line changes
│   ├── hook_wire/harness_wire.py   # multi-harness wire protocol: stdin-JSON + normalize_payload inbound, block/warn/rewrite/allow dialects outbound
│   ├── hook_wire/registry.py       # projects.toml loader + cwd→project matching + Telegram/board-URL notify routing
│   ├── hook_wire/edit_events.py    # shared EditEvent normalization + apply_patch envelope parsing
│   ├── projects.toml.example       # tracked template of the machine-local, gitignored projects.toml: per-project nuance (ports, gate triggers, never-kill ports) + the fleet-scope switch (docs/fleet-scope.md)
│   ├── run-hook.ps1                # Claude Code shim — settings.template.json routes hooks through this
│   ├── hook_dispatch.py            # runs several hooks in one venv-Python process and folds their verdicts into one answer; the template's `Bash` and `PowerShell` PreToolUse entries and the agy plugin run through it
│   ├── pre_commit_no_ai_trailer.py
│   ├── secret_scan_guard.py
│   ├── secret_scan/                # secret_scan_guard's read sink (refuse printing an untracked secret file, from a shell or Read/Grep) + shared shell-path resolution
│   ├── gh_body_file_guard.py       # PreToolUse on Bash: nudge gh --body heredocs/backticks → --body-file; PowerShell here-strings in Bash
│   ├── bash_cmdexe_syntax_guard.py # PreToolUse on Bash: nudge cmd.exe-only syntax (%VAR%, dir /s, caret continuation) — Bash tool runs Git Bash, not cmd.exe
│   ├── bash_windows_path_guard.py  # PreToolUse on Bash: block unquoted Windows drive-letter backslash paths — Git Bash strips the backslashes
│   ├── safe_kill_guard.py          # PreToolUse on Bash/PowerShell: refuse dangerous kill/push/power commands, unbounded keep-alives, bare restarts in scheduled runs
│   ├── ui_proof_merge_guard.py     # PreToolUse on Bash/PowerShell: refuse `gh pr merge` on a UX diff without .proof/<PR>/index.html or the proof judge's pass
│   ├── main_commit_guard.py        # PreToolUse on Bash/PowerShell: refuse `git commit` on the default branch unless a scheduled map refresh holds its marker
│   ├── venv_discipline.py
│   ├── py_syntax_check.py
│   ├── docs_dated_filename_guard.py   # PreToolUse on Write: block dated YYYY-MM-DD- filenames under docs/
│   ├── block_askuserquestion_chief.py # PreToolUse on AskUserQuestion: block for chief-managed sessions — enforce, don't just discourage
│   ├── chief_waiter_stop.py           # Stop: refuse the chief's turn end while lanes run and no waiter heartbeat is live
│   ├── lane_compact/                  # a dispatched lane's handoff-then-compact at a per-model threshold (thresholds.toml; docs/lane-compact.md)
│   ├── telegram_file_reply_guard.py   # PreToolUse on the Telegram reply tool: files only to the sender's private chat (opt-in per project)
│   ├── branch_before_edit_guard.py    # PreToolUse on Edit|Write|MultiEdit: block launcher-dispatched edits on the default branch, resolved from the target path (gitignored targets exempt)
│   ├── hub_bypass_warn.py             # PostToolUse on *.py: nudge inline `claude -p` → route through the local hub
│   ├── browser_stealth_lint.py        # PostToolUse: nudge a browser-launch file missing the anti-bot stealth kwargs
│   ├── chief_handover_sessionstart.py # SessionStart: hand the standing fleet chief its last-written run log back
│   ├── index_lock_sessionstart.py     # SessionStart: report any fleet repo sitting on a stranded `.git/index.lock`
│   ├── context_filter.py              # local deterministic output compressor used by the context-filter hook/eval
│   ├── context_filter_cli.py          # wrapper/eval CLI: shadow, rewrite, retrieve, fixture benchmark
│   ├── context_filter_hook.py         # PreToolUse rewriter: runs supported commands through the compressor (mode: see docs/hooks.md, Graduation)
│   ├── restart_and_verify_webapp.py   # also exposed as the /restart-webapp skill
│   ├── notify_on_idle.py            # Notification hook (via run-hook.ps1): opt-in Telegram ping
│   ├── codex_attention.py           # safe, redacted PermissionRequest + Stop question Telegram ping
│   ├── session_state.py             # UserPromptSubmit|Stop|SessionEnd: the Fleet-Board session-row engine (hooks/state/sessions-state.json)
│   ├── session_state_codex.py       # Codex working/needs-you/SessionEnd adapter → shared state
│   ├── session_state_pi.py          # thin Pi adapter → session_state (shelled out to by hooks/agents/pi/extensions/session_state.ts)
│   ├── chief_inbox.py               # a chief-managed worker's Stop/SessionEnd → one event file the chief's `inbox` claims (docs/chief-mailbox.md)
│   ├── notify_send.py               # shared Telegram transport (importable + CLI, stdlib-only)
│   ├── notify_complete.py           # deterministic skill-completion ping (issue-* skills call this); finish/yolo carry a work-summary roll-up
│   ├── work_summary.py              # deterministic PR work-summary (file/LOC roll-up + per-file table) from `gh`, no LLM; importable + CLI
│   ├── conversation/transcript_readers.py  # native Claude/Codex/Copilot stored transcript normalization
│   ├── conversation_capture.py     # Stop hook: captures a session to markdown (projects.toml-driven, opt-in; wired from the project's own settings.json)
│   ├── session_index.py            # SessionStart hook: lazily digests settled captures into conversations/index.md
│   ├── conversation_index.py       # the indexer (lib + CLI) session_index runs; digests via the hub, writes index.md + index.json
│   ├── conversation_search.py      # CLI: ranked FTS5 search over captures, returns each hit's resume command
│   ├── conversation_title.py       # CLI: set/clear a conversation's user title (titles.json sidecar, survives re-indexing)
│   ├── conversation/backfill.py    # CLI: capture a stored transcript a live Stop hook never captured (harness store scan, session-start filename stamping)
│   ├── backup_private.py           # thin CLI shim (not a hook — a scheduled program) → hooks/backup/'s `main`
│   ├── backup/                     # the daily fleet-private backup engine: config/select/snapshot/retention/report + a thin cli.py
│   ├── run-backup-daily.bat        # its scheduled launcher (app-launcher Job → Task Scheduler)
│   ├── agents/agy/fleet-conversation-capture/  # Antigravity `agy` Stop plugin → conversation_capture.py (opt-in per project) — installed the same way
│   ├── agents/agy/fleet-context-filter/   # Antigravity `agy` PreToolUse plugin: safety guards + context filter (plugin.json + hooks.json) — installed by copy, not junction, with the `{{HOME}}` and `{{REPO}}` placeholders rendered to real paths; drift-guarded by tests/run_acceptance.py
│   ├── agents/agy/fleet-session-state/    # Antigravity `agy` Board-state plugin (PreInvocation + Stop → session_state.py) — installed, rendered and drift-guarded the same way
│   ├── agents/copilot/fleet-context-filter.json   # Copilot CLI hook wiring (fleet-context-filter.json: preToolUse + modifiedArgs) — copied into ~/.copilot/hooks/ with `{{HOME}}` and `{{REPO}}` rendered, drift-guarded
│   ├── agents/copilot/default-model.txt           # the one Copilot model id: install.ps1 saves it as the CLI's default
│   ├── agents/codex/               # versioned Codex model policy data — agents/{easy,normal,hard}.toml role bindings + model_catalog.json, read by codex_model_policy.py
│   ├── agents/pi/extensions/statusline.ts     # junction via hooks/agents/pi/extensions/ → ~/.pi/agent/extensions — custom Pi footer/statusline
│   ├── agents/pi/extensions/policy_hooks.ts   # same junction — bounded shared Python policies; native block/advisory adapter
│   ├── agents/pi/extensions/session_state.ts  # same junction — reports Pi lifecycle events into sessions-state.json
│   └── conversation/hub_client.py  # shared stdlib-urllib client for the local LLM hub (OpenAI-shape, fail-open)
├── skills/                         # junction → ~/.claude/skills, ~/.agents/skills (Codex+Pi), ~/.copilot/skills (Copilot) — GLOBAL tier: issue-* workflow, handoff-commit, upstream-sync, downstream-sync, codebase-audit, design-sync, design-review, perf-review, restart-webapp, retro, screen, _lib/, …
├── .claude/skills/                 # project-scoped — FLEET-ONLY tier, loads only in fleet-config: audit-fleet, chief, design-sweep, perf-sweep, cleanup-fleet, cleanup-fleet-all, context-audit, context-purge, config-map, fleet-10x, fleet-health, handover-distill, insights-weekly, inspiration-scan, learning-log, memory-review, prompt-audit, retro-fleet, sota-watch, system-map, weekly-burst
├── .claude/workflows/              # Workflow-tool scripts (no Bash/filesystem access) — cleanup-fleet-all.js
├── architecture/                   # fleet architecture + config maps: fleet.data.js / config.data.js (source of truth), rendered system-map.png / config-map.png / *.mmd, ARCHITECTURE.md
├── docs/                           # durable topic references, one file per topic (+ architecture.mmd, this repo's own internal diagram) — enumerating them here only goes stale; see the directory
├── tests/run_acceptance.py         # drives each hook with a sample stdin payload
├── tests/run_weekly_units.py       # the burn, load and wall-clock units the gate leaves out, run weekly by `/weekly-burst`
├── .ratchets/                      # one baseline per ratchet, `<name>.json`: the debt each gate burns down to zero — index: docs/ratchets.md
├── scripts/                        # the ratchet scripts and their helpers, vendored byte-for-byte from project-scaffolding (`.fleet.toml` [vendored]) and run by `tests/run_acceptance.py`, each against its `.ratchets/<name>.json` — index: docs/ratchets.md
│   ├── test_value_ratchet.py  # vendored from project-scaffolding: new-test-value, spawn-budget, flake-ledger and the weekly hermetic rule over the unit ledger
│   ├── test_value/test_value_mutants.py  # vendored from project-scaffolding: the sole-kill mutant step `test_value_ratchet.py` loads
│   ├── tray/tray_lifecycle.ps1     # this repo's own: junctioned via scripts/tray/ → ~/.claude/tray — the master copy; where fleet-config is installed every sister tray.bat calls this file by path, else its vendored copy from project-scaffolding
│   ├── fleet_move/                 # this repo's own: the fleet-root move to another volume behind a junction — cutover.ps1 / postcheck.ps1 / rollback.ps1 + stdlib helpers, including `copy_claude_history.py` which joins pre-move `E--` Claude history folders into their `C--` twins (docs/fleet-root-move.md)
│   └── shell/claude-otel-project.ps1  # this repo's own (not vendored): dot-sourced from $PROFILE — wraps `claude` to auto-tag OTEL_RESOURCE_ATTRIBUTES with the repo name (docs/otel-project-attribution.md)
├── tests/_lib/cpu_burn.py          # red-under-load proofs: burners + command under proof at below-normal priority, so a burn can't starve scheduled jobs; holds the box load lock exclusively so it never overlaps a gate (`skills/_lib/box_lock.py`, shared by the acceptance run)
├── requirements.txt                # dev tools only (`ruff`, pinned) — the runtime stays stdlib-only; the ratchet stage needs ruff in the venv
├── settings.template.json          # the `hooks` block to merge into your ~/.claude/settings.json (Claude)
└── codex-hooks.json                # exposed as ~/.codex/hooks.json (symlink) — Codex hook wiring (direct Python commands)
```

The live `~/.claude/settings.json` is **not** in this repo — it carries machine-local permissions and secrets. Only `settings.template.json` ships, showing the `hooks` block to copy in.

## Install

Windows + PowerShell 7+ (or 5.1):

```powershell
git clone https://github.com/ferraroroberto/fleet-config.git
cd fleet-config
.\install.ps1
```

`install.ps1` creates junctions for the directory entries and symlinks for the
single-file entries; the full link table, the one-UAC-prompt caveat, and the
recipes for migrating an agent home that already holds real files are in
[`docs/install.md`](docs/install.md). The per-agent capability matrix — what
each agent supports, what is wired, and where a class is a deliberate non-goal
— is in [`docs/cross-agent-parity.md`](docs/cross-agent-parity.md).

To add the supported context, model, location, branch, five-hour-limit, and weekly-limit items to the native Codex terminal footer, run `.\install.ps1 -ConfigureCodexStatusline` from the primary checkout. This opt-in merge preserves existing footer items, their order, comments, `terminal_title`, and unrelated settings; see [`docs/install.md`](docs/install.md#codex-terminal-footer-opt-in).

To turn on the Grok Build status line, run `.\install.ps1 -ConfigureGrokStatusline` from the primary checkout. It adds a command-type `[ui.status_line]` to `~/.grok/config.toml` only when none is set; see [`docs/install.md`](docs/install.md#grok-status-line-opt-in).

To apply the versioned Codex model policy, run `.\install.ps1 -ConfigureCodexModelPolicy` from the primary checkout. It defaults new threads to Sol, filters the native picker to Luna, Terra, Sol, and Astra, and installs the unbudgeted `easy` (Luna/xhigh), `normal` (Terra/high), and `hard` (Sol/high) native roles; see [`docs/install.md`](docs/install.md#codex-model-policy-opt-in). Context capacity is controlled by the native model, not this policy.

To pin local native conversation persistence for both agents, run `.\install.ps1 -ConfigureSessionRetention`. It sets Claude Code's `cleanupPeriodDays` to 3650 (ten years), removes the prompt-history opt-out if present, sets Codex `history.persistence = "save-all"`, and removes `history.max_bytes`; unrelated settings and machine-local secrets are retained. See [`docs/install.md`](docs/install.md#session-retention-opt-in).

Edits on either side are visible on the other instantly — no copy step, no sync ritual. The installer is idempotent:
- existing link pointing at the repo → no-op
- existing real file/directory → refuses and prints a one-line "rename it, then re-run"

After `install.ps1`, merge the `hooks`, `env`, and root-level `cleanupPeriodDays`/`feedbackSurveyRate`/`attribution` blocks from `settings.template.json` into your `~/.claude/settings.json` and ensure `statusLine.command` runs `~/.claude/statusline-command.ps1`. Restart Claude Code to pick up the new hooks. The `env` block sets `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=70`, which fires auto-compaction at 70% of the active context window (700k on the 1M Opus window); the statusline shows the **used** context % color-coded green/yellow/red as you approach that line. `DISABLE_ERROR_REPORTING` opts out of Anthropic-side error reporting (unrelated to the separate `CLAUDE_CODE_ENABLE_TELEMETRY`/OTel-export env vars, which stay on to feed `local-llm-hub`); `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` is **deliberately not set** — despite the name it also disables the feature-flag check Remote Control depends on, silently breaking mobile/web session pairing with no error anywhere. `cleanupPeriodDays: 3650` keeps local session data for ten years instead of the 30-day default; `feedbackSurveyRate: 0` suppresses the session-quality survey; `attribution: {commit: "", pr: ""}` stops Claude Code auto-appending its own commit/PR trailer (`hooks/pre_commit_no_ai_trailer.py` remains the hard backstop against a trailer showing up any other way).

**Adding a new hook: wire it live only after the merge.** `~/.claude/hooks` is a junction to the primary checkout, so a hook added on a branch has no module there until the change is on `main` and the primary has pulled it. Wiring the live `settings.json` early makes `run-hook.ps1` print `Hook module not found` on every session start fleet-wide until the merge lands. So the order is: add the module and its `settings.template.json` entry on the branch → merge → pull the primary → copy the entry into the live `settings.json`. While the branch is open, the `settings_sync` acceptance check reports the hook as `PEND` (counted in Skipped, not in Total or Failed) because its module is not in `~/.claude/hooks` yet. Once the module is live, a hook the template wires but the live file doesn't is a hard `FAIL` again.

For interstitial-free browser inspection, add `FLEET_BROWSER_HOST` to the live `env` block with this machine's Tailscale hostname only (for example `<pc>.<tailnet>.ts.net`, with no scheme or port). Normal Chrome combines it with each app's `webapp_port`; agent-owned screenshot tools use the loopback target and their narrowly-scoped certificate bypass instead. The real hostname stays out of this public repository.

### Python interpreter — this repo's own `.venv`

Every hook, skill helper, test, and doc example in this repo invokes Python by the **absolute path to this repo's project `.venv`** — `E:/automation/fleet-config/.venv/Scripts/python.exe`. Absolute because these files run from *any* repo's cwd (the hooks/skills are junctioned into every agent's home), so an absolute interpreter path resolves identically regardless of caller; a project-owned `.venv` is preferred over depending on a specific machine-wide Python install path. The runtime is **stdlib-only** — no third-party dependencies for the hooks or skills. `ruff` is a *dev tool*, pinned in `requirements.txt`, because the acceptance run's static-analysis ratchet (`scripts/static_ratchet.py`) calls it; that stage also needs Node (`npx`, which fetches the pinned `jscpd` on first use). A missing detector fails the gate as NOT CONFIRMED rather than passing:

```powershell
py -m venv .venv     # any Python >=3.12; run once from the repo root
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt   # ruff, for the ratchet stage
```

Codex safety hooks treat the `Bash` tool label as an unknown execution shell and apply both PowerShell and Bash safety checks. Refusals state that uncertainty; the trusted `~/.codex/hooks/` invocation path identifies the harness without consulting inherited launcher variables. See [the shell contract](docs/adding-a-coding-harness.md#step-3--hooks-and-the-payload-contract).

The live agent wiring picks the venv up automatically, no manual path edit required: Claude Code's hooks route through the junctioned `hooks/run-hook.ps1`, which prefers the venv (falling back to a system Python only if it is absent), and Codex's `~/.codex/hooks.json` is a symlink to this repo's `codex-hooks.json`. Verify anytime with the gate in `CLAUDE.md` (`& .\.venv\Scripts\python.exe skills/_lib/gate_evidence.py run --label gate -- E:/automation/fleet-config/.venv/Scripts/python.exe tests/run_acceptance.py`).

Telegram hook delivery resolves `TELEGRAM_BOT_TOKEN` from the process environment, the gitignored root `.env` (shape in `.env.example`), or Claude settings, in that order. Put `FLEET_BOARD_URL` in that same ignored `.env` so Codex alerts can include the phone-reachable Board link. Destination chats remain project-aware entries in `hooks/projects.toml`.

## Uninstall

```powershell
.\uninstall.ps1
```

Removes the junctions/symlinks the installer created (recorded in `~/.claude/.fleet-config-installed.json`) and its registered project discovery links, plus the OTel `$PROFILE` block, the agy plugins (`agy plugin uninstall <name>` for each folder under `hooks/agents/agy/`), and `~/.copilot/hooks/fleet-context-filter.json`. Changed link targets and real directories are retained with a collision report. `uninstall.ps1 -ProjectRoot <checkout>` removes only that checkout's owned discovery links; use it before worktree teardown.

## Inspiration

- [garytan-stack](https://github.com/anthropics/skills) and similar community skills/hooks collections.
- Anthropic's [Claude Code hooks docs](https://docs.claude.com/en/docs/claude-code/hooks).

## License

MIT.
