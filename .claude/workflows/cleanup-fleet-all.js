export const meta = {
  name: 'cleanup-fleet-all',
  description: 'Build, independently validate, ship and tear down fleet cleanup issues across all nine queued audit buckets — one bucket at a time, one repo at a time, with a bounded build/validate retry loop',
  phases: [
    { title: 'Build' },
    { title: 'Validate' },
    { title: 'Execute' },
    { title: 'Teardown' },
  ],
}

// See fleet-config/.claude/skills/cleanup-fleet-all/SKILL.md for the invoking
// skill and the "decision gate" rationale (fleet-config plan tingly-kindling-crayon).
// Optional native Workflow specialization; without that tool, the interactive
// skills/_lib/cleanup_workflow.cjs bridge evaluates these same decisions and
// emits requests for fresh workers via docs/agents/workflow-capabilities.md.
// This script owns zero Bash/filesystem access by design — every repo-mutating
// action happens inside a spawned agent, never here. The gate below is a fixed
// lookup on each agent's own schema-validated verdict, not a re-interpretation
// of their reasoning.
//
// STRICT SERIALITY. One bucket at a time, and one issue at a
// time inside it. The 2026-07-30 run fanned every repo in a bucket out with
// `parallel(...)`; combined with an escalation path that never tore anything
// down, that produced 11 simultaneous stray worktrees, two primaries left off
// `main`, and a fleet Roberto had to wipe by hand the next morning. Serial lanes
// bound the blast radius to exactly one repo: at most one worktree can exist at
// any instant, so a lane that cannot be returned to clean is one command to
// recover, not eleven.
//
// TERMINAL TEARDOWN. Teardown is not the escalation path's job, it is the last
// step of *every* lane — merged, escalated, or failed alike. A lane is only
// finished once its repo is verified back on a clean default branch with no
// worktree and no leftover branch.
//
// HALT ON RESIDUE. If teardown cannot get a repo back to clean, the run stops
// there rather than starting the next lane. Continuing past an unclean lane is
// precisely how one forgotten worktree became a cascade.
//
// REPORTED BUT NOT HALTING. Three conditions found on
// 2026-08-01 are real, must reach a human, and are *not* residue: a stale
// `.git/index.lock` left by a crashed git (which silently blocks every pull, so
// a later verification reads a stale working copy and calls shipped work
// missing), a primary many commits behind `origin/main` (clean is not current),
// and an empty `<repo>-wt-<N>` shell pinned by exited-but-still-handled WebKit
// process objects on a host that has not rebooted (inert, undeletable until
// reboot, and it halted four runs in one day). Teardown reports all three; only
// `residue` gates the run.
//
// FOREIGN WORKTREES DEFER, NEVER HALT. Pre-flight skips a
// repo that already holds a worktree, but one can appear mid-run: on
// 2026-09-27 a chief-dispatched lane created one ~10 minutes in, and the next
// teardown in that repo read it as this run's residue and halted with 41
// issues unstarted. Teardown now classifies extra worktrees with
// skills/_lib/worktree_residue.py against everything this run created
// (`ownWorktrees` below: every lane's reported worktree and branch, plus
// `<repo>-wt-<N>` for every issue the run holds in that repo). Only a foreign,
// clean, provably merged one passes -- reported in `foreignWorktrees`, and
// the rest of that repo's issues go to `deferred` for the retry pass. The
// run's own leftover, and any dirty or unmerged foreign one, still halts.

const MAX_ROUNDS = 2

// The wall-clock window. A workflow script cannot read a
// clock (Date.now() throws, it would break resume), so before each lane a gate
// agent reads skills/_lib/scheduled/run_window.py and this script acts only on the
// verdict. Only 'open' starts a lane: 'closed' is the window ending, anything
// else is a window that could not be read, which stops the run the same way
// but under its own name rather than passing as open.
const WINDOW_GATE_SCHEMA = {
  type: 'object',
  required: ['window'],
  properties: {
    window: { type: 'string', enum: ['open', 'closed', 'unarmed', 'unknown'] },
    detail: { type: 'string' },
  },
}
const WINDOW_GATE_ATTEMPTS = 2

function windowGatePrompt() {
  return `Read the run's wall-clock window and report it. Run exactly this and read its output:

E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/scheduled/run_window.py check

Report "window" as the WINDOW= value verbatim (open, closed, unarmed or unknown) and put the REMAINING_SECONDS= line in "detail". If the command failed or printed no WINDOW= line, report unknown — never guess open. Change nothing, touch no repo, post nothing.`
}

// { state: 'open' | 'closed' | 'unknown', detail }. A gate agent that died, or
// answered unarmed (the run armed a window, so a missing one is a lost fact),
// is asked once more and then reads as unknown.
async function windowState(issue) {
  let detail = 'gate agent returned no result'
  for (let attempt = 1; attempt <= WINDOW_GATE_ATTEMPTS; attempt++) {
    const g = await agent(windowGatePrompt(), {
      phase: 'Build',
      label: `window:gate:${issue.repo}#${issue.number}`,
      schema: WINDOW_GATE_SCHEMA,
    })
    if (g && g.window === 'open') return { state: 'open', detail: g.detail }
    if (g && g.window === 'closed') return { state: 'closed', detail: g.detail }
    if (g) detail = `gate reported ${g.window}${g.detail ? ` (${g.detail})` : ''}`
  }
  return { state: 'unknown', detail }
}

// How a lane ended. Every reader and writer of a lane's status names one of these.
const LANE_STATUS = Object.freeze({ MERGED: 'merged', ESCALATED: 'escalated', FAILED: 'failed' })

const BUILD_RESULT_SCHEMA = {
  type: 'object',
  required: ['status', 'verification'],
  properties: {
    status: { type: 'string', enum: ['built', 'failed'] },
    branch: { type: 'string' },
    worktree: { type: 'string' },
    verification: { type: 'string', enum: ['PASS', 'FAIL', 'SKIPPED'] },
    retryable: { type: 'boolean' },
    reason: { type: 'string' },
    summary: { type: 'string' },
    // The orchestrator's own step-5 pre-dispatch check can
    // still miss a closure that happens mid-run, hours into a serial sweep.
    // /issue-start's own "closed → stop" check is the last line of defense,
    // and this flag is how that specific reason reaches teardown -- so it can
    // skip the "unattended lane escalated" comment, which reads as confusing
    // noise on a thread that is already resolved.
    alreadyClosed: { type: 'boolean' },
  },
}

