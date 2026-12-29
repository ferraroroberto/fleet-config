---
name: codebase-audit
description: Audit a codebase's resting state for security gaps and bugs only. A class of finding that repeats becomes one proposed ratchet rule; a bug no rule can catch goes into the repo's one bug issue; security gaps are self-healed behind a redacted issue. E.g. "/codebase-audit", "/codebase-audit app/", "audit the codebase", "find security gaps".
---

# codebase-audit

**Goal:** Read the codebase (or a scoped subtree) for **security gaps and bugs**,
and make each class of them impossible at the origin: a class that repeats becomes
one rule proposal for the ratchet that should catch it, so the next audit finds less.

**Two kinds of finding, nothing else:**

- **security** — a reachable gap: an injection sink, a committed secret, a path
  traversal, a missing authz check, an unsafe deserialization. Healed in place
  (step 8b), and its class is counted like any other.
- **bug** — a correctness defect with a reachable failure: off-by-one, wrong
  default, race, missing await, wrong type, broken invariant.

Duplication, stale code, documentation, structure, bloat and convention drift are
out of scope: their checkable parts live in the ratchets. Do not note them; the
helper rejects an entry of any other kind.

**What happens to a finding** is decided by `skills/_lib/rule_proposals/classes.py`,
never by hand:

- A script could catch it (`check`): one `rule-proposal` issue in
  project-scaffolding once the class is seen in two repos or two runs; a single
  sighting is counted and watched.
- No rule can (`one-off`): a bug goes into the repo's one bug issue.

## Arguments

- No argument → audit the whole repository from its root.
- A path (relative to repo root or absolute) → scope the audit to that subtree.
  The rubric (CLAUDE.md) is still read whole.
- `--dry-run` → write nothing to GitHub or the repo: no proposal issue, no ledger,
  no security heal. Temp and proposal files are still written.
- `--proposals <file>` → report only: write the proposals to `<file>` and file
  none (`/audit-fleet` merges them across repos and files once).
- Anything else → say what is accepted and stop.

## Steps

Run in order. Stop on any hard failure.

### 1. Pre-flight

In parallel:
- `git rev-parse --is-inside-work-tree` — must print `true`, else stop:
  "Not inside a git repository."
- `git rev-parse --show-toplevel` — capture the repo root.
- `gh repo view --json nameWithOwner -q .nameWithOwner` — confirm a GitHub
  remote is reachable, capture `OWNER/REPO`. If this fails, stop:
  "No GitHub remote — this skill files rule proposals, can't run without one."

If a scope path was passed, resolve it against the repo root and verify it
exists. If not, stop with a one-line error.

### 2. Ledger gate — skip if nothing changed

**Whole-repo, non-dry runs only.** With a scope path or `--dry-run`, skip this
step *and* step 10: the ledger tracks whole-repo audits, and the gate call itself
can write it.

