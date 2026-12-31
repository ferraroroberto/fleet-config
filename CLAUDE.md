# Project Instructions

Versioned home for user-scope coding-agent configuration. After `install.ps1`, `hooks/` is visible at `~/.claude/hooks/` (and vice-versa) via a Windows junction. This repo's own `global-CLAUDE.md` supplies the global instructions and applies here in full; below is only what's repo-specific.

## Repo-specific conventions

- **Hooks are user-scope, fleet-wide.** Never tune a hook to one project's quirk — put the quirk in `hooks/projects.toml` (project keys detected by `cwd` prefix) and keep the hook code generic.
- **Hooks are wired into `~/.claude/settings.json` via the shared `run-hook.ps1` shim**, which dispatches to the named Python module through this repo's own project `.venv`, falling back to a system Python if the venv is ever absent (fleet-config#350). The shim path uses **forward slashes** — `C:/Users/rober/.claude/hooks/run-hook.ps1`. Never write backslashes into a `settings.json` command string. **Named exception:** the template's `Bash`/`PowerShell` `PreToolUse` entries call the venv Python straight at `hook_dispatch.py` (fleet-config#1287), skipping the shim and its venv-missing fallback on purpose — one Python process answering for every hook on that matcher beats a `run-hook.ps1` start per hook (fleet-config#1274). Accepted trade-off: if `.venv` is ever absent, the secret-scan, no-AI-trailer, safe-kill and venv-discipline guards on those two matchers fail open together, with no system-Python fallback.
- **Always the absolute Windows PowerShell 5.1 path** in `settings.json` commands: `C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe`.
- **Hooks refuse through `_lib.block()`** (Claude: exit 2 + stderr; confirmed Codex `PreToolUse`: structured deny + exit 0; Pi: versioned decision consumed by `policy_hooks.ts`; agy: exit 0 + a stdout `decision`, because agy fails open on any non-zero exit); non-blocking hooks exit 0 with a single short nudge. Never hand-roll either — `_lib.block()` and `_lib.warn()` own the wire format, which is per-event and per-harness: plain exit-0 stdout only reaches the model on `SessionStart`/`UserPromptSubmit`/`UserPromptExpansion`. Claude `PreToolUse` uses `systemMessage`; Codex `PreToolUse` and `PostToolUse` use `hookSpecificOutput.additionalContext`; other Claude `PostToolUse`-class events use the event's supported additional-context field (fleet-config#681, #745). A nudge printed to a channel the model never reads is a guard that only reports — worse than no guard.
- **Hooks read stdin as JSON** via `_lib.read_stdin_json()`; PowerShell shims read stdin as UTF-8 and pipe it on UTF-8-encoded straight to the Python module (`run-hook.ps1`; fleet-config#912).
- **Foreign-harness payloads are translated in exactly one place** — `_lib.normalize_payload()`, called from `read_stdin_json()` (fleet-config#491). A hook must never learn a second harness's key names, event vocabulary, or tool ids; a harness sending something new means extending the maps there. Claude-shaped payloads are returned as the *same object*, asserted by `tests/unit/payload_normalization/test_payload_normalization.py`, because `hooks/` is junctioned live into `~/.claude/hooks` — a merge is fleet-wide against running sessions the moment it lands. Likewise `_lib.block()` owns the per-harness refusal dialect listed above, plus Grok — which additionally needs a `deny` decision on stdout, because it reports our 2 as 1 and fails **open** on anything else. Verify a real refusal live in the target harness. Procedure: `docs/agents/adding-a-coding-harness.md`.
- **Every `subprocess` spawn passes `creationflags=NO_WINDOW`** — `_lib.NO_WINDOW` in `hooks/`, `from no_window import NO_WINDOW` in `skills/_lib/` and `.claude/skills/*` (fleet-config#412). Never re-inline the `sys.platform == "win32"` ternary; this repo's scheduled skills are the convention's console-less parent. Repo-root modules import it from `skills/_lib/no_window.py`. The acceptance run fails a spawn without the flag, or a second definition of it; `tests/` is exempt (fleet-config#930).
- **Every `git` call goes through `run_git`** — `_lib.run_git` in `hooks/`, `git_run.run_git` (text) / `git_run.run_git_bytes` (byte-exact reads) in `skills/_lib/` and `.claude/skills/*` (fleet-config#677). Never hand-roll `subprocess.run(["git", …])`: the wrapper is where `git_env()`'s `GIT_OPTIONAL_LOCKS=0` lives — the fix for the stranded 0-byte `index.lock` (fleet-config#667) — and a raw spawn opts back out invisibly, still exiting 0 with the right answer. The acceptance run fails a literal `git` argv outside the two wrapper files.
- **Naming:** before naming anything, read the fleet glossary (`docs/fleet-glossary.md`) and this repo's `GLOSSARY.md`; the glossary ratchet fails a new use of a word either lists under _Avoid_.
- **Scheduled-skill launchers live *with* the skill:** `.claude/skills/<skill>/run-weekly.bat`, never at the repo root. Body is exactly `cd /d <working-dir>` then this repo's `.venv` Python invoking `skills/_lib/claude_progress.py "/<skill>" [flags] --permission-mode bypassPermissions` — the adapter owns `claude -p --output-format stream-json --verbose`, emits flushed human-readable milestones, and preserves Claude's exit code. Working dir is the repo that holds the skill (`cd /d E:\automation\fleet-config`); a launcher whose job needs no agent session calls its own script instead — the exceptions are listed in [docs/operations/scheduled-runners.md](docs/operations/scheduled-runners.md). `bypassPermissions` is required because a scheduled run has no human to answer prompts; add `--model`/`--effort` only when needed. Sister repos follow the same shape in their own tree (e.g. life-os `.claude/skills/_recap/run-weekly.bat`). The app-launcher Job's `script_path` points at this file; live `jobs.json` is machine-local, `jobs.sample.json` carries the committed example. `claude_progress.py` is the compatible facade over `scheduled_runner.py`; new explicitly authorized Codex callers use the supported flags in [docs/operations/scheduled-runners.md](docs/operations/scheduled-runners.md). Do not switch existing schedules as a side effect of adapter work.

## Gate ratchets

[docs/ratchets.md](docs/ratchets.md) is the index; keep its entry counts in step with the baselines. Read a ratchet's doc before changing what it measures or clearing a hit:

- `static`: `docs/ratchets/code/static-ratchet.md`
- `docs`: `docs/ratchets/writing/docs-ratchet.md`
- `structure`: `docs/ratchets/code/structure-ratchet.md`
- `comment`: `docs/ratchets/code/comment-ratchet.md`
- `instruction`: `docs/ratchets/writing/instruction-ratchet.md`
- `doc_refs`: `docs/ratchets/writing/doc-refs-ratchet.md`
- `dead_code`: `docs/ratchets/code/dead-code-ratchet.md`
- `conventions`: `docs/ratchets/code/conventions-ratchet.md`. `tests/**` is exempt from `no-window` only, never excluded whole.
- `test_value`: `docs/ratchets/testing/test-value-ratchet.md`. A new unit's baseline comes from `clone_baseline.py refresh --allow-additions` on the committed tree before any gate run, never a hand edit: a hand entry that goes red and is rewritten unchanged leaves one tree hash with a red and a green, an open flake that reds every lane's gate.
- `runtime_write`: `docs/ratchets/safety/runtime-write-ratchet.md`
- `request_budget`: `docs/ratchets/web/request-budget-ratchet.md`. A counted loop is declared in `[[request_budget.loops]]`, never baselined.
- `glossary`: `docs/ratchets/writing/glossary-ratchet.md`
- `personal_data`: `docs/ratchets/safety/personal-data-ratchet.md`
- `start_here`: `docs/ratchets/writing/start-here-ratchet.md`
- `security`: `docs/ratchets/safety/security-ratchet.md`. semgrep, pip-audit and gitleaks run from `PATH`, never this venv.
- `port_host`, `clean_tree`: the scaffold docs their rows in `docs/ratchets.md` link.

## Internal architecture

[`docs/architecture.mmd`](docs/architecture.mmd) is a hand-authored Mermaid diagram of this repo's internal structure (hooks/, the two skill tiers, `architecture/`, `tests/`). Update it in the **same PR** as any material structural change — same anti-staleness contract as a `.fleet.toml` `description`. Not auto-generated, not covered by `tests/run_acceptance.py`.

## Adding a new fleet project

A new repo under `E:/automation/` **always** gets a minimal entry ahead of the `[global]` block in both the tracked `hooks/projects.toml.example` and the machine-local, gitignored `hooks/projects.toml`, regenerate the maps and place it on the architecture map, all in the same PR, or the `fleet_membership` acceptance check fails (fleet-config#640). The steps are in [docs/standards/adding-a-fleet-project.md](docs/standards/adding-a-fleet-project.md).

## Verification

```powershell
# 1. Byte-compile every hook and shared skill helper (recursive — PowerShell does
#    not glob-expand arguments to a native exe, so `py_compile hooks/*.py` fails)
& E:/automation/fleet-config/.venv/Scripts/python.exe -m compileall -q hooks skills/_lib

# 2. Run the gate: the acceptance matrix (sample stdin payloads per hook + the helper
#    unit tests + every ratchet) through the evidence helper
& E:/automation/fleet-config/.venv/Scripts/python.exe skills/_lib/gate_evidence.py run --label gate -- E:/automation/fleet-config/.venv/Scripts/python.exe tests/run_acceptance.py
```

The helper, not the bare runner, is the gate: it is the only thing that writes the per-unit reports the test-value ratchet reads, so a bare `tests/run_acceptance.py` exits 3 at that stage (no report is not a pass), and it binds the result to the tree hash `/issue-finish` checks.

Invoke this repo's `.venv` interpreter by its absolute path (as above) — a bare `py`/`python` is not reliably on `PATH` here, so it silently fails wherever a skill or doc uses it (fleet-config#256). Create the venv once with `py -m venv .venv` (or any Python ≥3.12), then `pip install -r requirements.txt` for `ruff`; the runtime is stdlib-only, ruff is a dev tool, and the acceptance run's ratchet stage also needs Node (`npx`). Don't claim a hook works without driving it through the gate command above.

## Git

Global git discipline applies. Repo nuance: the very first hook here blocks AI attribution trailers, so you'd trip your own wire.

---

See `README.md` for install and layout; the reference catalogues live in `docs/` — `docs/agents/hooks.md` (Tier 1 hooks), `docs/agents/skills.md` (both skill tiers + the `_lib/` primitives), `docs/agents/cross-agent-parity.md` (the per-agent matrix).