const VALIDATE_RESULT_SCHEMA = {
  type: 'object',
  required: ['pass', 'feedback', 'verification', 'unrequested'],
  properties: {
    pass: { type: 'boolean' },
    feedback: { type: 'string' },
    verification: { type: 'string', enum: ['PASS', 'FAIL'] },
    // structural-gate's verbatim `STRUCTURAL=` line, recurring issues only.
    structural: { type: 'string' },
    // Behaviour the diff adds that no criterion or issue comment asked for.
    // Required (an empty array is the "found none" answer) so a reviewer cannot
    // skip the question; entries are reported, never a reason to fail the lane.
    unrequested: {
      type: 'array',
      items: {
        type: 'object',
        required: ['location', 'description'],
        properties: { location: { type: 'string' }, description: { type: 'string' } },
      },
    },
  },
}

// Two ship-gate invariants no JSON-schema `enum`/`required` above can express
// a self-contradictory agent reply must never let a lane
// ship. This script is the decision source both the native Workflow path and
// the interactive skills/_lib/cleanup_workflow.cjs bridge execute, so enforcing
// them here covers both. Before, only the bridge checked them, which let the
// native path ship a `pass: true` / `verification: FAIL` verdict. The bridge
// keeps its own fail-loud rejection of a contradictory replayed result on
// purpose (it has no shared module to import this from); keep the two
// conditions identical.
function inconsistentBuild(build) {
  return build.verification === 'PASS' && build.status !== 'built'
}

function inconsistentValidate(verdict) {
  return verdict.pass && verdict.verification !== 'PASS'
}

// A recurring bucket's cleanup must also ship a structural
// check, judged by `audit_issue.py structural-gate`. Recurrence is read here
// from the issue body's stamp, the same way `recurrence_state_of` reads it, so
// the model never decides whether the gate applies. This matches the stamp
// anywhere in the body, wider than the helper's top-of-body read, so a
// mismatch can only make the validator run a gate that answers `n/a`, never
// skip one that would fail. `unknown` never gates; it is reported instead.
function recurrenceOf(issue) {
  const m = /<!--[ \t]*audit-recurrence:[ \t]*state=([\w-]+)/.exec(issue.body || '')
  if (!m || m[1] === 'not-recurring') return 'not-recurring'
  return m[1] === 'recurring' ? 'recurring' : 'unknown'
}

// A pass must also carry the check's scope (`SCOPE=`), and a generalizable
// one its rule name, so a gate line without them never ships.
function structuralBlocked(issue, verdict) {
  if (recurrenceOf(issue) !== 'recurring') return false
  const line = (verdict.structural || '').trim()
  if (/^STRUCTURAL=n\/a(\s|$)/.test(line)) return false
  return !/^STRUCTURAL=pass\s.*\bSCOPE=(repo-specific|scaffold-owned|n\/a|generalizable\s+NAME=\S+)(\s|$)/.test(line)
}

// The post-flight promotion the invoking skill files (`audit_issue.py
// promote-check`): only a merged lane whose gate line says SCOPE=generalizable.
// `repoPr` is null when the PR number cannot be read from the lane's `pr`; the
// skill reports that as PROMOTION=unknown rather than skipping it.
function promotionOf(lane) {
  const line = lane.status === LANE_STATUS.MERGED ? (lane.structural || '').trim() : ''
  const name = /\bSCOPE=generalizable\s+NAME=(\S+)/.exec(line)
  const path = /\bPATH=(\S+)/.exec(line)
  if (!/^STRUCTURAL=pass\s/.test(line) || !name || !path) return null
  const pr = /(\d+)\D*$/.exec(String(lane.pr || ''))
  return { repo: lane.issue.repo, issue: lane.issue.number, name: name[1], path: path[1], repoPr: pr ? `${lane.issue.repo}#${pr[1]}` : null }
}

const EXECUTE_RESULT_SCHEMA = {
  type: 'object',
  required: ['result'],
  properties: {
    result: { type: 'string', enum: ['MERGED', 'FAILED'] },
    pr: { type: 'string' },
    mergeSha: { type: 'string' },
    reason: { type: 'string' },
    // land-primary's RESTORED_UNTRACKED=/KEPT_ASIDE= lines, verbatim: live
    // files the merge untracked, kept through the fast-forward.
    restoredUntracked: { type: 'string' },
  },
}

// The last four properties are *reported*, never gating: a
// stale index.lock, a primary behind origin, and inert zombie-pinned empty
// shells are all real conditions a human must see, and none of them is residue
// in the worktree/branch sense. They deliberately do not feed the halt gate in
// processIssue -- only `residue` does. Each has an explicit `unknown` member
// because a probe that could not establish its fact must say so rather than
// fold into the passing value (global CLAUDE.md: an unestablished fact is its
// own state, never the passing one).
const TEARDOWN_RESULT_SCHEMA = {
  type: 'object',
  required: ['residue', 'detail'],
  properties: {
    residue: { type: 'string', enum: ['CLEAN', 'RESIDUE'] },
    detail: { type: 'string' },
    commented: { type: 'boolean' },
    wipSha: { type: 'string' },
    indexLock: { type: 'string', enum: ['none', 'stale', 'live-held', 'unknown'] },
    indexLockDetail: { type: 'string' },
    behindOrigin: { type: 'string', enum: ['current', 'fast-forwarded', 'unknown'] },
    behindOriginDetail: { type: 'string' },
    zombieShells: { type: 'string' },
    foreignBranches: { type: 'string' },
    foreignWorktrees: { type: 'string' },
    restoredUntracked: { type: 'string' },
  },
}

// Every dispatched agent gets these two rules verbatim. Both are live-incident
// scars, not style preferences.
const ISOLATION_RULES = `HARD RULES — both are live-incident scars, never work around them:

- **Never work a primary checkout.** Build in an isolated sibling worktree, always, for every repo. \`/issue-start\` claims the primary whenever nothing else holds the claim, but a *running* app is not a claim holder: on 2026-07-30 a build agent legitimately won MODE=primary in E:\\automation\\app-launcher and live-edited the files the running launcher webapp was serving, breaking it mid-run. Force worktree mode explicitly:
  \`E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/worktree_claim.py acquire E:\\automation\\<repo> --issue <N> --force-worktree\`
  then \`setup-worktree\` and \`cd\` into the printed \`WORKTREE=\` path before doing anything else. Everything after that — /issue-start, the build, the gate — happens inside the worktree.
- **A live-e2e guard refusal is a hard STOP.** If a repo's test suite refuses to run because a live instance is up, report that and stop. Setting \`E2E_LIVE=1\` or any equivalent override is FORBIDDEN for every agent; e2e never targets a live production instance.`

