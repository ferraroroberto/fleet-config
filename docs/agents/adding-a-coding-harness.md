# Adding a coding harness to the fleet

Onboarding a new CLI coding agent — Codex, Pi, Copilot, Grok, whatever is next —
has been rediscovered from scratch every time, by reading the previous one's
diff. This is that procedure written down: every touchpoint, in dependency
order, with the facts that must be **probed** rather than assumed and the
verification each leg actually needs.

Scope: the `fleet-config` half (context, skills, hooks, Board state, tiers) plus
the `app-launcher` half (launch, render, restart). Read it end to end before
starting — several later steps change what you'd do in the earlier ones.

## The rule that outranks the checklist

**Probe the CLI; do not port the last harness's assumptions.** Every harness so
far has broken at least one thing the previous one established, and the failures
are silent by nature — a hook that no-ops, a state row that never appears, a
guard that reports a block it did not perform. Two concrete examples from
onboarding Grok, both of which contradicted the brief that
commissioned the work:

- The issue specified a `~/.grok/rules/` link for the global instructions.
  Unnecessary — Grok's Claude-compat layer already loads `~/.claude/CLAUDE.md`
  (confirmed: 8,720 tokens, `compatibilityStatus: "enabled"`). Building it would
  have added a second, drifting copy of the fleet's most important file.
- The issue predicted the compat shim would write Board rows misattributed to
  Claude. It wrote *nothing* — the event-name mismatch made it inert. The real
  defect was elsewhere and worse: six of seven safety guards fired and silently
  allowed commands they block for Claude.

Neither would have been caught by reading docs, and neither matched the
hypothesis. Budget for a probing session before you budget for an
implementation one.

## Step 0 — Probe the harness and write down what you measured

Do this first, in a throwaway session, and record the answers. Every later step
depends on them. Most CLIs ship an introspection command (Grok:
`grok inspect --json`; use it, it beats guessing) and bundled docs on disk
(`~/.grok/docs/`) that are more current than anything published.

Establish, empirically:

| Question | Why it decides something | How to answer it |
|---|---|---|
| Where does it read **user-scope instructions**? | Whether `global-CLAUDE.md` needs a new link or already arrives | Introspection command; check whether it already reads `~/.claude/` |
| Which **skills directories** does it scan? | Whether `skills/` needs a new junction | Introspection; look for `~/.claude/skills` or `~/.agents/skills` in the resolved list |
| Does it have a **Claude/Cursor compatibility layer**, and is it on by default? | May mean *zero* new wiring — or that the fleet's hooks are already running there unnoticed | Introspection + config reference |
| What is its **hook vocabulary**? | Which Board states it can prove | Its hooks doc; map onto `UserPromptSubmit` / `Stop` / `SessionEnd` / idle |
| What is the exact **stdin payload shape**? | Key names *and* value casing both matter | Its hooks doc, then verify against a live event |
| How does a hook **refuse** a tool call? | Exit code, stdout JSON, or both — and what it does with the codes it does not recognise | Its hooks doc's exit-code table, then verify live |
| Can a hook **substitute tool input/output**, or only observe/block, and does a substituted command retain ordinary exit attribution? | Decides whether the context filter (and any future rewriting hook) can run there at all — Claude: `updatedInput`; Codex: `updatedInput` substitutes but a nonzero command exit is misreported as `Hook failed`, so rewriting is disabled; Copilot: `modifiedArgs`; agy: `overwrite`; Pi: mutable `tool_call` input / modifiable `tool_result`; Grok: **neither** — allow/deny only | Its hooks doc's response-field list, then verify real successful **and failing** substitutions live (an emitted field the harness ignores fails silently; a substituted command whose failure is blamed on the hook is also unusable) |
| Does it fire turn-boundary hooks in **headless/print mode**? | Whether you can verify without a human at a TUI | Run it headless with debug logging |
| Which **models / effort levels** does it accept? | The `docs/agents/model-tiers.md` row | Introspection; then actually pass each level and see which are rejected |
| Does it **self-name** sessions? Fullscreen/alt-screen? | app-launcher's renderer and title logic | ConPTY probe (see app-launcher's own notes) |

Record what you could not establish as **unknown**, not as "probably fine". A
harness fact you guessed becomes a silent failure two steps later.