Before reading a single source file, check whether the repo changed since the
last audit — **one deterministic Python call, not LLM judgment**
(`skills/_lib/audit_issue.py`'s `evaluate_repo`, the single implementation
this skill and `/audit-fleet` share):

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/audit_issue.py gate --repo <OWNER/REPO> --repo-path <repo-root-from-step-1>
```

It prints `{"decision": "SKIP"|"AUDIT"|"SKIP_SELF_FIX"|"SKIP_BELOW_THRESHOLD", "reason": ..., ...}`.
The ledger is one `audit-meta` issue per repo, never closed. Its layout and what `evaluate_repo` compares are in [reference.md](reference.md), step 2 ledger issue.

Branch on the decision:

- **`SKIP`** — nothing changed. Stop immediately:
  `No changes since last audit (<short-sha> on <date>) — skipped.` Read no
  files, file nothing.
- **`SKIP_SELF_FIX`** — every commit since the last audit closes only this
  repo's own audit-managed findings (`evaluate_repo`/`audit_only_churn`). The
  gate call has **already advanced the ledger** and posted the
  `<!-- audit-self-fix -->` comment. Stop immediately:
  `Skipped — commits since last audit only close this repo's own audit
  findings (#N, #M); ledger advanced, no organic change.`
- **`SKIP_BELOW_THRESHOLD`** — organic commits exist, but their weighted-LOC
  significance (`audit_issue.py`'s `PR_TYPE_WEIGHTS`) hasn't crossed
  `DEFAULT_SIGNIFICANCE_THRESHOLD` (1000). The ledger is **not** advanced, so
  it keeps accumulating across runs. Stop immediately: `Skipped — organic change since last audit is
  below the significance threshold (<significance>/<threshold> weighted
  lines); accumulating, not yet audited.` Read no files, file nothing.
- **`AUDIT`** — continue to step 3.

### 3. Load the context and the gate

Read the project's `<repo-root>/CLAUDE.md` for what the code is meant to do (absent →
note it and continue).

**3a. Gate-enforced checks.** Run `E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/gate_coverage/enforced.py <repo-root>`.
**Do not look for** a check printed as `gate-enforced:` — the repo's gate fails it at
ship time. Everything else of both kinds is still read. `state=unknown` claims
nothing: scan everything. Details: [reference.md](reference.md), step 3a.

### 4. Inventory the files to read

`git ls-files` (or `git ls-files <scope-path>`) to get the tracked-file list.
This automatically respects `.gitignore`. Search tracked files only: `git grep` per repo, never `grep -r`/`find` from `E:/automation` or a repo root — worktrees, `node_modules` and `.venv` are walked before any filter, and a leftover search turns a delivered unattended run into exit 118.

Filter to source files worth reading — typically: `.py`, `.ts`, `.tsx`,
`.js`, `.jsx`, `.go`, `.rs`, `.ps1`, `.sh`, `.toml`, `.json` configs of
interest. Skip generated files, lockfiles, binary assets, `dist/`, `build/`,
test fixtures.

If the file list is large (>~150 files), prioritize:
- Entry points (`main.py`, `cli.py`, `app.py`, `index.ts`, `server.*`)
- Files modified most recently (`git log --pretty=format: --name-only --since="3 months ago" | sort -u`)
- Top-level modules of each package
- Anything `CLAUDE.md` calls out by name

State the prioritization in the final report so the user knows what was
inspected.

### 5. Read systematically

Read each file in the inventory. For every **bug** capture:
- **File:line** (or file range)
- **What's wrong** (one sentence: the input, the line, the failure)
- **Fix shape** (one sentence — what the patch would do, not the patch itself)

**The bar is "I'd bet money on this", for both kinds**: name the call path that
reaches it today. When in doubt, leave it out. Anti-examples:
[not-a-finding.md](not-a-finding.md), read before notes become findings.

**Security findings go on a *separate* private list**, never in the bug notes: only
what the fix needs — file:line and the concrete gap. It never leaves this run as
public text. A false one costs an auto-fix cycle and an unnecessary public commit.

**Promotion candidates (a second lens on the same read — not a finding).** Also
jot anything *worth preserving fleet-wide*: (a) a **fleet-worthy asset**, a hard-won
reusable solution another repo would want to copy, noting *where it lives*; (b) a
**generalizable-convention candidate** that ought to propagate up to
`project-scaffolding` per the global CLAUDE.md rule. Same bar, even higher. These are
**never issues and never a write to another repo** — surfaced in the final report only
(step 11), where `/audit-fleet` collects them into the cross-fleet practices ledger.
Most runs have zero; that is fine.

### 6. Dedupe against existing open issues

```
gh issue list --state open --limit 200 --json number,title,body
```

A finding an open issue already tracks is not new evidence: drop it and record it
as "skipped: dupe of #N".

### 7. Verify every quote

Write the bug notes to a repo-scoped temp file, one line per finding in the shape
`- [ ] **<file>:<line>** — <what's wrong>. Quote: `<verbatim line(s)>`.` (one to
three lines copied from the file, joined with spaces, no backticks inside), then:

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/audit_ledger/audit_quote.py check \
  --repo-path <repo root> --body-file <tmpfile>
```

Only `VERIFIED` findings are evidence. List every other one in step 11's report as
`unverified: <file>:<line> (<status>)`; statuses are in
[reference.md](reference.md), step 7 quote-check statuses.

### 8. Sort findings into classes

Read the class names already in use, and reuse one whenever it covers the same kind of
defect — a new name for an old class hides that it came back:

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/rule_proposals/cli.py known --classes --repo <repo-name>
```

Group the verified bugs **and** the held-aside security findings by class of defect, not
by file. Each class gets exactly one verdict:

- `check` — a deterministic check would catch it: what it `matches`, precisely enough
  to implement, the `false_positives` to expect and, for a bug, the ratchet or
  conventions rule it belongs in (`enforcer`; security always goes to the security ratchet).
- `one-off` — no script can decide it from the tree: give the `reason`, and for a bug
  `what`, `fix` and `quote` on every evidence item.

Write `{"proposals": [...]}` to the `--proposals` file, or to a unique temp file
named `*.proposals.json`. `<repo-name>` and each evidence `repo` are the GitHub
repository name from step 1, never a checkout folder's name.
The entry shape is in [reference.md](reference.md), step 8. Names, matches and
false-positive text end up in public issues: describe the code shape a rule would
match, never the finding, a repo, a file, private content or a person.

### 8b. Security findings — redacted issue + immediate self-heal

**Only runs when step 5 held aside one or more security findings.** No security
findings, or `--dry-run` → skip this entire step (a dry run reports the count
alone). This is the one place the skill writes code, scoped to security and gated
on the rules below.

When it runs, open [security-self-heal.md](security-self-heal.md) and follow its
six steps in order, **inline in your own agent context** — never a nested
background sub-agent, which gets no auto-resume wake-up and would silently stall
under `/audit-fleet`. It claims the repo with `worktree_claim.py acquire
<repo-root> --force-worktree` and works only in the printed `WORKTREE=`. No test
surface, or a red gate → escalate, never merge blind. Invariants: **Hard rules**.

### 9. File the run

Skip with `--proposals`, dry run or not. With `--dry-run` alone, add `--dry-run` (reads
GitHub, prints what would be filed, writes nothing).

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/rule_proposals/cli.py audit \
  --from <file> --audited 1
```

It proposes the repeated classes, extends the repo's one bug issue and prints the trend
per class. Copy its section into the report. A run of one repo reads the class history
but adds no reading to it; `/audit-fleet` owns that state. Exit 1 or 2 is reported with
its output, never as filed.

### 10. Update the ledger

**Whole-repo, non-dry runs only.** It runs on every non-skipped path, a clean pass
included, so an unchanged repo is skipped next time.

```
E:/automation/fleet-config/.venv/Scripts/python.exe C:/Users/rober/.claude/skills/_lib/audit_issue.py ledger-write \
  --repo <OWNER/REPO> --repo-path <REPO_PATH>
```

**Never hand-author the ledger block, and never record the working checkout's
commit.** A non-zero exit → leave the ledger unchanged and say so in the report.
Why both broke real audits: [reference.md](reference.md), step 10.

### 11. Final report

Print one summary and stop — its exact shape is in [reference.md](reference.md),
step 11. The security line is a count + disposition only, never finding detail.

If nothing survived verification and dedupe, say so explicitly: `No actionable
findings. Codebase passes the audit.` — and stop.

## Hard rules

- **Security and bugs only.** Nothing else is noted, proposed or filed.
- **Never file an issue by hand.** The only issues a run may open are the helper's
  (`rule-proposal` ones, and at most one bug issue per repo) and the step-8b redacted
  `security` one.
- **The bar is "I'd bet money on this".** Hesitate more than a second → drop it. A run
  with no findings is a successful run.
- **A `check` must be implementable.** If the rule cannot be stated as something a
  script decides from the tree, it is a `one-off`.
- **Never edit files — except the security self-heal (step 8b)**, gated on its
  own rules (claim the repo, mandatory regression test, generic artifacts,
  auto-merge only on a green gate, escalate rather than merge blind).
- **Promotion candidates never become issues or foreign-repo writes.** They are
  the inverse of a finding (an asset to preserve, not rot to fix), surfaced in
  the final report only. Filing or cataloguing them is `/audit-fleet`'s job.
- **Security is self-healed, never publicly detailed (step 8b).** Invariants: a
  redacted issue (no class, file, line, or description); one branch fixing every
  gap in the repo; a mandatory regression test; generic commit/PR/test text;
  auto-merge only on a green gate including that test; a private
  `--kind security` review alert; escalation-not-blind-merge on any failure.
- **Citations or it didn't happen.** Every piece of evidence points at a real
  `file:line` whose quoted line `audit_quote.py` verified (step 7).
- **Don't audit `node_modules/`, `.venv/`, `dist/`, generated code, or
  vendored third-party trees.** `git ls-files` already excludes most of this.
- **Issues already open stay as they are.** `/cleanup-fleet` drains them; this
  skill never ticks, edits or closes one. A lane may close an audit issue
  (The owner's standing authorization, 2026-09-12) only when **every** finding is
  proven already landed on `main` by directly reading the code at a named SHA,
  with that proof recorded per finding in the close comment.
- **No AI attribution** in an issue body or commit, and **no hard-wrapped**
  issue paragraphs (per global CLAUDE.md).

## What's NOT a finding

A **no** and a **yes** for both kinds live in [not-a-finding.md](not-a-finding.md). If a
candidate looks like a **no**, **drop it** — don't try to find a way to make it count.

## Notes

- Read-only by design, apart from the security self-heal.
- **Not a deep security audit, pentest or performance audit.** Security is
  limited to gaps that surface in a resting-state read (an obvious injection
  sink, a committed secret, a missing authz check), self-healed via step 8b,
  never filed publicly. `/security-review` is the diff-scoped reviewer.
- Step 2's four decisions are one Python function (`evaluate_repo`), never LLM
  judgment. The `audit-meta` ledger label keeps it out of `/issue-start`'s picker.