function buildPrompt(issue, priorFeedback) {
  const retryNote = priorFeedback
    ? `\n\nThis is a retry on the same branch, in the same worktree. Your previous attempt was rejected:\n"${priorFeedback}"\nFix this specific problem — do not start over from scratch.`
    : ''
  const structuralNote = recurrenceOf(issue) === 'recurring'
    ? `\n\nThis issue's audit bucket is **recurring** (findings in two consecutive audits), so fixing the findings is not enough: also ship one structural check that would have caught this class of finding (a lint rule, a static test, a ratchet), and declare it on its own line in a commit body on the branch: \`Structural-check: <repo-relative path of that check>\`. Prove it fails on the pre-fix code if you can. If no check can encode the class, write \`Structural-check: not encodable: <why, at least 8 words>\` instead. A real check also needs its scope on another commit-body line: \`Structural-scope: repo-specific: <why only this repo needs it, at least 8 words>\`, or \`Structural-scope: generalizable: <rule-name>\` when every fleet repo could carry the same rule (one identifier, e.g. \`no-raw-sql\`; a merged generalizable check files a project-scaffolding promotion issue). A check that is a scaffold-published component, or that only switches on an existing \`[conventions_ratchet]\` rule, needs no scope line: the gate decides that itself. The validator runs \`audit_issue.py structural-gate\` on the branch, and a missing or invalid declaration rejects it (fleet-config#1520).`
    : ''
  return `You are building GitHub issue #${issue.number} in the ${issue.repo} repo, then STOPPING before shipping it. Repo root: E:\\automation\\${issue.repo}. You are the only agent touching this repo right now.

${ISOLATION_RULES}

1. Force worktree mode and create the worktree per the isolation rules above, then \`cd\` into it.
2. Invoke /issue-start ${issue.number} now — handles pre-flight, issue read, CLAUDE.md read, main sync, branch cut, hand-off to fast-mode implementation. It will see it is already in a worktree; do not let it move you back to the primary.
   If /issue-start's own pre-flight reports the issue is already closed, STOP immediately — do not force scope onto a closed issue. Report status: "failed", verification: "SKIPPED", retryable: false, reason: "issue already closed", and alreadyClosed: true, then skip straight to the report at the end (do not attempt steps 3-4).
3. Build the change.
4. Run the project's verification gate per its CLAUDE.md (e.g. \`C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -File scripts/verify-before-ship.ps1\`). It must exit 0. If the project has no checker, say so explicitly in your report and treat verification as SKIPPED, not PASS.
5. If your change untracks a file — \`git rm --cached\`, a rename to \`.sample\`, or a \`.gitignore\` line over a tracked path — name each path in \`summary\`. Every checkout that pulls it would lose its live copy; the ship step preserves them and the PR body must say so (fleet-config#1086).
6. Commit your work on the branch — \`git add\` the files you changed and \`git commit\` them (conventional \`type: subject\` message, no AI-attribution trailer). Your handoff artefact is a **committed branch**, not a dirty working tree: uncommitted work has no SHA, so an escalation or a crash between here and the next agent loses it outright instead of parking it recoverably in the reflog (fleet-config#641). If you genuinely changed nothing, commit nothing and say so — a clean tree with no new commits is a valid report, a dirty tree never is.
7. STOP. Do NOT push, open a PR, merge, or run /issue-finish — a separate agent validates this before anything ships. "Do not ship" does not mean "do not commit": step 6 is required, and only the four actions named here are forbidden.${structuralNote}${retryNote}

Issue #${issue.number}: ${issue.title}
The full issue text is already read by /issue-start. If needed, fetch the current text with \`gh issue view ${issue.number} --repo ferraroroberto/${issue.repo}\`.

Report via the required schema, including \`branch\` and the absolute \`worktree\` path you worked in (a later agent needs it to tear down; report it even when the build failed, and report an empty string only if no worktree was ever created). If verification is FAIL or SKIPPED, judge \`retryable\` yourself: true only if a second attempt has a real chance of fixing it (e.g. a straightforward bug in your own change); false for anything structural (no verification gate exists for this repo, the issue itself is unclear or unreproducible, or the real scope is bigger than one retry can close).`
}

// An instruction-file rewrite can pass every repo gate while
// silently dropping a directive, so a prompt-drift lane's validator also runs
// /context-purge's preservation harness. A failure here is a rejection like any
// other: the fixed gate below retries once, then escalates.
function preservationStep(bucket) {
  if (bucket !== 'prompt-drift') return ''
  return `
7. This is a \`prompt-drift\` lane, so it also carries a preservation gate that the leniency rule below does not soften. From the worktree root run \`E:/automation/fleet-config/.venv/Scripts/python.exe E:/automation/fleet-config/.claude/skills/context-purge/check.py --base origin/<default-branch>\`. Any \`FAIL\` line or exit code other than 0 (exit 3 is UNKNOWN: the diff could not be taken) → \`pass: false\`, quoting the failing lines as feedback. Then, for each instruction file the diff edited, list the directives in its old text (every rule, prohibition, path, command, threshold and quoted trigger) and confirm the new text still discharges each; an undischarged directive → \`pass: false\` naming it.`
}

// The script, not this agent, decides whether the line
// gates (`structuralBlocked`); the agent only runs the helper and reports.
function structuralStep(issue, bucket) {
  if (recurrenceOf(issue) !== 'recurring') return ''
  const n = bucket === 'prompt-drift' ? 8 : 7
  return `
${n}. This issue's bucket is **recurring**, so it also carries a structural gate that the leniency rule below does not soften. Write the current issue body to a file outside the worktree (\`gh issue view ${issue.number} --repo ferraroroberto/${issue.repo} --json body --jq .body\` into a file under your temp directory), then from the worktree root run \`E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/audit_issue.py structural-gate --repo-path . --base origin/<default-branch> --issue-body-file <that file>\`. Copy its one \`STRUCTURAL=\` line verbatim into \`structural\`, including its \`SCOPE=\` and \`NAME=\` fields. \`STRUCTURAL=fail\` or \`STRUCTURAL=unknown\` → \`pass: false\`, quoting the line and telling the builder what it names: a missing \`Structural-check:\` line (a path in the diff, or \`not encodable: <why, at least 8 words>\`), or \`REASON=no-scope\`, a missing \`Structural-scope: repo-specific: <why>\` or \`Structural-scope: generalizable: <rule-name>\` line. Leniently, also check that a declared check would fail on the pre-fix code, and that a declared scope is plausible (a generalizable rule another repo could really carry, a repo-specific reason that holds); mention either in feedback if not, but do not fail on that judgement alone.`
}

