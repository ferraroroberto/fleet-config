---
name: issue-yolo
description: One-shot the GitHub-issue workflow end-to-end — file the issue, cut the branch, build, validate hard (including an independent fresh-agent review), then ship (PR, CI, merge, delete branch, tray restart). Pass a number ("/issue-yolo 34") to work an existing issue; pass text to file one first. YOLO means "no plan gate", not "no safety".
---

# issue-yolo

**Capability preflight:** read [workflow-capabilities](E:/automation/fleet-config/docs/agents/workflow-capabilities.md) and bind dispatch, results, waits, cancellation, model tiers and questions to this session’s actual tools before proceeding. Tool names below are conditional examples (Claude Code only); the contract governs adaptation. Keep this skill’s worktree, independent-review, human-review and shipping gates.

**Goal:** idea → merged-and-closed in one unbroken run — `/issue-add` →
`/issue-start now` → build → **validate hard** → `/issue-finish`. No approval
pauses in between.

**YOLO means "skip the plan-approval gate", not "skip safety".** Phase 3 is
the only thing between a fresh idea and a merge commit on a protected branch —
do not weaken it. Validation fails at any point → **stop and report**; do not
push.

Use when: the approach is already thought through, the change is bounded
enough for one validation pass to cover it, and you accept the next eyeball on
the work is `main`'s.

**Do not** use for: architectural changes / cross-cutting refactors / anything
where design is the hard part — use `/issue-start … plan` instead; work with
hard-to-reverse blast radius beyond the local app (production data, external
API state, shared infrastructure) — YOLO covers the local repo + its CI + the
local tray only.

## Argument

- **Number** (`/issue-yolo 34`) — existing issue. Skip Phase 1 entirely; use
  that issue number for Phases 2–5. Verify it is open via `gh issue view <N>`;
  stop if it is closed or not found.
- **Text / transcript** — raw idea. Run Phase 1 to file the issue first, then
  continue.
