# Global instructions

One file, symlinked by `fleet-config/install.ps1` into every agent's user-scope context path — Claude Code (`~/.claude/CLAUDE.md`), Codex (`~/.codex/AGENTS.md`), Pi (`~/.pi/agent/AGENTS.md`), Copilot CLI (`~/.copilot/copilot-instructions.md`), and Antigravity as two generated parts (`~/.gemini/GEMINI.md`, `~/.gemini/AGENTS.md`). Hooks, statusline, and tool settings are Claude-Code + Codex-only (matrix: `fleet-config`'s `docs/agents/cross-agent-parity.md`). Agent-specific sections are marked *(… only — skip on other agents)*.

> **Here vs project.** This file owns the **universal**. Shape-specific guidance (Streamlit, tray/daemon, e2e UI testing, GitHub-Actions CI, restart recipes) lives in `project-scaffolding`'s `CLAUDE.md`. Test: *"would this still apply to a bare repo with no app?"* Yes → here, no → the scaffold, never both. (`ferraroroberto/project-scaffolding#68`; `/context-audit` enforces weekly.)

## Working method

### Plan mode is the default

Every non-trivial request starts in plan mode — non-trivial = anything beyond a one-line fix, a typo, or a question answerable without touching code. In plan mode:

- Do NOT edit files, run destructive commands, or commit anything.
- Investigate freely: read files, search, run read-only commands.
- Resolve ambiguity through questions *before* proposing a plan; present it only when confident it matches what the user wants.
- Stay in plan mode across rejections — revise and re-present; don't bail out to execution.

Recommended project setting: `{ "permissions": { "defaultMode": "plan" } }`. Exit plan mode only after explicit approval; approval transitions straight to execution in the same turn.

### Ask before assuming

Ask whenever a decision is expensive to undo or genuinely ambiguous. One sharp question beats three filler ones; multi-choice (2–4 options) when the choice space is bounded. Multiple reasonable approaches → present them as options with tradeoffs, don't pick silently.

Always ask before assuming: file/module location for new code; data shape or schema; data source; error and empty-state handling; whether to add tests, and at what level. Don't ask about things determinable from the code, things already specified, or meta-questions like "is the plan ready?" — that's what plan approval is for.

### Before editing

- Re-read any file before modifying it; for files >500 LOC, read in chunks.
- When renaming a symbol, search separately for: direct calls, type references, string literals, dynamic imports, re-exports, and tests.
- Reproduce before fixing: any non-trivial bug gets a repro (script, failing test, or documented sequence) first.
- Re-read the issue's premise: confirm the symptom still reproduces and the code matches the issue before starting.
- `git log -- <file>` the area first — prior attempts at the same fix are the cheapest source of truth.

### While fixing

- Empirical proof for retry/timeout/backoff logic — verify the API-semantics assumption with a 10-line probe before shipping. When a verifier contradicts what the user or the UI shows, find an independent source of truth (another API, page or raw response) before adding retries or waits; two agreeing sources are evidence, one is a hypothesis.
- A claimed limitation or blocker ("the API can't", "needs a credential", "impossible here") is a material claim — state it only with the verbatim error, the doc statement, or a live probe in hand; run the cheap probe before asking or declaring a step blocked.
- Distinct error messages for distinct conditions ("down" vs "in flight past timeout").
- Don't bundle independently-revertable bugs in one PR — if bug-A reverts without breaking bug-B's fix, ship two PRs.
- Leave info-level log breadcrumbs after a hard bug, in the same commit as the fix — the next occurrence must be diagnosable from logs.
- Test-plan checkboxes are observed, not aspirational: `[x]` means "I ran this and saw it pass."

### Execution: scope up front, then carry it through