function validatePrompt(issue, build, bucket) {
  return `You are independently validating GitHub issue #${issue.number} in the ${issue.repo} repo. It was built in the worktree ${build.worktree || `E:\\automation\\${issue.repo}-wt-${issue.number}`}, on branch ${build.branch}. You did NOT write this change — you have no memory of building it, review it fresh and adversarially, but leniently.

${ISOLATION_RULES}

1. \`cd\` into that worktree (never the primary checkout at E:\\automation\\${issue.repo}) and confirm you're on branch ${build.branch}.
2. Check the handoff is committed: \`git status --porcelain\` must be empty. If it is not, the build agent left its work in a dirty tree — stop reviewing and report \`pass: false\` with feedback "uncommitted changes at handoff — commit your work on the branch before stopping". This is the one lane-boundary assertion the leniency rule below does not soften; absorbing it silently is what let it recur (fleet-config#641). Judge the **tree**, not the commit count: a build that legitimately changed nothing leaves a clean tree with no commits ahead, and that is not a failure.
3. Fetch the current issue text with \`gh issue view ${issue.number} --repo ferraroroberto/${issue.repo}\` and use it as the acceptance-criteria source.
4. Read the diff against the repo's default branch (e.g. \`git diff origin/main...${build.branch}\`).
5. Independently re-run the project's verification gate yourself per its CLAUDE.md — do not just trust the builder's report of PASS. When it runs through gate_evidence.py, add \`--flake-check\` to \`run\`: without it a tree the builder already gated is refused (exit 6), which is not a red gate.
6. Judge whether this diff plausibly and reasonably addresses the fetched acceptance criteria. Also list in \`unrequested\` each hunk that adds behaviour no criterion or issue comment asked for, as \`{location, description}\` (file or hunk, one line); an empty array when there is none. Entries are reported to the owner and never fail the review on their own.${preservationStep(bucket)}${structuralStep(issue, bucket)}

Issue #${issue.number}: ${issue.title}

Be LENIENT — this is a sanity check that a human reviewer would rubber-stamp, not a nitpicky code review. Default to pass=true unless something is clearly broken, incomplete, or wrong (verification actually fails, the diff doesn't touch what the issue asked for, an obvious bug). Never fail an issue over style preferences, naming, or anything you'd only raise as an optional PR comment.

Report via the required schema. Always fill in \`feedback\` — briefly even on a pass — since a rejection's feedback is fed verbatim to the next build attempt.`
}

function executePrompt(issue, build, verdict) {
  const unrequested = verdict.unrequested || []
  const unrequestedSection = unrequested.length
    ? `\n   The PR body must carry an \`## Unrequested behaviour\` section listing the validator's findings verbatim, one \`location — description\` line each: ${unrequested.map(u => `${u.location} — ${u.description}`).join('; ')}`
    : ''
  const structuralSection = recurrenceOf(issue) === 'recurring'
    ? `\n   The PR body must carry a \`## Structural check\` section: the branch's \`Structural-check:\` and \`Structural-scope:\` commit line(s), copied verbatim, and the validator's gate line with its \`SCOPE=\` \`${verdict.structural}\` (fleet-config#1520).`
    : ''
  return `You are shipping an already-built, already-validated GitHub issue #${issue.number} in the ${issue.repo} repo, on branch ${build.branch}, in the worktree ${build.worktree || `E:\\automation\\${issue.repo}-wt-${issue.number}`}. You are the only agent touching this repo right now.

${ISOLATION_RULES}

1. \`cd\` into that worktree, confirm you're on branch ${build.branch}.
2. Run the /issue-finish flow for this branch as an unattended finish (its step-1 acceptance audit runs \`tally --unattended\`; ACCEPTANCE=blocked is a FAILED ship, report it): push, gh pr create, CI-advisory wait (unless the diff is provably CI-unrelated per /issue-yolo's rule), then merge + land per /issue-finish step 5's WORKTREE branch — you are in a worktree, so \`gh pr merge <PR> --squash\` with NO --delete-branch (it fails its local half) and NO \`git checkout main\`; then remove-worktree, then \`worktree_claim.py land-primary <repo> ${issue.number}\`, then delete the branch refs explicitly. Report its PRIMARY=live/PRIMARY=stale line — a merged PR that never reached the primary is not live. If land-primary also printed \`RESTORED_UNTRACKED=\` or \`KEPT_ASIDE=\` lines (live files the merge untracked, kept through the fast-forward — fleet-config#1086), copy them verbatim into \`restoredUntracked\`; a \`KEPT_ASIDE\` file is only in its stash dir and needs a human. Tray restart per the repo's CLAUDE.md. /issue-finish owns the worktree teardown for a successful ship — let it run its own teardown rather than hand-rolling one.${structuralSection}${unrequestedSection}
3. Fire the /issue-finish completion ping via notify_complete.py --kind finish — do NOT use any MCP chat tool to pick a channel yourself, the helper resolves it from projects.toml.

If anything fails, do not force it through — leave the branch and PR (if any) as-is and report FAILED with the reason. Never guess-fix a shipping failure. A dedicated teardown agent runs after you either way.

Report via the required schema.`
}