- **Nothing** — ask once and stop.
- **`--brief <path>`** (alongside a number) — a **dispatch brief** in the
  launch command (fleet-config#944). Read it with the rules in
  [issue-start's "Dispatch brief"](../issue-start/SKILL.md#dispatch-brief---brief-path)
  as the first thing Phase 2 does after the step-0 claim, before any other
  work. This skill's ship authorization then covers **every issue in the
  brief's queue**: work them one after another, each through Phases 2–5 as its
  own branch and PR, shipping each on a green Phase 3 without asking. There is
  no plan gate to waive here. The brief may narrow, order and constrain the
  queue, but never widens destructive scope or weakens Phase 3. A failure on
  one issue stops the run there; items already shipped stay shipped; report
  what was left unworked.

## Steps

Run in order. Any failure stops the whole run — no partial finish.

### Phase 1 — File the issue (`/issue-add` flow)

**Skip this phase if an existing issue number was passed as the argument** —
jump directly to Phase 2 using that number.

Otherwise run the full `/issue-add` skill steps 1–8 verbatim:
1. Repo + convention context.
2. Extract the real intent.
3. Research the codebase.
4. Check for duplicates — clear duplicate exists → **stop**, tell the user, do
   not start work on it.
5. Decide if a question is needed — only for substantive, decision-bearing
   ambiguity that would change what gets built. Bar is higher in YOLO mode:
   having to ask is a signal the work probably shouldn't be YOLO'd.
6. Draft the issue (canonical title style, body proportionate to the work).
7. Apply one canonical type label.
8. Create the issue via `gh issue create … --assignee @me`.

Report the new issue number + URL inline and proceed to Phase 2 on the same
turn. Do **not** stop.

### Phase 2 — Branch + build (`/issue-start now` flow)

Open [issue-start](../issue-start/SKILL.md) and run its steps **0 through 6** as
`/issue-start <N> now` — from that file, never from memory or a summary (a
paraphrase dropped step 0 and put a launcher lane's branch in the live primary
checkout, fleet-config#894); delegate, don't restate.

- **Step 0 is the first action, and a hard gate:**
  `worktree_claim.py acquire . --issue <N>`, plus `--force-worktree` whenever
  `APP_LAUNCHER_SESSION_ID` is set (exact command in that step). No `MODE=`
  line printed → stop; do not touch a branch. `MODE=worktree` → step 5's
  `setup-worktree`, `cd` into the printed `WORKTREE=` path, and run every
  remaining phase (validate, ship) from there.
- Fast mode is forced regardless of the issue's label — no plan-approval gate.
- Build the change end-to-end.

### Phase 3 — Validate hard *(the non-negotiable phase)*

**Stronger** than the normal flow, not weaker — no human checkpoint after this.
Everything below must hold before Phase 4 starts. Run **all** that apply to
this project; each is a hard gate.

**3a. Reproduction proof (for bugs).** Per the scaffolding `CLAUDE.md`'s
"While fixing" section: a bug fix needs an artefact that *demonstrates* the
fix — a failing test that now passes, a recorded console transcript (old error
→ new clean run), or a documented repro sequence exercised before and after.
"I think this fixes it" is not enough.

**3b. Syntax / type / lint gate.** Whatever the project specifies in its
`CLAUDE.md` Verification section. Typically:
- Windows: `& .\.venv\Scripts\python.exe -m py_compile <changed files>`,
  `ruff check .` if configured.
- POSIX equivalents.
- TS / JS projects: their type-check and lint commands.

**3c. Unit + integration tests.** Project's `pytest` / `jest` / `go test` etc.
**Zero failures and zero skips that hide the change** — green-with-skips is
not green if a skip masks the area you touched.

**3d. E2e leg — delegated to the `/e2e` skill.** Run `/e2e`
(`skills/e2e/SKILL.md`): it routes the branch diff through the repo's own
`classify_e2e.py`, runs the proportionate slice (`skip` / `static` / `full` /
`surface`), and applies its inline suite maintenance on this branch. If the project has a `scripts/verify-before-ship.*` gate, run
**that** first (one command, exit-0 only) — `/e2e` carries the gate's e2e
result instead of re-running the same slice. Boot failure is a hard failure —
never `pytest.skip` (a suite that skips when the app isn't up reports green on
a build it never tested). A FAIL from the routed slice stops the run.

**3e. Behavioural verification — the change actually does what it claims.**
Pick the smallest mode that genuinely covers the change:
- **UI change** (Streamlit, FastAPI/Flask + browser, Electron, phone webapp):
  use the repo's launch skill (below) to launch the app and drive the feature in a real
  browser (headed Playwright or Playwright MCP), not a mock. **Inspect the screenshot in-session only** — save to a
  local scratch path; **never attach it to the PR body, an issue, or a
  comment** (assume every repo is public — a screenshot is an information
  breach). Text-only result line in the PR instead.
  **Browser-backend preflight (Codex only — no live `iab`):** same preflight as
  `/issue-finish` step 3b — see that step, don't restate here.
  When this is a **web-app UX diff**, also run the **design-conformance gate**
  (`project-scaffolding#83`):

  ```
  E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/ux_surface.py check .
  ```

  If `SPEC_APPLIES=yes` and `TOUCHED=yes` (or `TOUCHED=unknown` — the diff
  failed, not evidence the surface was untouched, fleet-config#681): (a)
  **design check, fix-now** — walk the spec's `review` rules (`design_lint
  checklist`) exactly as `/issue-finish`'s `ux-conformance.md` says, fix material
  drift in-branch now (don't file-and-defer); (b) apply the **design-conformance
  lens** to the screenshot just taken (nav pill, layout, palette per spec);
  (c) the **visual-proof gate**: record and `check` the capture manifest with
  `ui_proof`, exactly as `/issue-finish` step 3b says (a non-fresh proof
  refuses the merge where `ENFORCED=yes`, a missing `.proof/<PR>` page
  everywhere), and stamp and send the page after the merge. Overrides: `ux`/`design` force it, `no-ux` skips it, `ux-full` checks every
  `KEY_VIEWS`. `SPEC_APPLIES=no` / `TOUCHED=no` → nothing to do here.

  Then, for every UI diff, run the **surface-map check** exactly as `/issue-finish`
  step 3b says (`ux_surface.py surface-map .`): `refused` or `not-confirmed`
  stops the run like a red gate, hits quoted; `not-adopted` is reported as such,
  never as in sync. Put `surface map: <state>` in the final report.
- **CLI change:** invoke the CLI with realistic arguments against realistic
  input and show the actual output, not "the function returns X".
- **Library change:** add a probe call from the project root (`-m
  scratch.foo`) that exercises the new surface against real inputs, not
  fixtures. Print the result.
- **Background / scheduled work:** trigger it once manually and observe the
  side effect it's supposed to produce.

If the project has its own launch skill (e.g. app-launcher's project `verify`),
prefer that — it knows how to launch the app. Fall back to Claude Code's
built-in `run` skill otherwise *(Claude Code only — skip on other agents)*;
there is no user-scope `verify` skill.

**3f. Sanity sweep for unintended damage.** Read `git diff main...HEAD`.
Anything outside the change's stated scope — revert that hunk or stop and ask. Watch for: unintended dependency bumps, removed tests, weakened
assertions, suppressed warnings, silently-broadened exception handlers,
`.gitignore` edits. Then run the resting check: fleet-config's `skills/_lib/resting_check/check.py .` (its `.venv` Python)
and answer its four questions (fleet-config's `docs/skills/resting-check.md`);
fix each `yes` now, or carry it into the PR's `**Resting check:**` line with why it stays.

**3g. Self-critique pass.** 30 seconds: "what would a senior, perfectionist
reviewer reject?" (scaffolding `CLAUDE.md` Senior-dev check). Fix anything
obvious *now* — the reviewer in this run is you.

**If anything in 3a–3g fails — stop.** Report the failure, leave the branch
in place, let the user inspect. Do **not** continue to 3h or Phase 4; do
**not** soft-pass with caveats.

**3h. Independent review — a fresh agent with no memory of the build.** Only
reached once 3a–3g are all green. Self-review (3a–3g) is the same context that
wrote the code and cannot be the last checkpoint before a merge with no human
in the loop. Per the fleet's
[independent-review-gate convention](E:/automation/fleet-config/docs/standards/independent-review-gate.md)
(fleet-config#408), with **stop-and-report** failure handling (not
`cleanup-fleet-all.js`'s retry-then-escalate — a human is present to decide on
a retry).

Spawn a genuinely fresh independent context through the capability contract. Claude: fresh `Agent`/`Task` type, never fork; Codex native collaboration: `fork_turns: "none"`. If no fresh spawn exists, stop at review-ready and request an independent human or separately launched reviewer; serial self-review does not satisfy this gate. Brief it with only the issue number, branch name and repo path, plus these review duties; collect and validate its terminal verdict before shipping:

1. **Fetch the issue's acceptance criteria itself** — `gh issue view <N> --json number,title,body,labels,comments` (comments
   included; a newer comment beats the body) —
   never trust this run's own restatement of them.
2. **Read the diff** against the base branch — `git diff <main>...<branch>`.
3. **Independently re-run the project's verification gate** (`gate_evidence.py run --flake-check`:
   without the mark it refuses a tree already gated) — never trust
   Phase 3's report of PASS; a fresh `PASS` from a fresh run is the only
   trustworthy signal.
4. **Judge** whether the diff plausibly and reasonably satisfies the fetched
   acceptance criteria **and** conforms to the repo's own `CLAUDE.md`
   conventions — not just "did the gate pass". Lenient by default (per
   `docs/standards/independent-review-gate.md`): fail only on something a human reviewer
   would actually reject (gate genuinely fails, diff doesn't touch what the
   issue asked for, obvious bug) — never style preference.
5. Report a schema-validated verdict: `pass: boolean`, `feedback: string`
   (always filled in, briefly even on a pass), and `criteria`: one
   `{criterion, proof_location, verdict, evidence}` per fetched acceptance
   criterion (fleet-config#958) — `proof_location` `DIFF` / `CROSS-REPO` /
   `EXTERNAL`, `verdict` `DONE` / `NOT DONE` / `UNVERIFIABLE`. `pass: true`
   requires zero `NOT DONE`; an `UNVERIFIABLE` item is never counted as
   satisfied — Phase 5's report lists each one. Leniency on style and
   convention judgment is unchanged; this tightens only the accounting.
   Also `unrequested`, required (empty when none): one `{location,
   description}` per hunk adding behaviour no fetched criterion or issue
   comment asked for. It never fails the review; Phase 5 and the PR body list it.

**On `pass: false` — stop and report.** Surface the reviewer's `feedback`
verbatim, leave the branch as-is, let the user decide retry / adjust scope /
abandon. **Do not** auto-retry the build and do **not** continue to Phase 4 on
a rejected verdict — that silent-second-round shape is `cleanup-fleet-all.js`'s
job, not this one.

### Phase 4 — Ship (delegates to `/issue-finish`)

Only reachable on a fully-green Phase 3 (3a–3h, including the independent
review's `pass: true`). Once there, run the full **`/issue-finish` skill**
(`skills/issue-finish/SKILL.md`, steps 1 through 8) verbatim — acceptance
re-confirmation, README + `/docs-shots` visual-docs (step 2b), the
consolidated verification gate, `/e2e` (step 3c), push + PR, the
CI-advisory/checkout-mode-aware merge and land, the tray restart, and the
deploy-coverage liveness check (step 6b). Delegate rather than restate: a duplicated copy drifted stale and skipped
steps 2b and 6b on every YOLO run touching either surface (fleet-config#728).

Three YOLO-specific deltas on top of the delegated steps:

- **`/issue-finish` step 4's PR body carries Phase 3's validation, not just
  the gate result** — the **Validation** section names what Phase 3 ran
  (including the reproduction proof for a bug fix and the 3h independent
  review's verdict and each `unrequested` entry), not only the consolidated
  verification gate.
- **Step 3b (UX-conformance) is already satisfied by Phase 3e above** — do not
  re-run `ux_surface.py check` or re-screenshot in this phase; any drift was
  already fixed and the text-only conformance line already belongs in the PR
  body from step 4. Still re-run `ui_proof check . --pr <PR>` just before the
  merge, and stamp and send the `.proof/<PR>` page after it.
- **Skip `/issue-finish`'s own step 8 Telegram ping** — Phase 5 below sends a
  single `--kind yolo` ping instead, so the run produces exactly one
  completion notification, not two.

### Phase 5 — Final report

Single concise summary:
- Issue number + title + URL
- Branch name + merge commit SHA
- Validation: which Phase 3 gates ran and their results (one line each),
  **plus the 3h independent-review verdict** (`pass: true` + a one-line
  summary of the reviewer's `feedback`, and each `UNVERIFIABLE` criterion
  listed on its own line, and each `unrequested` entry on its own line)
- PR URL
- Build line from the version endpoint (if the project has one)
- Live tray status (if applicable)
- **Work-summary** — run `E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/hooks/work_summary.py --pr
  <PR_URL>` and paste its output verbatim as plain markdown, **never inside a
  code fence** (a chat renderer shows a fenced table as literal `|` text): the roll-up (`📊 +N −M · K files` +
  new/changed/deleted buckets) and the churn-sorted per-file table. Deterministic
  from `gh`; prints nothing on a `gh` error, so skip it if empty. The same
  roll-up rides the Phase 5 ping below — don't hand-assemble it.

Then fire the single completion ping with the deterministic helper — canonical
format, real PR title + URL from `gh`:

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/hooks/notify_complete.py --kind yolo --issue <N> --pr <PR> --pr-url <PR_URL>
```

`<PR_URL>` is the full PR URL (e.g. `https://github.com/owner/repo/pull/31`) —
pass the one already on hand from `gh pr create`/`gh pr view` (keeps the
lookup CWD-independent for subagents). Silent no-op if no chat is configured;
always exits 0 — never blocks or delays the finish.

**`notify_complete.py` is the ONLY sanctioned way to send this ping — never use an MCP chat tool to find a chat or post it, and a silent no-op is correct, not a bug to route around.** Why: [notify-ping](E:/automation/fleet-config/docs/operations/notify-ping.md).

## Notes on safety

- "Approval gate" (skipped) = the plan-mode pause vetting *approach* before
  code is written; "validation gate" (not skipped) = what proves the code
  *works* — don't conflate them.
- Tempted to weaken Phase 3 to keep the run moving? That's not YOLO — stop and
  ask the user.
- The tray restart is what makes "merged" mean "live"; a run that merges but
  leaves the tray on the previous build is not finished.