### The compatibility-layer trap

Grok, Cursor, and friends increasingly ship "read the other guy's config"
shims, on by default. That is a real shortcut — but it means **the fleet's hooks
may already be running inside the new harness before you have wired anything**,
which is strictly more dangerous than not being wired at all: the hooks appear
healthy in the harness's own UI while doing nothing.

So the first thing to check is not "what do I need to add" but "what is already
running, and does it actually work there". Concretely, for each blocking guard,
drive it with the new harness's payload shape and confirm it still blocks. A
one-page A/B table (guard × harness-shape → blocked/allowed) is the cheapest
possible artefact and the one that found the whole class of silent failure in the Grok onboarding.

## Step 1 — Context: the global instructions

`global-CLAUDE.md` is the single source; every agent gets a link, never a copy
(`install.ps1`'s `$Items` table). Add a home constant and a link entry **only if
step 0 showed the harness cannot already reach `~/.claude/CLAUDE.md`**.

- Codex → `~/.codex/AGENTS.md`, Pi → `~/.pi/agent/AGENTS.md`,
  Copilot → `~/.copilot/copilot-instructions.md` — all real symlinks.
- Grok → **nothing added.** Its `[compat.claude] agents` cell reads
  `~/.claude/CLAUDE.md` directly.

A second copy of this file is a bug, not redundancy: it drifts, and the drift is
invisible until an agent follows a stale rule.

## Step 2 — Skills

Same principle. The fleet's `skills/` tree is junctioned into each agent's
auto-scanned directory; all agents use the same `SKILL.md` format, so a junction
is the entire port — there is no per-agent translation.

- `~/.agents/skills` serves Codex **and** Pi; Copilot needs its own
  `~/.copilot/skills`; Grok needs nothing (it scans both `~/.claude/skills` and
  `~/.agents/skills`, and dedupes by name).
- Verify by listing what the harness actually resolved, not by checking the link
  exists. For Grok that was 14 user-tier skills plus 13 project-tier — proof the
  junction resolves *through* the compat layer.
- Fleet-only skills under `.claude/skills/` are project-scoped by design and
  reach a harness only when its cwd is this repo. That is intentional
  not a gap to fix.

## Step 3 — Hooks and the payload contract

The expensive step, and the one with the silent failure modes.

**Wiring.** If the harness reads `~/.claude/settings.json` (compat), you may need
no new wiring at all. Otherwise give it its own entry file in its own dialect —
Codex has `codex-hooks.json`, invoking hook modules directly (no PowerShell
shim); Claude routes through `run-hook.ps1`. Never write backslashes into a
command string that Claude will route through Git Bash.

**The reported tool name does not tell you the execution shell.** A harness may
name its shell tool `Bash` and still execute the command under PowerShell —
Codex does exactly this on Windows, and the context filter's Bash-form wrap died
there with a PowerShell ParserError until the wrap was keyed to the *invoking
harness*, not the tool name. Any hook that
emits a command string the harness will re-parse must determine the real shell
empirically: substitute a probe command whose parse differs by dialect and see
which shell ran it.

**Shell safety invariant.** `normalize_payload()` reuses the invoked `.codex/hooks/<module>.py` provenance established for Codex refusal transport, before junction resolution. Codex's snake_case envelope alone cannot distinguish it from Claude, and `APP_LAUNCHER_AGENT` can name a parent process, so neither is used to guess a shell. A direct invocation outside the configured entry cannot establish Codex provenance. Claude payloads still return the identical object.

Codex shell tools stay marked unknown: no observed shell metadata establishes Bash versus PowerShell. The shared ambiguity marker is the same contract used by Grok and agy; future adapters, including Pi safety adapters, must carry that marker whenever their terminal tool cannot establish a shell. `safe_kill_guard` reads kills in command position whichever shell ran them, applies the PowerShell protected-port patterns to an unknown shell too, logs an info-level breadcrumb without command text, and includes `Shell unknown` in relevant refusals. A quoted mention of a kill is not refused for any tool. This policy is heuristic, not a shell parser.

Verify dangerous-looking commands only as stdin JSON. Run `tests/harness/probe_codex_refusal.py --workspace ./tmp/codex-shell-check --model gpt-5.6-terra --policy shell-safety` for the live shell-policy check. It imports the real `safe_kill_guard.main()` and replaces only its `named_kill` reader with a harmless marker in the disposable hook. Success requires the allowed control file, absent sentinel, an actual structured refusal with `Shell unknown`, and observed `Bash` tool labels with unknown-shell metadata. This extends the transport probe below; no test policy reaches installed hooks and no process-kill command is executed.

**Translation, not duplication.** When a harness's payload differs in shape,
normalize it at `hooks/_lib.read_stdin_json()` — the one entry point every hook
already shares — rather than teaching each hook a second dialect or shipping a
parallel adapter per hook. `normalize_payload()` is the working example.
Two properties are non-negotiable:

- **Strict pass-through for the existing shape.** `hooks/` is junctioned live
  into `~/.claude/hooks`, so a merge is fleet-wide the instant it lands, against
  running sessions. A Claude-shaped payload must return the *same object*; assert
  it in a test, not in a comment.
- **Carry the harness identity forward**, so `session_state` can attribute the
  row. Precedence is `APP_LAUNCHER_AGENT` → payload hint → `default_agent` →
  `claude`; the launcher-injected value always wins.

**Check every axis the payload feeds, not just the ones you changed.** Grok's
envelope differed on three at once: key casing (`toolName`), event-value casing
(`pre_tool_use`), and tool *identity* (`run_terminal_command`). Fixing two of
three still leaves guards inert.

**Where the harnesses' tool models genuinely differ, widen rather than guess.**
Claude splits `Bash` and `PowerShell`; Grok has one shell tool that can run
either. `safe_kill_guard` reads commands in command position, so an echoed kill string
passes in either shell; a single shell tool is marked *ambiguous* so the
shell-specific port-scoped patterns apply too. A false block is recoverable; a missed blanket kill is not — and a
check that cannot establish a fact must say so rather than fold it into the
passing state.

**Confirm how the harness receives a refusal.** This is the leg most likely to
look finished and not be. Claude blocks on exit 2 + stderr. Grok nominally
accepts exit 2, but live it recorded our 2 as `1` and fails *open* on anything
that is not 2 — so the guard printed its refusal and the command ran. Its
documented escape hatch (a `deny` decision on **stdout**, honored regardless of
exit code) is what `_lib.block()` now emits for a Grok payload, gated on the
detected agent so Claude's stdout stays empty.

> **A guard that reports a block it did not perform is worse than no guard.** It
> is the fleet's recurring bug class — the confident wrong answer — in its most
> dangerous form. Verify a real refusal, live, in the real harness.

### Codex refusal conformance

The shared `block()` helper emits `hookSpecificOutput` with `hookEventName: "PreToolUse"`, `permissionDecision: "deny"` and `permissionDecisionReason`, then exits 0. This matches the [official hook response schema](https://learn.chatgpt.com/docs/hooks#pretooluse). Codex provenance comes from the invoked `.codex/hooks/<script>` path before junction resolution, not an inherited launcher or thread environment variable. Other events do not receive this PreToolUse-specific denial. An unrecognized caller, event or malformed payload has no confirmed Codex enforcement contract; a hook exit alone is not evidence of nonexecution.

The Windows Codex CLI 0.153.3 `exec --ephemeral --approve-for-me` probe established: the previous stderr/exit-2 helper was called after a matching policy, yet the sentinel was created; structured deny/exit-0 allowed the control and prevented the sentinel, with the refusal reason visible to the model. This is installed-version evidence, not a promise about untested modes or future versions. The documentation also describes exit 2 as supported; the observed failure is why the probe checks actual file effects.

Run the opt-in, bounded probe from the checkout being tested with its existing venv:

```powershell
& ./.venv/Scripts/python.exe tests/harness/probe_codex_refusal.py --workspace ./tmp/codex-refusal-check --model gpt-5.6-terra
```

The directory must not already exist. The probe creates a disposable nested git repo and reviewed project hook, invokes the real shared `block()`, and allows at most 150 seconds for two harmless file-creation attempts. It leaves sanitized hook observations and the local CLI transcript for inspection. `conformance: pass` requires the control contents, absent sentinel, two observed hook calls, a matching actual block call, the exact deny wire format and model-visible reason. A missing hook invocation or failed/timed-out CLI is `unknown`; it never counts as refusal.

Keep the normal account/config discovery: `--ignore-user-config` prevented project hook loading in the tested client. The probe passes `--dangerously-bypass-hook-trust` for these reviewed test hooks, isolates the fleet session-state output, and disables context rewriting for the invocation. It does not copy credentials, change live hook wiring, or persist trust. Review enabled user hooks before running it, since normal discovery also loads those hooks. Never substitute a destructive command for the sentinel.

**Project trust (Codex 0.169+).** Codex skips a workspace's `.codex/hooks.json` and prints `Untrusted project-local configuration is disabled` unless the folder is trusted. The `-c projects."<path>".trust_level="trusted"` override no longer counts, in forward-slash, backslash or `\\?\` spelling, and `--dangerously-bypass-hook-trust` only covers hook-source trust, not folder trust. The only per-invocation trust flag, `codex exec --trust`, persists consent in the owner's real Codex config, so no probe or agent lane runs it, edits `~/.codex`, or accepts a trust prompt. A disposable `CODEX_HOME` would hold the trust entry but needs auth, and a credential is never copied into it. Without trust the probe prints `CONFORMANCE=unknown reason=… project trust missing …` and exits 1: not observed, never a pass or a fail. A real `pass` therefore needs the owner to trust the disposable workspace themselves, in Codex's own trust prompt (a route not exercised by an agent lane, so unverified); hash `~/.codex/config.toml` before and after to confirm the probe itself changed nothing. The policies probe applies it per leg: when a leg's project hooks were skipped with that warning and none ran, it prints `"conformance": "unknown"` with the reason and the `untrusted_legs`, and exits 1. The patch, session-end and capture probes pass the same ineffective `-c` override and share this limit.

### Shared edit events and Codex syntax feedback

`_lib.edit_event(payload)` is the lazy edit view after `normalize_payload()`; keeping it separate preserves Claude's identical payload object. Its `EditEvent` has `status` (`known`, `unverified`, `not_edit`), `outcome` (`pending`, `success`, `failed`, `unknown`), `reason`, and ordered `EditTarget` entries (`path`, `operation`, optional `source_path`). Native Edit/MultiEdit produce `update`, native Write (including translated Grok) produces `write`; patch operations are `add`, `update`, `delete`, `rename`. Paths are absolute, resolving relative names against the payload's absolute `cwd`. Missing cwd for a relative target, unsupported patch grammar or malformed input makes the entire target set unverified. No patch text is executed and no representative file is invented. Python syntax feedback, dated-document blocking, branch-before-edit enforcement, hub routing advice, and browser-stealth advice all consume this shared target set; none parses patch text or invents a representative file independently.

The [official PostToolUse contract](https://learn.chatgpt.com/docs/hooks#posttooluse) says `apply_patch` stays the tool name even when Edit/Write matcher aliases fire, with patch text in `tool_input.command`. CLI 0.153.3 sends the model-facing string response, including `Exit code: 0`, timing, and `Success. Updated the following files:`. The parser recognizes that successful response or its unwrapped success form; unrecognized output remains unknown. Pre-event targets describe intent. Failed outcomes do not prove atomicity and never count as checked final files.

The syntax consumer checks each surviving `.py` path once (rename destination, no deleted source), using that target's project interpreter and continuing past the first error. It reports missing files, no working interpreter, compiler start failure and timeout as unverified. Codex 0.153.3 dropped PostToolUse stderr/exit-2 syntax feedback in a real A/B test; `_lib.block()` delegates that event to the existing `_lib.warn()` additional-context channel, exit 0. This reports errors after the edit, without claiming to undo it. Claude and Grok retain their existing output/exit behavior.

Run the bounded opt-in runtime check from the checkout being tested:

```powershell
& ./.venv/Scripts/python.exe tests/harness/probe_codex_patch.py --workspace ./tmp/codex-patch-check --model gpt-5.6-terra
```

This reuses the refusal probe's normal account discovery, invocation-only project trust, reviewed disposable hooks and isolated session state; no credential copies or live wiring changes. It creates a new disposable git repository, submits a six-target patch (two invalid Python files, valid Python, text, rename, deletion), then a patch that fails verification on a missing file. Pass requires the exact attempts, four actual compiler targets once each, both SyntaxErrors in structured hook context and the model transcript, expected file effects, and observed patch failure. The sanitized successful hook payload is `tests/fixtures/codex_patch_post.json`. `--expect-bug` reproduces the original zero-compiler-call failure against old code.

In the tested client the failed verification attempt fires PreToolUse but neither PostToolUse nor PostToolUseFailure; the probe records that limitation, and the normal syntax hook cannot report an event it never receives. Synthetic failure-event/unknown-response tests ensure these states remain unverified if delivered by another supported mode. Runtime artifacts stay local under the chosen workspace. Missing hook execution, CLI failure or timeout is unknown, never a pass.

Run the broader command/edit policy probe when changing Codex wiring or any shared edit-policy consumer:

```powershell
& ./.venv/Scripts/python.exe tests/harness/probe_codex_policies.py --workspace ./tmp/codex-policy-check --model gpt-5.6-terra
```

It uses normal config discovery, `--approve-for-me`, and reviewed wrappers under disposable `.codex/hooks/`; it neither copies credentials nor changes live hooks. The feature-branch leg proves a safe multi-file patch runs, the PreToolUse GitHub-body advisory and both PostToolUse advisories reach the model, and an installed dated-doc policy refuses the dated target. The default-branch leg proves a gitignored control edit runs while a committable target is refused. The ratchet leg edits a file in a disposable fleet repo whose runner always reports a hit, with no project hooks, and proves the per-file ratchet nudge reaches the model through the installed user-scope registration. Two project-only controls establish the tested runtime and mode: normal discovery must invoke the disposable hook and record its refusal/effect, while `--ignore-user-config` must run the same harmless tool successfully with no project-hook marker or observation. The latter does not assume global hooks are absent; installed user-scope policies may still act, so their behavior is reported separately. Missing or malformed observations, an unattempted control action, or a failed CLI never counts as suppression. Pass depends on actual file effects and transcript evidence, not registration alone. The feature, default-branch and discovery legs all rely on the disposable project's hooks, so an untrusted workspace (see Project trust above) reports `unknown` for the whole run rather than `fail`.

When changing Codex session lifecycle wiring, run the dedicated end-to-end probe:

```powershell
& ./.venv/Scripts/python.exe tests/harness/probe_codex_session_end.py --workspace ./tmp/codex-session-end-check --model gpt-5.6-terra
```

It uses normal config discovery, invocation-scoped project trust, reviewed disposable project hooks, isolated state, and `codex exec --ephemeral` so neither the workspace nor the thread enters normal session history. Normal process exit must emit `UserPromptSubmit` → `Stop` → `SessionEnd`, and the matching row must transition `working` → `needs-you` → removed. The probe records the installed CLI version and `SessionEnd.reason`; a missing event, unexpected order, surviving row, timeout, or CLI failure is unknown/fail rather than a pass. Do not add `--ignore-user-config`: that suppresses project hooks while global hooks remain active, so it tests a different configuration surface.

## Step 4 — Board state and the capability matrix

`hooks/session_state.py` is the sole writer of `sessions-state.json`. Map the
harness's lifecycle events onto `working` / `needs-you` / row-removal, then add a
column to [`session-state-capability-matrix.md`](session-state-capability-matrix.md).

- Prefer reusing `session_state.py` through normalization over writing a fourth
  adapter. Codex and Pi have adapter modules because their *entry* differs; Grok
  needed none, because Claude's wiring already reached it.
- **Never fabricate a state the harness cannot prove.** A gap degrades to the
  Board's existing `unknown`; that is a supported outcome, and an honest
  `unknown` beats a plausible guess. Grok's `idle` cell is marked unproven even
  though Grok exposes a `Notification` event, because the classifier behind it
  was never verified against Grok's payload.
- Watch for **duplicate or out-of-order lifecycle events**. Grok fires a second,
  observe-only `Stop` *after* `SessionEnd`; taken literally it resurrects the row
  that was just deleted and strands a dead session on the Board. Only a live run
  reveals this ordering.

## Step 5 — Model tiers

Add a host section to [`model-tiers.md`](model-tiers.md) mapping
`easy`/`hard`/`extreme` onto real model ids and effort levels. Two rules:

- **Pass every level to the CLI and see which are rejected.** Grok's docs list a
  canonical ladder through `xhigh`/`max`; the shipped model rejects both at
  argument-parse time. A table asserting an unaccepted level is a table that
  breaks the first scheduled run that uses it.
- Where the ceiling collapses two tiers onto one effort, say so and explain what
  still separates them — the tiers encode *execution shape* (review-gated or
  not), not just model spend.

For interactive workflows, follow [workflow-capabilities.md](workflow-capabilities.md), including its native two-worker launch/collect proof and capability fixtures for failure, cancellation, absent spawn and mode-dependent input. Record the exact surface: a Codex app/API collaboration result does not certify Codex CLI. Pi/Grok stay unknown per capability until those scenarios pass. Fresh independent review and human approval survive missing tools. Scheduled process/stream adapters are a separate domain, covered in [scheduled-runners.md](../operations/scheduled-runners.md). The ≤3 Opus cap does not replace host slot limits.

## Step 6 — app-launcher

The launcher half (`ferraroroberto/app-launcher`): an entry in its `src/agents.py`,
brand icon, flag builder, launch-router dispatch, README. Probe rather than
assume the fullscreen/alt-screen class and the self-naming behaviour — both
drive the renderer, and both differ per harness.

If the launcher injects `APP_LAUNCHER_AGENT`, confirm the value it injects
matches the string the capability matrix and `session_state` use. Note also that
the session-host scrubs inherited agent-marker env vars from hosted sessions, so
a hook must read them from its own process rather than assume inheritance.

## Step 7 — Verify, then write it down

Per leg, in the real harness, not in a test harness:

- [ ] Global instructions load (introspection reports the file and its size)
- [ ] Skills resolve (introspection lists them with their source paths)
- [ ] A representative **blocking guard actually refuses a command live**
- [ ] The Board row appears with the **correct agent**, and is removed on exit
- [ ] A session started **outside** App Launcher is attributed to the harness,
      never to Claude
- [ ] `tests/run_acceptance.py` covers the new payload shape, and those cases
      **fail against pre-fix code** — prove it by stashing the fix
- [ ] Pre-existing failures are distinguished from new ones by running the gate
      on a clean tree

Then update this document, the capability matrix (`cross-agent-parity.md`),
`hooks.md`, `model-tiers.md`, and `architecture.mmd` in the **same PR** — the
anti-staleness contract this repo applies to `.fleet.toml` applies here too.

## Cost note

Onboarding a harness through a compat layer is nearly free in wiring and *not*
free at runtime: every fleet hook that fires costs a PowerShell + Python spawn.
A measured Grok tool call ran eight `PreToolUse` hooks at roughly 650–1400 ms
each. That is the same cost Claude pays and is not a regression — but before the
payload fix it bought nothing at all. Worth knowing before adding the seventh
harness; reducing it is its own piece of work, not part of onboarding.

## Pi policy conformance

`hooks/agents/pi/extensions/policy_hooks.ts` invokes existing Python guards; it contains wiring and transport, not policy regexes. It locates this checkout's `.venv` and `hooks` relative to its resolved extension file, so explicit worktree extensions test the worktree implementation. Existing directory discovery through the Pi extensions junction needs no settings migration; reload/restart an already running Pi session to load the new extension.

Pi 0.84.4's installed `docs/extensions.md`, `docs/custom-provider.md`, and tool declarations establish separate `bash` and `powershell` tools, `write.path/content`, and `edit.path/edits[]`. The extension sends the native event plus `fleet_harness: "pi"`; `_lib.normalize_payload()` is the only translation point. For edits, the transport calls Pi's exact `resolveToCwd` implementation from `getPackageDir()/dist/core/tools/path-utils.js`, the same module its write/edit tools use, and supplies the absolute `fleet_resolved_path`. The normalizer requires that evidence instead of interpreting raw aliases such as `@docs/...`, `~/...`, file URLs, Unicode spaces, or Windows shell paths. Missing resolver support blocks pre-call enforcement and warns post-call; no guessed fallback or copied native path rules. This packaged module dependency is verified on 0.84.4, not promised for other distribution layouts. The shared edit view reads the native `isError` boolean: false is success, true failed, absent/unknown unverified. Claude payload identity and the existing Pi lifecycle envelope stay unchanged.

| Pi tool/event | Shared policies | Outcome |
| --- | --- | --- |
| `bash`, `powershell` / `tool_call` | Commit attribution, staged secrets, command/kill safety, venv discipline | Block on policy refusal |
| `bash` / `tool_call` | Windows backslash paths; cmd syntax and GitHub body quoting | Existing block/advice semantics; never mislabel PowerShell as Bash |
| `edit`, `write` / `tool_call` | Branch-before-edit; dated docs for writes | Existing launcher/override conditions retained |
| `edit`, `write` / `tool_result` | Python syntax, hub bypass, browser launch lint | Append visible advisories; never undo an edit or change its error flag |
| `read`, `grep`, `find`, `ls` | No applicable mutation policy | Pass through |
| Other/custom tool names | No verified policy mapping | Block explicitly as unsupported |

Each hidden Python child has a 15-second deadline and bounded output. `_lib.allow/block/warn` emit `{fleet_policy: 1, decision: "allow"|"block"|"warn", message}` for Pi only. Unknown event/input/cwd, process failure, spawn failure, timeout, empty/malformed response or oversized response never count as passed enforcement: pre-call failures return Pi's native `{block: true, reason}`, while post-edit failures append an explicit unverified warning. Python syntax errors use the warning channel because the edit already happened. Pre-call advisories are retained by `toolCallId`, attached to that result, and cleared on settlement/shutdown. Compression preserves advisory and non-text blocks in either extension order, and partial result patches preserve `details`, `isError`, and `usage`.

This is heuristic shared-policy coverage, not a shell sandbox. Writes made inside shell commands have no native edit event; user `!`/`!!` commands, questions, delegation, quotas, model routing, capture and scheduling are not certified by this adapter. Grok's existing deny response remains unchanged; this work does not grant Grok input/output rewriting.

Run focused fixtures through the existing interpreter:

```powershell
& ./.venv/Scripts/python.exe tests/harness/test_pi_policy_coverage.py
```

Run the installed Pi loop with the committed deterministic test provider (replace `<pi-cli>` with the installed `dist/bundle/cli.js` path):

```powershell
& ./.venv/Scripts/python.exe tests/harness/probe_pi_policies.py --cli <pi-cli> --synthetic
& ./.venv/Scripts/python.exe tests/harness/probe_pi_policies.py --cli <pi-cli> --synthetic --policy-first
```

Observed on 2026-09-06 with Pi 0.84.4 and Node 24.15.0: all 27 cases passed in both extension orders. The native probe covers the original six cases plus blocked write, successful write with syntax feedback, and successful edit with syntax feedback for each of seven aliases (`@`, file URL, tilde, MSYS, WSL, Cygwin, Unicode space). Tilde targets use a temporary home. Real PowerShell writes the allowed control; shell and dated-document sentinels must remain absent after actual refused calls. Native `write` and `edit` must produce syntax feedback while retaining successful tool outcomes. A native Bash result must be compressed and retain its pre-call advisory. The deterministic provider records the exact result content Pi delivers back into model context. The real lifecycle writer must report working, needs-you, then remove the row after the test requests Pi's documented `ctx.shutdown()`. This proves native Pi tool/middleware execution with simulated model responses; it does not prove authenticated model behavior or automatic shutdown in every CLI mode.

The synthetic probe uses an empty temporary Pi home, repo and state, no network, no saved credentials, no replacement tools or hook mocks. Its temporary provider exists only for that invocation. JSONL tool events, received model context, lifecycle observations, and `summary.json` remain in the printed evidence directory; exit zero alone is not a pass. Node loads the actual TypeScript extensions in fixtures and Pi loads them natively; no standalone TypeScript compiler was available on this host.

Authenticated verification remains **not confirmed**: the saved `openai-codex` provider advertised `gpt-5.6-luna`, and `pi auth check --provider openai-codex --model gpt-5.6-luna --json` returned `ready`, but actual requests failed with `Provided authentication token is expired` and zero tool calls. No credential output/copy or billed-provider fallback was used. The supported recovery is interactive `pi`, then `/login` and select OpenAI Codex, per installed `docs/providers.md`. After login, repeat the probe with `--provider openai-codex --model <currently-supported-model>` instead of `--synthetic`; check actual tool evidence, not auth readiness alone.