// The terminal step of every lane. The durable artifact of a
// lane that did not ship is the GitHub issue plus a comment on it, never a
// branch or a worktree left lying around for a human to find days later.
function teardownPrompt(issue, lane, own) {
  const wt = lane.worktree || `E:\\automation\\${issue.repo}-wt-${issue.number}`
  const ownArgs = [
    ...own.paths.map(p => `--own-worktree '${p}'`),
    ...own.branches.map(b => `--own-branch '${b}'`),
  ].join(' ')
  const shipped = lane.status === LANE_STATUS.MERGED
  const commentStep = shipped
    ? `1. No issue comment needed — this one merged (${lane.pr || 'PR recorded'}).`
    : lane.alreadyClosed
    ? `1. No issue comment needed — the issue was already closed by the time /issue-start reached it (fleet-config#623). Posting an "unattended lane escalated" comment on an already-resolved thread is confusing noise, not a useful record; just tear the workspace down below.`
    : `1. Post a \`gh issue comment ${issue.number} --repo ferraroroberto/${issue.repo}\` recording, in plain prose (no hard-wrapped paragraphs, no AI attribution): that an unattended /cleanup-fleet-all lane ended as **${lane.status}** after round ${lane.round}; the verbatim reason below; and — only if branch \`${lane.branch}\` has commits ahead of the default branch — that WIP SHA plus a note that the branch and worktree were torn down and the commit is recoverable from the reflog for ~90 days. This comment is the durable record; the branch is not.

   Reason to quote verbatim: "${(lane.reason || 'no reason reported').replace(/"/g, "'")}"`

  return `You are the teardown agent for GitHub issue #${issue.number} in the ${issue.repo} repo (${issue.title}). An unattended /cleanup-fleet-all lane just finished with status **${lane.status}**. Your only job is to leave this repo in exactly the state a human would want to find it in tomorrow morning, and to report honestly whether you achieved that.

Repo primary: E:\\automation\\${issue.repo}. Lane branch: ${lane.branch || '(none — build never cut one)'}. Lane worktree: ${wt}

${commentStep}
2. If a PR was opened for this branch and is still OPEN, leave the remote branch and the PR alone (deleting the branch would orphan the PR) — say so in \`detail\`. Otherwise, delete the remote branch if it exists: \`git push origin --delete ${lane.branch || '<branch>'}\`.
3. Tear down the worktree — always via the helper, never by hand (\`rm -rf\` on a worktree whose \`.venv\` is a junction destroys the primary's real venv):
   \`E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/worktree_claim.py remove-worktree ${wt}\`
   It is safe and idempotent if the worktree is already gone (a merged lane's /issue-finish removes its own).
4. Release the claim (idempotent, harmless if never held):
   \`E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/worktree_claim.py release E:\\automation\\${issue.repo}\`
5. From the primary checkout, delete the local lane branch if it still exists (\`git branch -D ${lane.branch || '<branch>'}\`) and make sure the primary is on its default branch, clean.
6. VERIFY — do not assume any of the above worked. Run all six checks in the primary checkout and read the output. Checks 1–4 decide \`residue\`; checks 5 and 6 are **reported and never halt the run**.

   **Check 1 — worktree registration.** Classify every registered worktree past the primary against everything this run created. Its worktree paths and branches are passed in below; do not add or drop any:
   \`E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/worktree_residue.py classify E:/automation/${issue.repo} ${ownArgs}\`
   It prints one \`WORKTREE=… BRANCH=… CLASS=… REASON=…\` line per extra worktree, then \`VERDICT=\`. Take its verdict as given; do not re-judge a CLASS by your own reading.
   - \`VERDICT=clean\` → the primary only. Passes.
   - \`VERDICT=foreign-deferred\` → passes check 1. Every extra worktree is someone else's (it matches none of this run's paths or branches), clean, and its HEAD is proven merged into the default branch. Pre-flight defers any repo already holding a worktree, so this one appeared mid-run. On 2026-09-27 a chief-dispatched lane created one about ten minutes into the run; the old "primary only" rule read it as this run's residue, and the run halted with 41 issues unstarted (fleet-config#1077). Copy every \`WORKTREE=\` line into \`foreignWorktrees\` verbatim and write nothing else there -- leave it empty when there is none, never "None" or a check summary (the script defers only on a \`WORKTREE=\` line, fleet-config#1453); the decision script defers this repo's remaining issues to the retry pass. **Never remove, prune or otherwise touch it**: it is not this run's.
   - \`VERDICT=residue\` → RESIDUE: your own leftover (\`CLASS=own\`), or a foreign worktree that is dirty (\`foreign-dirty\`) or not proven merged (\`foreign-unmerged\`). Quote the \`WORKTREE=\` lines in \`detail\`. Leave foreign ones exactly as they are.
   - \`VERDICT=unknown\`, or the command could not run → RESIDUE, never a pass. Quote its output in \`detail\`.

   **Check 2 — leftover sibling directory.** \`ls -d /e/automation/${issue.repo}-wt-* 2>/dev/null\`. Glob **only this lane's own repo name**, exactly as written — never a fleet-wide \`/e/automation/*-wt-*\`. Sweeps run concurrently across repos, so a fleet-wide glob makes this lane report another repo's in-flight worktree as its own residue; that happened on 2026-08-01 (app-launcher#709's lane flagged home-automation's live worktree). Keep it repo-scoped; this is not a thing to "simplify" later.

   A hit whose path check 1 printed as \`CLASS=foreign-merged\` is that same foreign worktree and passes check 2. It is still registered, so the zombie-shell conditions below do not apply to it. Any other hit is **residue by default**. It is not residue only when all five conditions below hold, each proved by running the command and reading its output — never inferred:

   1. **Empty** — zero children, recursively: \`find '<path>' -mindepth 1 -print -quit\` prints nothing.
   2. **A real directory, not a reparse point/junction** — read the attribute bit explicitly: \`C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -Command "(Get-Item -Force '<path>').Attributes"\` must not contain \`ReparsePoint\`. Do not infer this from the listing.
   3. **Git has already deregistered it** — the path is absent from check 1's \`git worktree list\` output.
   4. **No live holder** — \`E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/dir_holders.py check '<path>'\` prints \`STATUS=CLEAR\` with \`LIVE=0\`. \`STATUS=LIVE\` means a running process names this path (each holder's pid and command line are printed, so you can say *which*) — residue. \`STATUS=UNKNOWN\` means the probe could not run — also residue, because an unestablished condition is never a pass.

      This probe is deliberately **repo-agnostic**: it runs from fleet-config's own venv against the Windows process table and needs nothing whatsoever from the target repo — no \`tests/e2e/\`, no Playwright, no venv. The old requirement was the repo's own \`tests/e2e/_browser_sweep.py\`, which exists in **4 of 14 fleet repos**; in the other ten this condition was unprovable by construction, so every leftover directory was guaranteed RESIDUE and guaranteed to halt the run whatever was actually in it — the exception written to stop inert shells halting runs only worked where a Playwright sweeper happened to ship (fleet-config#571). Where \`tests/e2e/_browser_sweep.py\` *does* exist it is still the better instrument for classifying leaked browser helpers and running it as well is welcome; its **absence** proves nothing either way.
   5. **The helper was still run and still refused** — \`worktree_claim.py remove-worktree '<path>'\` (step 3) was actually executed against this path and did not remove it.

   Why the exception exists: on a Windows host that has not rebooted since an e2e run leaked WebKit helpers, those helpers exit and Windows keeps their *process objects* alive while any handle to them remains. The empty directory shell they pin cannot be deleted, renamed, or moved until reboot. It holds nothing, is git-deregistered, is not a junction, and is inert. Treating it as residue halted four separate runs in one day.

   Any one of the five unestablished — a non-empty directory, a junction, a still-registered worktree, a \`STATUS=LIVE\` holder, or a probe that could not run at all (\`STATUS=UNKNOWN\`: a crash, no PowerShell, unreadable output) — makes this **RESIDUE**. An unverifiable state is residue, never a convenient pass.

   **Zombies cannot be attributed to a directory, and nothing here asks you to.** An exited process is absent from the process table entirely and reports \`cwd=<unreadable>\` to anything that goes looking, so which shell it pins is information that does not exist anywhere. An exited process that still pins a shell is exactly the case this exception was written for. \`STATUS=CLEAR\` is the entire requirement and it is sufficient, because a live process is the only kind that could still be doing something. Do not try to match a particular zombie to a particular shell, and do not report an inability to do so as a failed condition — that information does not exist.

   Report every leftover that satisfies all five in \`zombieShells\`, by **path and probe verdict** (e.g. \`E:\\automation\\alpha-wt-1 (empty, deregistered, STATUS=CLEAR, remove refused)\`), and do not let it make this lane RESIDUE. Judge each directory on its own five conditions. **The number of such shells is irrelevant** — several, left by earlier lanes, are the expected state on a host that has not rebooted; never key on a count, and never on which path you were expecting.

   **Check 3 — this lane's branch is gone.** \`git -C E:\\automation\\${issue.repo} branch\` → \`${lane.branch || '(none — build never cut one)'}\` must not appear. **Judge only your own branch.** Every *other* local branch is reported, never residue, and never halts: your mandate is this lane (step 5 deletes your branch, and another lane's ref is explicitly not yours to remove), so this check may not assert a whole-repo property you are forbidden to bring about. On 2026-08-07 a lane that built, merged, and tore down perfectly reported RESIDUE over a stale branch from an *earlier* lane whose PR was already merged, and halted the run with 41 lanes unstarted (fleet-config#572).

   Run the helper, never hand-run lookups, after your own branch is gone:
   \`E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/branch_residue.py branches E:/automation/${issue.repo} --delete --remote\`
   It prints one \`BRANCH=… WHERE=… SHA=… ISSUE=… CLASS=… REASON=…\` line per local and remote ref, then \`ORPHAN=…\` lines, \`SUMMARY\`, \`VERDICT=\` and its delete outcomes. The rule, the same one /issue-finish states: a ref classed \`landed\` (closed issue, tip proven merged or equal to the recorded head of its own merged PR, no open PR) or \`superseded\` (closed issue, no open PR, tip contained in the merge of another branch's PR that closed the issue) holds no unshipped work, so any run deletes it, foreign or not; the helper re-judges each target right before deleting it and skips anything that moved or changed class. Copy every \`DELETED=\` line, and every \`BRANCH=\` line whose branch is neither the default nor yours and was not deleted, into \`foreignBranches\` verbatim, one entry each; \`CLASS=unknown\` means a fact was not established — take every CLASS as given and never re-judge one by your own reading. \`unlanded\` refs stay for a human, raised as one batched question per repo. Quote the \`ORPHAN=\` lines in \`detail\`; they are informational and check 2 stays the halting authority for leftover folders. If the helper could not run or printed \`VERDICT=unknown\`/\`partial\`, say \`branch report not established\` in \`foreignBranches\` — never an empty field that reads as clean. A \`FAILED=\` delete is reported, never retried by hand, and never makes this lane RESIDUE. Delete no other branch yourself. Do not substitute \`git branch --merged\` for it — the fleet squash-merges, so a fully-absorbed branch's tip is not an ancestor of the default branch (fleet-config#567); the helper's landed proof already handles that.

   **Check 4 — tree.** \`git -C E:\\automation\\${issue.repo} status --porcelain\` → must be empty, on the default branch.

   **Check 5 — stale \`.git/index.lock\` (reported, never halts).** A crashed or killed git leaves \`.git/index.lock\` behind and every later \`git pull\` fails with *"Another git process seems to be running"*. Checks 1–4 pass anyway, so the lane reports "primary on main, clean" — true, and read as current when it is four commits behind. On 2026-08-01 three repos held hours-old locks with no git process alive, and a verification consequently recorded a merged, shipped file as MISSING.
   - \`ls -l E:\\automation\\${issue.repo}/.git/index.lock\` → absent: \`indexLock: "none"\`, nothing to do.
   - Present → look for a **live** \`git.exe\` whose command line names this repo: \`C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -Command "Get-CimInstance Win32_Process -Filter \\"Name='git.exe'\\" | Select-Object ProcessId,CommandLine | Format-List"\`.
   - A live git naming this repo → \`indexLock: "live-held"\`. Someone is mid-operation: say so in \`indexLockDetail\` (with the pid) and **touch nothing** — no delete, no pull, no retry. \`live-held\` is an *unknown*-class verdict, never a pass: it is a named, more useful spelling of "could not establish that this primary is current", and it must be reported as such.
   - No live git **and** the lock's mtime is older than 5 minutes → \`indexLock: "stale"\`. Put its age in \`indexLockDetail\` and leave the lock exactly where it is. **Never delete an index.lock**, under any condition: it is another process's file, and a human confirming its holder is dead is the only one who clears it (global CLAUDE.md; fleet-config#667, #1243). Check 6 then cannot pull and reports \`unknown\`.
   - Anything you could not establish — the process query failed, the mtime is unreadable, or the lock is younger than 5 minutes with no identifiable owner → \`indexLock: "unknown"\`, and leave it exactly where it is.

   **Check 6 — primary current with origin (reported, never halts).** Clean is not current: a primary sitting eleven commits behind \`origin/main\` passes checks 1–4, and any later verification reading that working copy misreports shipped work as absent.
   - \`git -C E:\\automation\\${issue.repo} fetch origin\`, then \`git -C E:\\automation\\${issue.repo} rev-list --count HEAD..origin/<default-branch>\`.
   - \`0\` → \`behindOrigin: "current"\`.
   - Non-zero, **and check 4 came back clean** (empty porcelain, HEAD on the default branch) → \`E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/untrack_guard.py fast-forward E:\\automation\\${issue.repo} --ref origin/<default-branch>\`, never a bare \`git pull\`: a plain pull deletes every live file an incoming merge untracks, ignored or not, and the guard keeps them (fleet-config#1086). \`FF=done\` → \`behindOrigin: "fast-forwarded"\`, with the commit delta and the before/after SHAs in \`behindOriginDetail\`; copy a \`RESTORED_UNTRACKED=\` line (unless it says \`none\`) and every \`KEPT_ASIDE=\` line verbatim into \`restoredUntracked\`. **Never a merge, never a rebase, never a reset, never \`--force\`.**
   - Gate this on check 4 alone — what makes a pull unsafe is a dirty tree or HEAD off the default branch, not the mere existence of other refs. Gating it on check 3 too meant one foreign branch withheld the fast-forward from a perfectly healthy primary and left it two commits behind, which is precisely the "clean is not current" failure this check exists to prevent (fleet-config#572).
   - Never pull over an unclean primary. If check 4 failed (wrong branch, dirty tree), do **not** attempt the fast-forward at all → \`behindOrigin: "unknown"\` naming the count and the reason. This lane is already RESIDUE; mutating the tree on top of that would destroy the evidence a human needs.
   - The fast-forward is refused (\`FF=refused\`: diverged history, or a range the guard could not list), the fetch failed, or check 5 found any lock at all (\`stale\`/\`live-held\`/\`unknown\`) → \`behindOrigin: "unknown"\` with the reason. Do not escalate to any other kind of pull.

If a directory refuses to delete because a process holds it (a leaked Playwright browser helper is the usual culprit — project-scaffolding#203), say exactly that in \`detail\`; do NOT kill processes you cannot identify and do NOT retry destructively.

Report via the required schema. \`residue\` is **CLEAN** only when checks 1–4 came back exactly as described — with a \`foreign-deferred\` classifier verdict counting as passing checks 1 and 2, a leftover directory that satisfies all five zombie-shell conditions counting as passing check 2, and another lane's branch counting as passing check 3 — and if any of those checks could not be run, or came back ambiguous, that is RESIDUE, not CLEAN. A run-halting decision is made from this field, so a false CLEAN is far worse than an honest RESIDUE. Checks 5 and 6 never touch \`residue\` and never halt the run; report them in \`indexLock\`/\`indexLockDetail\` and \`behindOrigin\`/\`behindOriginDetail\` (plus \`restoredUntracked\`), along with \`zombieShells\`, \`foreignBranches\` and \`foreignWorktrees\`, so they reach the human-facing summary. Narrowing what counts as *your* mess is not lowering the bar for it — your own leftover branch, worktree, or dirty tree is still RESIDUE and still halts the run.`
}

