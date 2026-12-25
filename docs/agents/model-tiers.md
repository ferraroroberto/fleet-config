# Fleet skill model-tier policy

## Why tiers, not model names

`/audit-fleet` and `/cleanup-fleet` used to hardcode "Sonnet" and "Opus" directly
into their orchestration text, as if those were universal concepts. The fleet is
adding Codex, Pi, and Copilot-style skill execution (and possibly Antigravity), so
the *intent* behind a delegation decision — how much capability/judgment a sub-task
needs — has to survive independent of which CLI happens to be running it. A skill
should identify the current host, then reason in **tiers**, resolving each tier to
a concrete model (and, where the host supports it, a reasoning-effort level) for
that host. This is the single source for that mapping — skills reference this
doc rather than restating a table.

## The three tiers (host-neutral)

- **`easy`** — narrow, mechanical, clear acceptance criteria, no design decision.
  Full-autonomy execution shape (e.g. `/cleanup-fleet`'s YOLO-to-merged path).
- **`hard`** — multi-module work, real design/architecture judgment, audit-grade
  reasoning, a refactor, an unbounded or mixed-complexity body. Review-gated by
  construction (build-and-stop, human approves before shipping) — **regardless of
  which model handles it**. The review gate exists because the work is
  consequential, not because the model is expensive.
- **`extreme`** — genuinely exceptional complexity. Rare by design: a well-scoped
  fleet skill should almost never resolve a sub-task to this tier.

## Concrete mapping per host

Before using a row, inspect the current session’s accepted model/effort metadata per [workflow-capabilities.md](workflow-capabilities.md). Historical CLI probes establish only that release and surface; never send an old ID or effort blindly to a native worker tool.

### Claude Code (current, primary)

| Tier | Model | Effort | Execution shape |
|---|---|---|---|
| `easy` | Sonnet 5.6 | medium | full autonomy |
| `hard` | Opus 5.6 | medium by default, high where verification matters | build-and-stop for human review |
| `extreme` | Opus 5.6 | xhigh | rare escalation; human-reviewed by construction |

What those names are, per the [models overview](https://platform.claude.com/docs/en/about-claude/models/overview) and the [effort guide](https://platform.claude.com/docs/en/build-with-claude/effort):

| | Fable 5.2 | Opus 5.6 | Sonnet 5.6 | Haiku 5.5 |
|---|---|---|---|---|
| Model id | `claude-fable-5-2` | `claude-opus-5-6` | `claude-sonnet-5-6` | `claude-haiku-5-5` |
| Context window / max output | 1M / 128K | 1M / 128K | 1M / 128K | 1M / 128K |
| Default effort on the API | `high` | `medium` | `medium` | `medium` |
| Price per MTok, input / output | $8 / $40 | $4 / $20 | $2 / $10 | from $0.10 / $0.50 |

In Claude Code the `opus` and `sonnet` aliases resolve to Opus 5.6 and Sonnet 5.6 on the Anthropic API, which needs v2.1.354 or later; these models run with the 1M window with no `[1m]` suffix; and its own default effort is `medium` for Fable 5.2 as well ([Claude Code model config](https://code.claude.com/docs/en/model-config), confirmed for the two aliases by the [2.1.354 observation](workflow-capabilities.md#claude-code-cli-21354)). Chief dispatch passes those family names, so it follows them with no edit. The `run-weekly.bat` launchers that pin Sonnet name the full id.

**Picking a chief lane's model and effort.** Opus at medium is the default for a dispatched lane. Raise it to high for a bug fix in existing code, cross-repo work, security, data handling, or device-sensitive UI such as the iOS nav. Use xhigh only for a lane expected to run over 30 minutes; max stays off. Sonnet at medium takes the mechanical work: re-vendoring, propagation waves, docs and easy bugs. `chief_ops.py dispatch` carries both: `--model opus|sonnet` and `--effort low|medium|high|xhigh`. A dispatch that names no `--model` posts the launcher's saved Board default (`board_dispatch_model` from `/api/board/chief/settings`) and prints `MODEL_DEFAULT=board model=<value>`; an unreachable launcher, an unset value or one the chief does not accept posts no model, so the launcher's own default applies, and prints `MODEL_DEFAULT=launcher reason=<why>`.

**Effort reaches a worker only through a control that carries it**: `claude -p --effort` (the `run-weekly.bat` launchers), the `Workflow` tool's `agent()` `opts.effort`, the `Agent` tool's `effort` parameter, and the dispatch `--effort` flag once the launcher honours it. A worker spawned without one inherits its parent's effort, or the launcher's persisted per-model effort for a dispatched lane.

### Codex / GPT

Native Codex app/API collaboration was verified with two fresh workers on 2026-09-05; both terminal results were collected. The exact tools, model requests, slot limit and evidence are in [workflow-capabilities.md](workflow-capabilities.md#observed-bindings). This is not a blanket claim for Codex CLI or scheduled execution.

The opt-in fleet policy in `hooks/agents/codex/` resolves native roles explicitly: `easy` uses Luna at xhigh effort; `normal` uses Terra at high effort; `hard` uses Sol at high effort. No rollout/thinking budget is configured, so a turn uses the model's native limits. Luna's context capacity is not configurable by the role: the installed Codex catalog reports 272k default / 872k maximum, not 1M. Astra remains available only through an explicit human choice. Skills choose a role, while explicit per-spawn model and effort overrides retain Codex precedence. Retain the tier's human-review requirement regardless of model.

If spawn or reliable result collection is absent, use the contract's workflow-specific serial/handoff behavior. Missing fresh-review capability blocks autonomous shipping; it never permits serial self-review.

### Pi / Copilot

Copilot runs one model for now, whatever the tier: the id in `hooks/agents/copilot/default-model.txt`, saved by `install.ps1` as the CLI's default and as the model of the sub-agents that would pick their own ([install.md](../install.md#copilot-cli-default-model)).

Interactive delegation, fresh review and model/effort controls are unknown pending the [same conformance scenarios](workflow-capabilities.md#conformance-and-evidence). Use the workflow-specific serial/handoff behavior until proven; discovery alone is not execution evidence.

### Grok (Grok Build)

Verified against grok 0.2.114 by probing the CLI itself, not from docs alone.

| Tier | Model | Effort | Execution shape |
|---|---|---|---|
| `easy` | `grok-4.5` | `low` | full autonomy |
| `hard` | `grok-4.5` | `high` | build-and-stop for human review |
| `extreme` | `grok-4.5` | `high` (ceiling) | rare escalation; human-reviewed by construction |

One model, tiered by **reasoning effort** rather than by model id — the local
install advertises a single `grok-4.5` whose menu exposes `low`/`medium`/`high`,
defaulting to `high`. Effort is settable both in the TUI and headless
(`grok -p --effort <level>`), which established the CLI's accepted effort controls for that measured release. It does not establish native worker controls on another surface.

**`hard` and `extreme` deliberately resolve to the same effort.** Grok's docs list
a canonical ladder up to `xhigh`/`max`, but this model does not advertise those
levels and the CLI **rejects them at argument-parse time** — `--effort xhigh` exits
non-zero with `unknown effort level 'xhigh'; use one of: high, medium, low`
(measured, not read). So `high` is the ceiling here, and `extreme` buys no extra
reasoning: what still separates the two tiers is the *execution shape*, which was
always the point (see "The three tiers" above — the review gate exists because the
work is consequential, not because the model is expensive). Revisit if a future
model id advertises more.

**Spawn is advertised; completed delegation remains unknown.** Grok exposes `spawn_subagent`
plus `SubagentStart`/`SubagentStop` hooks, so a scatter-gather skill is plausible
here — but no fleet skill has been driven through it, so the workflow-specific serial/handoff fallback applies until someone verifies collection and fresh context. The ≤3-concurrent-Opus cap
is a Claude-specific server-side limiter and does **not** apply to Grok.

**Chief dispatch: `easy` tier only.** The fleet chief may hand an `easy`-tier lane to Grok Build with `chief_ops.py dispatch <repo> <N> --model grok`, which posts the launcher's `grok:grok-4.5`; the launcher applies the Coding tab's Grok effort and permission mode. `hard` and `extreme` lanes stay on Claude or Codex until Grok delegation and fresh review are proven, because those tiers depend on a review shape no Grok lane has been driven through.

**Chief dispatch to Codex.** `chief_ops.py dispatch <repo> <N> --model luna` names the family, never a version: the slug (`codex:<id>`) is read from the launcher's live Codex model catalog, so a new Luna release needs no edit here. A family the catalog does not offer, or an unreadable catalog, is refused with `REFUSED=` and nothing spawns. Only Luna resolves, because Codex on a ChatGPT account rejects the other families.

On grok 1.0.70 the Claude-compat reach (`install.ps1 -VerifyGrokCompat`'s checks) passes, the fleet's `PreToolUse` guards refuse in a Grok session, and a chief-managed Grok session writes `turn-end` events to the chief inbox. Its `session-end` event is intermittent and `needs-input` is unobserved; [session-state-capability-matrix.md](session-state-capability-matrix.md) has the per-event result.

**Folder trust stalls a lane in a new repo.** An interactive Grok session opened in a folder it has never trusted stops at "Do you trust the contents of this directory?" before reading its prompt, and until trust is granted Grok also holds back the global `~/.claude/settings.json` hooks. Trust is pre-grantable: run `grok --trust` once in the repo's primary checkout (recorded in `~/.grok/trusted_folders.toml`), or launch with `--trust`. On 1.0.70 the flag is accepted but missing from `grok --help`. A grant covers the repo's subdirectories but not a sibling `<repo>-wt-<N>` worktree, which is a separate folder. A dispatched lane launches in the primary checkout, so trust is decided there at session start. Whether it still holds after `/issue-start` moves the lane into a worktree has not been observed live. Headless `grok -p` counts the folder as trusted for user-scope hooks and never prompts. Before dispatching Grok to a repo, confirm the repo's primary checkout is trusted.

### Antigravity

`agy` has a skills surface: it discovers user-global skills in
`~/.agents/skills` (`agy changelog` 1.5.16), the junction Codex and Pi share, so
the fleet skills are visible to it with no extra wiring (see
`cross-agent-parity.md`'s capability matrix). A fleet skill also runs to
completion under `agy`: a Neon lane drove `/issue-start` through `/issue-finish`
to a merged PR on agy 1.5.32 (`cross-agent-parity.md`, "A Neon lane end to
end"). A repo agy has never trusted stalls the lane at a trust picker first.

No tier-to-model mapping is decided yet. What the CLI exposes, per `agy --help`
and `agy models`:

- **Model and effort per launch:** `--model <id>` and
  `--effort low|medium|high|xhigh|max`. `agy models` lists the ids it offers on
  the signed-in account (a Gemini family with a per-model effort suffix, an
  orchestrator row, and Claude rows); read that list live rather than copying ids
  here, since it changes as models ship.
- **Permission mode:** `--mode accept-edits|auto|plan`, and
  `--dangerously-skip-permissions` for unattended runs.
- **Sub-agents:** the changelog describes subagent and `run_workflow` child
  agents (1.5.22, 1.5.26), but no fleet skill has been driven through them, so
  the serial/handoff fallback applies.

**Chief dispatch to Neon.** `chief_ops.py dispatch <repo> <N> --model neon` starts an `agy` lane on the
highest available `gemini-<N>-neon` family in the launcher's Antigravity catalog (never the orchestrator row),
at `xhigh` unless `--effort` says otherwise; a missing or unreadable catalog is refused with `REFUSED=` and
nothing spawns. The ≤3-Opus cap does not apply to its Gemini rows, and there is no Neon worker cap or automatic
mix: the chief picks the model per lane, ad hoc, and the plan records it like any other.

Choosing per task, for projects that allow it:

- **Neon** for `normal`-tier build work with a clear spec and a repro or test to prove it: bugs, chores, docs,
  and mechanical or well-bounded features. Keep its brief self-contained.
- **Sonnet** for searches, mechanical edits, test runs and sub-agent-sized work; it stays the default `easy` tier.
- **Opus** for `hard` and `extreme` work (architecture, ambiguous scope, security or privacy changes, anything
  the owner will review as a design) and for any lane that must be steered mid-run: steering, compaction holds
  and the `Stop`-hook waiter are proven on Claude only.
- Neon lanes are guarded only where the Antigravity column of the policy table in
  [cross-agent-parity.md](cross-agent-parity.md#command-and-edit-policy-coverage) says `blocks`: secret scan,
  dated `docs/` filenames, branch before edit, `git commit` on the default branch and the AI-attribution trailer
  (observed on `agy` 1.5.27). Every other fleet guard is `unsupported` there, so a lane whose safety rests on one
  of those (GitHub-body quoting, the UI-proof merge gate) goes to Sonnet or Opus. The five guards cover
  `run_command`, `write_file`, `edit_file` and `read_file` only: `run_workflow` scripts and `manage_task` input
  are unmatched, and a hook error fails open. Neon is not offered to app-launcher-lite, which is Copilot-only.

## Concurrency cap, restated in tier terms

See `global-CLAUDE.md`, "Spawning sub-agents — cap concurrent Opus at 3": the
≤3-in-flight window is a property of **Opus's server-side burst limiter**,
not of any tier name. On Claude Code today,
`easy` resolves to Sonnet — exempt from that cap and free to fan out — while
`hard` and `extreme` both resolve to Opus and bind the cap. Restated generally:
**whichever tier resolves to Opus is capped at 3 concurrent; every tier also respects the active host’s free slots and the skill’s own window.**

`/audit-fleet` additionally keeps its own ≤3-wide dispatch window as a
**session-token-budget pacing default** (a reasonable checkpoint cadence for
re-evaluating live usage — see `docs/agents/rate-gate.md`). Because `hard` resolves to Opus,
this window does double duty — it's also the live Opus burst-limiter cap,
not just the pacing default — which is fine since both land on the same number;
it's a second, independent reason for that number, not a restatement of it.

## Why the Claude Code mapping is what it is

- **Medium is Anthropic's own starting point.** Opus 5.6 is Claude Code's default model for Pro, Max, Team and Anthropic API accounts (Enterprise accounts default to Opus 5.5), and Opus 5.6, Sonnet 5.6 and Haiku 5.5 all default to medium effort. Claude Code's level guide: medium is "Day-to-day engineering work with a clear scope", high is "Work where verification matters or edge cases are likely", and max "may show diminishing returns and is prone to overthinking".
- **High is where verification matters.** That wording is why bug fixes, cross-repo, security, data and device UI run at high: fleet lanes merge without a human reviewing each step, so those are where a missed edge case costs most.
- **xhigh is for long lanes.** The API effort guide reserves it for long-running agentic and coding tasks over 30 minutes.
- **Sonnet at medium fits mechanical work.** Anthropic advises starting Sonnet 5.6 at medium, its default; at low it uses fewer tokens but checks its work less. Sonnet is also exempt from the Opus burst cap, so propagation waves fan out freely. A launcher that sets no `--effort` runs Sonnet 5.6 at medium, so the `run-weekly.bat` launchers that pin Sonnet pass `--effort high`.
- **Effort is recalibrated per model.** A level name does not buy the same thinking on a new model, and the API guide says to run an effort sweep on your own evals rather than carry settings over. The effort column above is not measured on 5.6: check it against gate pass rate and tokens on past fleet issues.
- **Prompting differences on 5.6.** Opus 5.6 writes more concisely than Opus 5.5, can read more than a task needs when researching, can start calling tools before it states a plan, and can check in more often than needed. Sonnet 5.6 works more thoroughly than Sonnet 5.5 and follows formatting instructions very closely. The API-level breaking changes are on each model's what's-new page.

Sources: [Claude Code model config](https://code.claude.com/docs/en/model-config), [API effort guide](https://platform.claude.com/docs/en/build-with-claude/effort), [Opus 5.6 prompting guide](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-6), [Sonnet 5.6 prompting guide](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-sonnet-5-6), [what's new in Opus 5.6](https://platform.claude.com/docs/en/models/opus-5-6/whats-new-opus-5-6), [what's new in Sonnet 5.6](https://platform.claude.com/docs/en/models/sonnet-5-6/whats-new-sonnet-5-6).
