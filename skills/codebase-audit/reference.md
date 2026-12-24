# codebase-audit — step reference

Loaded on demand from the `/codebase-audit` skill (`SKILL.md`, steps 2, 3a, 7, 8, 10 and 11). "Hard rules" and step numbers refer to that file.

## Step 2 — the ledger issue

The ledger lives in **one issue per repo** — title `codebase-audit ledger`,
label `audit-meta`, `--assignee @me`, never closed, with a hidden identity
marker and a machine-readable `<!-- audit-ledger -->` block (`last-audited-sha`,
`last-audited-at`, `rubric-sha` — sha256 of the project CLAUDE.md **alone**;
the global `~/.claude/CLAUDE.md` is deliberately excluded so an edit to that
shared file never busts every repo's cache at once). `evaluate_repo` computes
and compares all of this internally.

## Step 3a — gate-enforced checks

`skills/_lib/gate_coverage/enforced.py <repo>` reads the repo's enabled ratchets
from `origin/<default>` and prints a `GATE=<repo>|state=…` header, then one
`gate-enforced: <kind>: <check> (<ratchet>, <N> baselined)` line per security or bug
check a ratchet already fails at ship time.

Baselined debt is burned down by issues, not by this audit. `state=unknown` (an
unreadable `.fleet.toml`, baseline or vendored ratchet) or `not_adopted` claims
nothing, so everything is scanned. The lines go verbatim into step 11's report.

## Step 7 — quote-check statuses

Every finding line prints `VERIFIED`, `MISMATCH`, `NO_QUOTE` or `UNREADABLE`.
**Only `VERIFIED` findings are evidence**; list every other one in step 11's
report as `unverified: <file>:<line> (<status>)`. A `file:line` can be
hallucinated and still look valid; a quote that exists in the file can't — that
matters most in the unattended `/audit-fleet` run, where nobody reads the
evidence before a proposal is filed.

## Step 8 — the proposal file

```json
{"proposals": [
  {"name": "unguarded-first-item", "kind": "bug", "verdict": "check",
   "enforcer": "conventions ratchet", "matches": "`x[0]` on a split or query result with no emptiness test",
   "false_positives": "a literal list", "evidence": [{"repo": "app-launcher", "at": "src/a.py:12"}]},
  {"name": "wrong-period-boundary", "kind": "bug", "verdict": "one-off",
   "reason": "the right boundary is a business rule",
   "evidence": [{"repo": "app-launcher", "at": "src/b.py:3", "what": "The last day is left out of the total.",
                 "fix": "Make the range inclusive.", "quote": "while day < end:"}]},
  {"name": "route-without-step-up", "kind": "security", "verdict": "check",
   "matches": "a POST route that runs a command with no step-up named before it",
   "false_positives": "a route gated by a central table", "evidence": [{"repo": "app-launcher", "at": "src/c.py:9"}]}
]}
```

`name` is kebab-case and stable: it is the class's identity across runs, and for
security it is the rule id. The helper rejects an entry with another kind or verdict,
a missing field or no evidence, and says why. Evidence of a security entry stays in
this local file: the helper publishes a rule id and counts, no repo, path or reason.

## Step 10 — the ledger write

One command does the whole write: it composes the `<!-- audit-ledger -->` block
(sha, today's date, and the `rubric-sha`), creates, edits or collapses strays and
ensures the `audit-meta` label.

Two things not to do by hand, both of which have already cost real audits:

- **Don't write the marker.** Hand-authoring drifts to an *open* comment block
  (`<!-- audit-ledger` … `-->`) the step-2 gate cannot read, buying a full Opus
  whole-repo audit every run (fleet-config#566). The parser reads both forms and
  the helper normalizes back to the closed one, but the tool owns the delimiter.
- **Don't record `HEAD`.** The helper records the repo's **default-branch**
  commit, re-confirmed reachable from that branch. An audit off a feature branch
  (or in a worktree) recording the checkout tip writes a commit the fleet's
  squash-merge + delete-branch pipeline is *guaranteed* to destroy;
  `rev-list <sha>..HEAD` then fails and the repo drops out of every later sweep
  (fleet-config#567).

A non-zero exit means it could not verify a commit or read what it was asked to
write — leave the ledger unchanged. A stale-but-valid baseline costs one wider
audit next run; a poisoned one costs every audit.

## Step 11 — final report shape

```
/codebase-audit summary — <repo>  (scope: <whole repo | path>)  [dry run]

  gate: <adopted | not_adopted | unknown (<reason>) — every check scanned>
    gate-enforced: <security | bug>: <check> (<ratchet>, <N> baselined)   (step 3a, verbatim)

  <the step-9 section, verbatim>
  <its AUDIT_CLASSES= line>           (with --proposals: "proposals written to <file>: <N>")

  verified bugs: <count>
  security (self-healed):  1  — PR merged, private alert sent; or "escalated" / "none" / "<N> held, dry run"

  skipped as duplicates:
    - <file>:<line> — dupe of #<N>

  unverified (the quote check did not return VERIFIED):
    - <file>:<line> (MISMATCH | NO_QUOTE | UNREADABLE)

  files inspected: <count>   (prioritization: <none | recent + entry points | …>)

  promotion candidates spotted:    (omit the block entirely if none)
    - asset:      <repo-relative path / module> — <one-line capability>
    - convention: <convention> — generalizable because <…>
```

The security line is a count + disposition only — no finding detail ever appears
in this report, an issue or a commit. `/audit-fleet` reads the `promotion candidates spotted:`
block for the practices ledger.

## Bucket recurrence on issues still open (fleet-config#1513)

Bucket issues filed before the audits stopped filing may carry
`<!-- audit-recurrence: state=recurring … -->`. A cleanup PR for one declares, in
a commit body, `Structural-check: <repo-relative path of the test/lint/ratchet>`
or `Structural-check: not encodable: <why, at least 8 words>`.
`audit_issue.py structural-gate --repo-path <tree> --base origin/<default>
--issue-body-file <f>` checks it: `STRUCTURAL=pass|fail|n/a|unknown`.