async function processIssue(bucket, issue) {
  let feedback = null
  let lane = {
    bucket, issue, status: LANE_STATUS.ESCALATED, round: MAX_ROUNDS,
    branch: null, worktree: null, reason: 'exhausted retries', alreadyClosed: false,
    recurrence: recurrenceOf(issue), structural: undefined,
  }

  for (let round = 1; round <= MAX_ROUNDS; round++) {
    const build = await agent(buildPrompt(issue, feedback), {
      phase: 'Build',
      label: `${bucket}:build:${issue.repo}#${issue.number}`,
      schema: BUILD_RESULT_SCHEMA,
    })

    if (build) {
      lane.branch = build.branch || lane.branch
      lane.worktree = build.worktree || lane.worktree
    }

    // Ship-gate invariant 1: a PASS build must claim
    // status 'built'. A self-contradictory reply is never trusted as PASS,
    // regardless of what else it claims (including its own `retryable`).
    if (build && inconsistentBuild(build)) {
      build.verification = 'FAIL'
      build.reason = build.reason || 'failed build cannot pass verification'
    }

    if (!build || build.verification !== 'PASS') {
      const reason = build ? (build.reason || `verification ${build.verification}`) : 'build agent returned no result'
      if (build && build.retryable && round < MAX_ROUNDS) {
        feedback = reason
        continue
      }
      lane = { ...lane, status: LANE_STATUS.ESCALATED, round, reason, alreadyClosed: !!(build && build.alreadyClosed) }
      break
    }

    const verdict = await agent(validatePrompt(issue, build, bucket), {
      phase: 'Validate',
      label: `${bucket}:validate:${issue.repo}#${issue.number}`,
      schema: VALIDATE_RESULT_SCHEMA,
    })

    // Ship-gate invariant 2: pass requires verification
    // PASS. A `pass: true` / `verification: FAIL` verdict is never trusted.
    if (verdict && inconsistentValidate(verdict)) {
      verdict.pass = false
      verdict.feedback = verdict.feedback || 'validator requires a consistent pass/verification verdict'
    }

    // On a recurring bucket, a gate line other than
    // pass/n/a (fail, unknown, or none reported) is never trusted as a pass.
    if (verdict) lane.structural = verdict.structural
    if (verdict) lane.unrequested = verdict.unrequested
    if (verdict && verdict.pass && structuralBlocked(issue, verdict)) {
      verdict.pass = false
      verdict.feedback = `structural gate did not pass (${verdict.structural || 'no STRUCTURAL= line reported'}): this bucket is recurring, so add a Structural-check: line to a commit body naming a check in the diff, or "not encodable: <why, at least 8 words>", plus a Structural-scope: line (repo-specific: <why>, or generalizable: <rule-name>) unless the gate reports the check scaffold-owned`
    }

    if (verdict && verdict.pass) {
      const shipped = await agent(executePrompt(issue, build, verdict), {
        phase: 'Execute',
        label: `${bucket}:execute:${issue.repo}#${issue.number}`,
        schema: EXECUTE_RESULT_SCHEMA,
      })
      if (shipped && shipped.result === 'MERGED') {
        lane = { ...lane, status: LANE_STATUS.MERGED, round, pr: shipped.pr, mergeSha: shipped.mergeSha, reason: null, restoredUntracked: shipped.restoredUntracked }
      } else {
        lane = { ...lane, status: LANE_STATUS.FAILED, round, reason: shipped ? shipped.reason : 'execute agent returned no result' }
      }
      break
    }

    const vFeedback = verdict ? verdict.feedback : 'validator returned no result'
    if (round < MAX_ROUNDS) {
      feedback = vFeedback
      continue
    }
    lane = { ...lane, status: LANE_STATUS.ESCALATED, round, reason: vFeedback }
    break
  }

  // Terminal step of every lane, no exceptions.
  const teardown = await agent(teardownPrompt(issue, lane, ownWorktrees(issue.repo, lane)), {
    phase: 'Teardown',
    label: `${bucket}:teardown:${issue.repo}#${issue.number}`,
    schema: TEARDOWN_RESULT_SCHEMA,
  })

  return laneResult(lane, teardown)
}