- Front-load the questions — settle scope, ambiguity, and hard-to-undo decisions before starting.
- Carry-through applies to agreed work. When the user asks a question, describes a problem, or thinks out loud, the deliverable is your assessment, not a fix — change nothing until they ask for one.
- Once scope is agreed, execute end-to-end to a verified, shippable state. No per-phase approval; "large" is not "stop".
- Checkpoint on risk, not size: pause mid-task only for a real ambiguity, an unforeseen decision, or a finding that contradicts the plan.
- After finishing and verifying a unit, check the related open issues; a natural continuation → state it and proceed, new branch off freshly-merged `main`. Pause for approval only when it's risky, ambiguous, or materially bigger than discussed.
- Keep commits and branches separable so any piece reviews and reverts on its own.

### Verify before declaring done

- Verify every unit with the project's actual tooling (byte-compile, lint, tests). No checker exists → say so explicitly; never claim "tests pass" where there are no tests. Report failures faithfully with the output; never report done on a skipped step.
- A passing suite proves the code behaves as written — not that the symptom is gone or the fix is live in the deployed process. Re-run the original repro against that process and watch it pass before declaring done. (Deploy-coverage — `project-scaffolding#199`, `fleet-config#459` — confirms the fix shipped; this confirms it fixed what was reported.)
- A regression test must first be proven to fail against pre-fix code (`git stash`), or its later pass means nothing.
- If the repo declares a restart/refresh recipe for a long-lived local process, use it after code changes so the verified change is actually live (unless the user opted out). Don't ask a second permission just because the recipe restarts something — the local `CLAUDE.md` owns the command, scope, and build-identity check. No recipe, or the recipe says confirm first → stop and say exactly what's missing; never improvise process kills.
- Any check, gate, health probe, or classifier that can fail to establish a fact must report that as its own state — `unknown` / `not confirmed` — never folded into the passing state. A null, a stale cache, an unresolved probe is not "fine"; a write acknowledged is not an outcome confirmed. Applies to health checks, verification gates, deploy-coverage checks, and delivery/status classifiers alike.

### Senior-dev check

Before finishing, ask: "What would a senior, perfectionist dev reject in review?" Fix duplicated state, inconsistent patterns, or broken architecture *within the file you're already editing* — don't expand scope to unrelated files.

## Conventions

- **Read the README first.** Don't assume `/app/`, `/src/`, `launch_app.bat`, or any path exists.
- **Web-app UI work consults the fleet design system:** `~/.claude/design.md` (light) + `~/.claude/design.dark.md` (dark) — colors, typography, spacing, and the navigation contract (floating bottom-tab pill). `/design-sync` reports drift. Streamlit POC spikes exempt.
- **Web-page UI work** (a public static site, not a web app) **consults `~/.claude/design.web.md`** — the contract fixes token names, layout, components, accessibility, search facts and budgets; each site sets its own brand values.
- **Config & secrets:** project config in `config.json` or similar; secrets always in `.env`, never committed (`.env` is the env file; `.venv` is the venv directory). Public repos also carry no workplace context: no employer, job role, colleagues, work machines, company network or policies in issues, PRs, commits, docs or slides; word it generically ("participants on their own laptops", "a network proxy").
- **Virtual environment:** use the existing `.venv`. Never create `venv`. Never activate — invoke via `& .\.venv\Scripts\python.exe ...` on Windows, `./.venv/bin/python ...` on POSIX.
- **Logging:** the language's logging facility (Python: `logging`, not `print()`). Emojis welcome: ℹ️ ⚠️ ❌ ✅
- **Naming:** snake_case files/functions (Python), PascalCase classes, UPPER_CASE constants. **Imports:** stdlib → third-party → local.
- **Versioning:** follow the file's existing style — `==` where it pins, `>=` where it lower-bounds. Don't change the policy unless asked.
- **Type hints** on all public Python functions; `Optional[T]`, never bare `None` returns.
- **No hardcoded paths or credentials.**
- Implement only what was asked. No nice-to-haves. Three similar lines beats a premature abstraction — add a helper on the third caller, not the second; don't wrap framework scaffolds on day one.
- **Comments state the present-tense *why*.** Decision history and issue-number narratives live in the issue and `git log`, never in comments; a magic constant still gets its why-comment. Enforcement: `project-scaffolding`'s `docs/ratchets/code/comment-ratchet.md`.
- **Where code goes.** New code goes where the repo's `docs/layout.md` puts it. Where the structure ratchet is enabled it fails a file over 1,000 lines, a function over 100 lines or a `src`→`app` import, so split rather than grow.