// The two reported-only probes default to 'unknown', never to their passing
// value, when the teardown agent died or omitted them — a check that could not
// establish its fact must surface as unknown.
function laneResult(lane, teardown) {
  return {
    ...lane,
    residue: teardown ? teardown.residue : 'RESIDUE',
    residueDetail: teardown ? teardown.detail : 'teardown agent returned no result',
    wipSha: teardown ? teardown.wipSha : undefined,
    indexLock: (teardown && teardown.indexLock) || 'unknown',
    indexLockDetail: teardown ? teardown.indexLockDetail : 'teardown agent returned no result',
    behindOrigin: (teardown && teardown.behindOrigin) || 'unknown',
    behindOriginDetail: teardown ? teardown.behindOriginDetail : 'teardown agent returned no result',
    zombieShells: teardown ? teardown.zombieShells : undefined,
    foreignBranches: teardown ? teardown.foreignBranches : undefined,
    foreignWorktrees: teardown ? teardown.foreignWorktrees : undefined,
    // Both fast-forwards can keep a live file (land-primary at ship, check 6
    // at teardown); the lane result reports every one.
    restoredUntracked: [lane.restoredUntracked, teardown && teardown.restoredUntracked]
      .filter(v => v && v.trim()).join('; ') || undefined,
  }
}

// Workaround: in this environment, an object passed as Workflow's `args` has
// been observed arriving here as a JSON-stringified value rather than the
// parsed object the tool docs describe (reproduced with a trivial payload,
// so it's not content-dependent) — handle both shapes defensively.
const rawArgs = typeof args === 'string' ? JSON.parse(args) : args
const issuesByBucket = (rawArgs && rawArgs.issuesByBucket) || {}
const bucketNames = Object.keys(issuesByBucket)
const allResults = []
let halted = null
// Set when the wall-clock window ends (or cannot be read) and no further lane
// starts: { reason: 'window-closed' | 'window-unknown', bucket, repo, issue,
// detail, notStarted }. Not a halt (nothing is left unclean) and not a failure;
// the unstarted issues are in `deferred` and the skill prints its own marker.
let stopped = null
const windowArmed = !!(rawArgs && rawArgs.windowArmed)
// Issues not started because a foreign worktree appeared in
// their repo mid-run. Same item shape as step 5's skipped set, so the retry
// pass (step 7b) re-gates both through repo_preflight.py together.
const deferred = []
const deferredRepos = {}
// Merged generalizable checks, for the skill's post-flight promote-check step.
const promotions = []

// Everything this run created, or would create, per repo: `<repo>-wt-<N>` for
// every issue it holds there, plus every worktree and branch a lane reported.
// A registered worktree matching any of these is the run's own and still
// halts; the match errs toward own on purpose.
const runIssueNumbers = {}
for (const issues of Object.values(issuesByBucket)) {
  for (const it of issues || []) (runIssueNumbers[it.repo] = runIssueNumbers[it.repo] || new Set()).add(it.number)
}
const runLanes = {}

function ownWorktrees(repo, lane) {
  const lanes = [...(runLanes[repo] || []), lane]
  const paths = new Set([...(runIssueNumbers[repo] || [])].map(n => `E:\\automation\\${repo}-wt-${n}`))
  for (const l of lanes) if (l.worktree) paths.add(l.worktree)
  const branches = new Set(lanes.map(l => l.branch).filter(Boolean))
  return { paths: [...paths], branches: [...branches] }
}

function deferForWindow(bucket, issue, reason, detail) {
  deferred.push({ ...issue, bucket, repo_state: reason, skip_reason: `${reason}: ${detail}` })
}

for (const bucket of bucketNames) {
  if (halted) {
    allResults.push({ bucket, results: [], skipped: 'run halted before this bucket started' })
    continue
  }
  if (stopped) {
    const rest = issuesByBucket[bucket] || []
    for (const it of rest) deferForWindow(bucket, it, stopped.reason, stopped.detail)
    stopped.notStarted += rest.length
    allResults.push({ bucket, results: [], skipped: `run window ended before this bucket started (${stopped.reason})` })
    continue
  }

  const issues = issuesByBucket[bucket] || []
  if (!issues.length) {
    log(`${bucket}: no open issues`)
    allResults.push({ bucket, results: [] })
    continue
  }

  phase('Build')
  log(`${bucket}: ${issues.length} issue(s), one repo at a time`)

  const results = []
  for (let i = 0; i < issues.length; i++) {
    const issue = issues[i]
    if (deferredRepos[issue.repo]) {
      deferred.push({
        ...issue, bucket, repo_state: 'foreign-worktree',
        skip_reason: `foreign worktree appeared mid-run: ${deferredRepos[issue.repo]}`,
      })
      log(`${bucket} [${i + 1}/${issues.length}]: deferred ${issue.repo}#${issue.number} — foreign worktree in the repo (fleet-config#1077)`)
      continue
    }
    if (windowArmed) {
      const w = await windowState(issue)
      if (w.state !== 'open') {
        const reason = w.state === 'closed' ? 'window-closed' : 'window-unknown'
        stopped = { reason, bucket, repo: issue.repo, issue: issue.number, detail: w.detail || reason, notStarted: issues.length - i }
        for (const it of issues.slice(i)) deferForWindow(bucket, it, reason, stopped.detail)
        log(`STOP: ${reason} before ${issue.repo}#${issue.number} — ${stopped.detail}; ${stopped.notStarted} issue(s) in ${bucket} not started`)
        break
      }
    }
    log(`${bucket} [${i + 1}/${issues.length}]: starting ${issue.repo}#${issue.number}`)
    const r = await processIssue(bucket, issue)
    results.push(r)
    ;(runLanes[issue.repo] = runLanes[issue.repo] || []).push({ worktree: r.worktree, branch: r.branch })
    log(`${bucket} [${i + 1}/${issues.length}]: ${issue.repo}#${issue.number} → ${r.status}, teardown ${r.residue}`)

    // Reported-only probes — surfaced in the stream so an overnight run
    // is diagnosable from the log alone, never folded into the halt decision.
    if (r.indexLock !== 'none') log(`  index.lock: ${r.indexLock} — ${r.indexLockDetail || 'no detail reported'}`)
    if (r.behindOrigin !== 'current') log(`  behind origin: ${r.behindOrigin} — ${r.behindOriginDetail || 'no detail reported'}`)
    if (r.zombieShells) log(`  zombie-pinned shells (not residue): ${r.zombieShells}`)
    if (r.foreignBranches) log(`  foreign branches (not residue): ${r.foreignBranches}`)
    if (r.restoredUntracked) log(`  live files kept through the fast-forward (fleet-config#1086): ${r.restoredUntracked}`)
    for (const u of r.unrequested || []) log(`  unrequested behaviour: ${u.location} — ${u.description}`)
    if (r.alreadyClosed) log(`  already closed mid-run (fleet-config#623) — no teardown comment posted`)
    if (r.recurrence === 'unknown') log(`  ❓ recurrence unknown — structural check not required (fleet-config#1520)`)
    else if (r.recurrence === 'recurring') log(`  structural gate: ${r.structural || 'no STRUCTURAL= line reported'}`)
    const promo = promotionOf(r)
    if (promo) {
      promotions.push(promo)
      log(`  scaffold promotion queued: rule ${promo.name} from ${promo.repoPr || `${promo.repo} (PR number unreadable)`}`)
    }

    // Anti-cascade gate. A lane that could not be returned to clean stops the
    // whole run — serial lanes mean exactly one repo is affected, and starting
    // the next lane on top of it is how 2026-07-30 turned one stray worktree
    // into eleven.
    if (r.residue !== 'CLEAN') {
      halted = {
        bucket,
        repo: issue.repo,
        issue: issue.number,
        status: r.status,
        detail: r.residueDetail,
        remainingInBucket: issues.length - (i + 1),
      }
      log(`HALT: ${issue.repo}#${issue.number} left residue — ${r.residueDetail}`)
      break
    }

    // A foreign, clean, merged worktree is not this run's
    // mess and never halts, but the repo is no longer the one pre-flight
    // cleared -- defer the rest of its work instead of building beside it.
    // The field is free text and agents write prose in it
    // ("None -- VERDICT=clean ..."). Only a real `WORKTREE=` line is evidence.
    const foreignLines = String(r.foreignWorktrees || '').split(/\r?\n/).map(s => s.trim()).filter(s => s.startsWith('WORKTREE='))
    if (foreignLines.length) {
      deferredRepos[issue.repo] = foreignLines.join('; ')
      log(`  foreign worktree (not residue) — deferring the rest of ${issue.repo}: ${deferredRepos[issue.repo]}`)
    }
  }

  const merged = results.filter(r => r.status === LANE_STATUS.MERGED).length
  const escalated = results.filter(r => r.status === LANE_STATUS.ESCALATED).length
  const failed = results.filter(r => r.status === LANE_STATUS.FAILED).length
  log(`${bucket}: ${merged} merged, ${escalated} escalated, ${failed} failed`)

  allResults.push({ bucket, results })
}

return { buckets: allResults, halted, stopped, deferred, promotions }