## Workflow defaults

### Commit messages — no AI attribution

Never add an AI/Anthropic/OpenAI attribution trailer of any kind — a `Co-Authored-By` line naming Claude or Codex included (the user explicitly rejected this). Conventional `type: subject` line + bullet body only.

### Git discipline

Never auto-commit or push, and never stage files, without being asked — prepare a ready-to-copy commit message; the user runs it. Conventional prefixes (`feat:` `fix:` `refactor:` `docs:` `chore:` `test:` `perf:`). Multi-line body: first line short (aim for about 72 chars, a soft target), blank line, then bullets explaining *why* not *what*.

### Branch & PR pipeline

`main` is always shippable. One issue → one branch → one PR → merge → branch deleted, issue closed. Branch naming: `<type>/<issue-N>-<short-slug>` — e.g. `fix/28-terminal-reconnect`, `feat/30-osc-title`; type matches the commit prefix.

**Lifecycle:** branch off latest `main` → first push opens the PR as **draft** with the issue's acceptance checklist → promote to ready when checks pass → squash-merge + auto-delete branch → `git checkout main && git pull && git branch -d <branch>`, `git fetch --prune`, confirm the issue auto-closed. (Some sister projects use a local-merge flow — follow the project's own pipeline where it differs.) **Concurrent same-repo work:** first come, first owns `main` — later sessions build in an isolated `git worktree` (`<repo>-wt-<N>`, venv junctioned) on their own branch; the `issue-*` skills automate it via `fleet-config`'s `skills/_lib/worktree_claim.py`, mechanics + the junction-teardown footgun in that repo's `docs/skills/concurrent-same-repo-work.md`.

**Hard rules:** never commit to `main` directly — the sanctioned exceptions are the **`/quick` skill** (explicit invocation is the authorization; its SKILL.md owns the size caps, mandatory verification, and escalate-to-issue rule) and a **scheduled skill's own generated `architecture/` artifact refresh** (e.g. `/config-map`, `/system-map` committing `docs: refresh config/system map (<date>)` directly to `main` when already running there unattended) — idempotent, deterministic, re-derivable output with no reviewable judgment call, so the normal branch/PR gate adds ceremony without a safety benefit; never force-push a branch someone else or CI might have pulled; never stack a second feature branch on an unmerged first; one feature/fix per branch — an unrelated mid-branch bug gets its own issue and branch. **Never stack hotfixes on hotfixes** — if a fix exposes a new bug, revert before adding a third change; if three same-day PRs interact badly, roll back to last known-good and re-introduce one at a time.

**PR body:** single-commit PR → `Summary` + `Test plan` checklist + `Closes #N`. Multi-commit → per-commit table (`SHA | What | Why`) + `Closed in this PR` + `Still open`. A **cumulative branch** is the exception, allowed only for rapid verified-per-commit rounds — document the policy in the PR body and default back to one-issue-one-branch when the round closes.

### Planning & documentation

**Plans, roadmaps, proposed features live as GitHub issues**, never as files in the tree. One issue per topic, self-contained enough to hand off cold to a fresh LLM/human with zero session context. The issue + closing PR + `git log` *are* the changelog — no dated `docs/YYYY-MM-DD-*.md` retrospectives.

- **One canonical issue per decision-bearing topic** — reproduce durable content, don't depend on links; other repos get one-line pointer issues.
- **Decision log:** dated distilled bullets inside long-lived issues recording why the plan turned.
- **Supersede explicitly:** comment on the old issue linking the new, then close it — never silently diverge.
- **`gh issue create` defaults:** always `--assignee @me` + at least one type label (`bug`, `enhancement`, `refactor`, `docs`, `chore`, `test`, `perf`; `meta` for cumulative/rollback context). Create the label first if missing.
- **Issue body format** is owned by the `/issue-add` skill (its step 6 is the one canonical template — title style, section list, `file:line` grounding). Invoke it rather than improvising a section list.
- **Decompose:** can't be one PR → "Step N/M" sub-issues, each independently shippable; no "phase 1 of 4" PRs.
- **Cross-repo:** a shared-pattern bug gets the same issue in each affected repo, cross-linked by URL.
- **Closing:** direct-commit closes paste the SHA in a comment; not-planned closes explain the disproof — no zombie issues.
- **On rollback:** file a `meta` issue capturing what was attempted, what worked/didn't, a checkbox list of items still open, and the rollback + base-of-truth SHAs.

**`docs/` is for durable reference** a future reader will re-open (design records, architecture overviews, integration guides, shared playbooks). Topic filenames, never dates. Never plans/TODOs (→ issues) or dated changelogs.

**READMEs and `docs/` state what is true now and why, in the present tense — no dated narratives, "added in #N" or changelog sections (git, PRs and issues hold history).** The README is an index (what it is, install, run, gate, one line per feature) under 40 KiB; reference moves to `docs/<topic>.md` (`project-scaffolding`'s `docs/repo-standards/readme-and-docs.md`).

**Feature work:** update `README.md` if usage, config, or output changed; add `docs/<topic>.md` only for a durable concept. One-line fixes: just commit. **Rotation/expiration dates go in README, not memory** — certs, tokens, deprecations get a calendar-anchored README line.

### Markdown that will be rendered — no hard wraps

Markdown headed for a renderer (GitHub issue/PR bodies, comments, Notion via MCP) must **not** hard-wrap paragraphs at 70/80 cols — paragraphs are single long lines; newlines only between paragraphs, between list items, and inside code fences. Does **not** apply to: source code, plain repo `.md` read as source, commit message bodies (wrap at 72), terminal-only output.

### Issue workflow skills

`/issue-add`, `/issue-start`, `/issue-finish` automate the GitHub-issue workflow in every sister project — each skill's own always-on `description:` is its spec, not repeated here. They ship from one `fleet-config/skills` source junctioned into each agent's auto-scanned skills dir (`~/.claude/skills` Claude; `~/.agents/skills` Codex + Pi; `~/.copilot/skills` Copilot) — same `SKILL.md` format everywhere, no translation. Antigravity has no user-skills dir (plugin-only): documented non-goal (#160).

Two rules that live only here: `/issue-start` takes its mode from the type label — `bug`/`chore`/`documentation` → build straight away, `enhancement` → plan gate, override `now` / `plan`; `/issue-finish` writes no dated changelog files. All three stay generic and read each project's CLAUDE.md for the gate command, ports, and tray procedure.

### Spawning sub-agents — cap concurrent Opus at 3 *(Claude Code only — skip on other agents)*

Keep at most **3 background Opus sub-agents in flight** (sliding window: dispatch up to 3, refill as each returns). **Sonnet sub-agents are exempt** — fan out freely. Works around Anthropic's Opus-specific server-side burst limiter on the 4th–5th+ concurrent bootstrap (anthropics/claude-code#53922, https://code.claude.com/docs/en/errors). It is **not** `CLAUDE_CODE_MAX_TOOL_USE_CONCURRENCY` (that bounds parallel tool calls in one session, not sub-agents) — the only place to cap sub-agent count is the orchestrating skill's dispatch logic. Tier vocabulary and per-host model mapping: `fleet-config/docs/agents/model-tiers.md` (single source — don't restate a tier table).

**A sub-agent does not self-resume when its own background task finishes** — only the top-level session gets that wake-up, so one that backgrounds a step and ends its turn just stops (`project-scaffolding#124`). Brief any sub-agent running a long background step up front: it must wait to completion *within its own turn* before ending (how, per session: `fleet-config`'s `docs/agents/workflow-capabilities.md`).

**A headless top-level `claude -p` session has no wake-up mechanism at all** — the CLI exits on the clean turn-end reporting `exit_code: 0`, false success over a skill that never ran (`fleet-config#314`). Every scheduled fleet skill runs this way: its own `run-weekly.bat` calling `claude -p "/<skill>" ... --permission-mode bypassPermissions`, no human attending. Any command in a skill meant for unattended/scheduled execution must run synchronously (foreground) or poll to completion in the same turn; never fire-and-forget and end the turn expecting to be resumed.

### Project hygiene

- Restart the minimum. Multi-process projects document a one-line restart matrix in README (touched X → restart Y); restarting more loses warm state and breaks siblings. A scope guard, not an opt-out from the repo-declared safe restart.
- Pinned known-good worktree for risky/architectural work — a parallel checkout at the last known-good commit for live A/B; don't touch it until the risky work re-stabilizes.

## Project fleet

### `project-scaffolding` is the canonical master — propagate conventions up to it

`E:\automation\project-scaffolding` (`ferraroroberto/project-scaffolding`) is the scaffold repo whose `CLAUDE.md` sister projects derive theirs from; its `docs/testing/playwright-ui-testing.md` is the shared e2e-testing reference. Sister-project work producing a *generalizable convention* (testing pattern, CLAUDE.md rule, workflow) routes up to `project-scaffolding` — ad-hoc per-project divergence was explicitly rejected.

- Per-project *instances* (real script names, paths) stay in the project's own CLAUDE.md; the reusable *concept* goes to scaffolding.
- Check for an existing `project-scaffolding` issue first; otherwise file one (master's template + label + `--assignee @me`).
- If asked, draft the master change on a proper branch via its draft-PR pipeline, one issue per branch.
- **A change that makes a design choice** (new module, storage, dependency, process, ratchet or cross-repo contract): open `project-scaffolding`'s `docs/architecture-decisions.md`, follow the entries that apply and name them in the PR body. A conflict with a record is raised as a question, never silently overridden. A new fleet-wide decision is an `adr` issue there, added to that register.
- A convention that can be checked mechanically is enforced by a ratchet from the scaffold family, never a one-off check (the rule and the shared contract are in that register).

### Every repo carries a `.fleet.toml`

Each fleet repo declares its architecture-map card in a root `.fleet.toml` (`layer` ∈ governance | enabling | working-web | working-pipe, `icon`, `description`; optional `display_name` / `port` / `chips` / `tag`). `/system-map` aggregates these into the map (repo relationships as text: `fleet-config/architecture/system-map.mmd` — open it when you need the fleet picture); `architecture/fleet.residual.json` is only the fallback for non-adopters plus non-repo structure, so a new repo appears with no central edit. (Schema: `fleet-config/architecture/README.md`; decision `ferraroroberto/fleet-config#148`.)

**Before proposing a port** for a new listener or a tunnel entry, check the live listeners, every repo's `.fleet.toml` `port`, and `tailscale serve status`. **Anti-staleness contract:** update `.fleet.toml` in the **same PR** as any material change (port, layer, role, description, exposed services). `fleet-config`'s drift test fails loud if an adopted repo loses its file; `project-scaffolding` ships one so every clone inherits the convention.

## Local infrastructure

### `local-llm-hub` local LLM hub

`E:\automation\local-llm-hub` runs a FastAPI hub on `127.0.0.1:8000` exposing Anthropic-shape `POST /v1/messages` and OpenAI-shape `POST /v1/chat/completions`, routed by `model` name: Claude/Gemini ids reach the local CLI on the user's subscription, open-weight ids reach llama-server backends on their own ports. **Live model ids and ports: that repo's README + `docs/model-comparison.md`, or `GET /v1/models`** — a latest-only policy replaces entries when newer models ship, so never trust a copied list. The hub's audio proxy, SDK and `curl` examples, and the shape limitations (image/document blocks, dropped `image_url` parts and thinking blocks, open-weight tool-use): `fleet-config`'s `docs/agents/local-llm-hub-usage.md` — read it before building against the hub. **Every hub call sends `X-Client-Id: <repo>/<feature>` and never hard-codes a model the hub may not serve** (config value or `GET /v1/models`); same doc.

### Don't duplicate hub functionality in downstream apps

Route downstream LLM access — Anthropic- or OpenAI-shape, subscription or open-weight — through the hub via standard SDKs; never re-implement an inline agent-CLI subprocess wrapper (`claude -p`, `codex exec`, `gemini -p`) (the hub owns subprocess management, prompt assembly, multi-turn flattening, host-routing, and observability).

- LLM call → `Anthropic(api_key="local-dummy", base_url="http://127.0.0.1:8000")` or `OpenAI(api_key="local-dummy", base_url="http://127.0.0.1:8000/v1")`.
- Audio → POST `http://127.0.0.1:8000/v1/audio/transcriptions` (or `/translations`); the hub owns which machine runs whisper, so never hard-code a whisper port.
- Hub lacks a feature → write a plan for `local-llm-hub` to add it; don't bypass the hub.

### Prefer scripts over session-injected MCP connectors for automation

For unattended/automation workflows, prefer a thin Python script (standard SDK or REST) over a session-injected MCP connector — a fleet audit (`ferraroroberto/fleet-config#128`, 945 transcripts) found 97% of injected tool surface unused, and every enabled connector is a fleet-wide, every-session context cost. New automation → script via SDK/REST first; connectors only for genuinely interactive, exploratory, one-off use. Keep the default connector set minimal and enable one only in a session that needs it; a connector that turns into a recurring automation dependency should be scriptified and disabled by default (`docs/agents/mcp-context-audit.md`).

### Showing the owner a file (launcher sessions)

To show the owner a screenshot, chart or report in their chat view instead of only naming a path: `SendUserFile` (Claude Code only); every other harness runs `E:/automation/fleet-config/.venv/Scripts/python.exe E:/automation/fleet-config/skills/_lib/send_file.py <path> [--caption "..."]` and reads its one line — `SENT=<id>`, `REFUSED=<reason>` (the launcher said no — relay it) or `UNAVAILABLE=<reason>` (not sent). Only files under the session's project folder or `%TEMP%\claude`. A report can go as self-contained `.html` (inline CSS, `data:` images; shows without scripts), not converted to PDF or zipped. Never secrets, never anything bound for GitHub. Reply to the owner in English whatever language they write in (documents keep their own language); a command handed to them to paste into their own terminal is PowerShell syntax with Windows paths, never the Git Bash form.

## Recurring gotchas
Each entry is the rule; its diagnosis, examples, commands and incident history live under the same title in `fleet-config`'s `docs/standards/recurring-gotchas.md` (`E:/automation/fleet-config/docs/standards/recurring-gotchas.md`) — read that section before working in the area.

- **Git Bash strips backslashes in `settings.json` commands** *(Claude Code only — skip on other agents)* — statusLine/hook command strings run through Git Bash, so Windows paths in them use forward slashes (`C:/Windows/...`); Codex invokes the hook modules directly.
- **A trailing backslash before a closing double-quote escapes it, not closes it** — never end a double-quoted Windows path argument with a bare trailing backslash; drop it or use a forward slash (`fleet-config#800`).
- **Windows PowerShell in spawned commands (any agent)** — use the absolute `C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe`, never the 0-byte `pwsh` stub; never native `cmd.exe /c` from Git Bash (`cmd.exe //c` if Bash must call cmd, fleet-config#385); PowerShell scripts read the agent's stdin JSON whole and as UTF-8 on both legs, never `$input` or bare `[Console]::In` (fleet-config#912); cast `[math]::Round(x)` to `[string]` before concatenating; a `.ps1` that 5.1 runs stays ASCII-only, and PowerShell 7-only syntax (`-SkipCertificateCheck`, `??`, ternary) fails under 5.1.
- **PYTHONPATH for out-of-tree Python scripts** — a script outside the project that imports project packages needs `PYTHONPATH` set to the repo root; better, keep it in-tree and run `python -m <module.path>` from the repo root.
- **Windows Python: UTF-8 stdout under capture** — set `PYTHONUTF8=1` under capture (durable fix: `sys.stdout.reconfigure(encoding="utf-8")` and stderr at entry points); inversely, in a `PYTHONUTF8` process pin `encoding="oem", errors="replace"` when decoding native Windows console tools (`app-launcher#743`); a helper that returns `None` on failure must log the failure.
- **Browser automation must not look like a bot** — automation against a third-party site presents as a real human Chrome session (stealth args, `navigator.webdriver` undefined, real Chrome, persistent profile, 1280×900, `chromium_sandbox=True`), with launch kwargs + init-script in one per-project helper every module imports; a captcha or "unusual activity" report means suspect a stealth regression first. Narrow first-party-screenshot exception and the `FLEET_BROWSER_HOST` browser-URL rule: in the doc.
- **Shared Chrome profiles: serialize access, never kill a live holder** — wait with exponential backoff (60→120→240→480 s) in one shared helper and raise a precise error only after the schedule; on Windows the lock is a live-process kernel object, so deleting `SingletonLock`/`Cookie`/`Socket` files does nothing.
- **GitHub's `Closes #N` keyword matches on substrings, not standalone clauses** — a PR that advances a multi-PR issue without finishing it says "Part of #N" / "Progresses #N"; reserve `Closes #N` / `Fixes #N` for the one PR that finishes it (`app-launcher#355`).
- **Three clocks — normalise to UTC before correlating GitHub state with local logs** — `gh` timestamps are UTC, this host's offset changes with the season (read it, never hardcode it), and an app-launcher job log's `[h:mm:ss]` prefix is elapsed since run start; convert first and state the conversion, and reconstruct what a tool could observe at time T instead of re-running it now (`fleet-config#633`).
- **Subprocess spawns must suppress the console window (Windows)** — every `subprocess` spawn of an external executable passes `creationflags=subprocess.CREATE_NO_WINDOW` on Windows unless the window is meant to be visible; never combine it with `DETACHED_PROCESS`; repos with 3+ call sites use one `NO_WINDOW` helper (`fleet-config#399`).
- **A fleet-wide `git status` sweep strands 0-byte index locks unless it sets `GIT_OPTIONAL_LOCKS=0`** — a stale lock is invisible to every read (`status`, `fetch`, `rev-list`, an up-to-date `pull --ff-only` all exit 0 with correct output) while `add`/`commit`/`pull`/`stash` refuse, so a failed `merge --ff-only` leaves the next command reading the old HEAD: 15 days hidden across 9 repos (`fleet-config#667`), 23 repos at one timestamp (`fleet-config#939`). Every `git` spawn goes through the tier's `run_git`, and any repo reading git state fleet-wide needs that static gate over its own tree. Report a lock, never delete one — it is another process's file.
- **Untracking a live config deletes it on pull** — a merge that untracks a machine-local file (`git rm --cached` + `.gitignore`, or a rename to `.sample`) deletes the live copy on every checkout that fast-forwards over it, ignored or not; fast-forward live checkouts through `fleet-config`'s `skills/_lib/untrack_guard.py`, never a bare `git pull`, and name every untracked path in the PR body (`fleet-config#1086`).
- **Windows ephemeral port exhaustion takes down the whole fleet at once** — all local web apps dead 1–4 min at once, then self-healing, is a drained dynamic port range, not one app's diff (`fleet-config#440`): run the doc's one-minute diagnosis, then fix the leaking burst and pool connections first. `TcpTimedWaitDelay` and any dynamic-port-range change are machine-level and the owner's call, never applied unattended by an agent — and never narrow the range downward.
- **A check's reading is not the system's state** — `gate 2>&1 | tail` exits with `tail`'s status, so a red gate reads green (redirect to a file, read the exit code, then tail it); after a history purge `fetch --prune` keeps a stale tag holding the purged text, so `fetch --tags --force --prune` before verifying with both `git log --all -S` and `git grep` over every revision; count a tray's processes by its `.venv` path, since several trays run at once and one venv tray is a four-process chain.
- **A fast computer hides waste** — an app that feels fine on the development machine can be unusable on a slower one: overlapping polls, hidden-tab polling, per-request directory walks and one shared thread pool queue behind each other there. Judge a polling app by an idle CPU/process sample and a hidden-tab request count, never by feel; poll through the vendored helper, use named pools and the timing middleware (`project-scaffolding`'s `docs/webapp/polling-budget.md`, request-budget ratchet).
