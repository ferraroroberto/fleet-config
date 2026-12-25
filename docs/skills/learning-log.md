# `/learning-log`

- **`/learning-log`** — the **journey + productivity lens**: turn the fleet's *GitHub work stream* (merged PRs + closed issues across every `ferraroroberto` repo since the last run) into a weekly **learning log + productivity stats + forward horizon**. Scatter-gather like `/audit-fleet`: `gather.py` reads each repo's merged PRs + closed issues **per repo** (`gh pr list` / `gh issue list` — REST, so no search rate-limit; the lists are capped, and a full one prints a warning), buckets every item by work type (PRs by conventional-commit prefix; issues by type label, falling back to the title prefix), computes **exact productivity tables** (PRs / issues / LOC by project and by work-type bucket — Python over `gh` JSON, never model-invented), and partitions the items into one file per bucket. The orchestrator then fans out **one Sonnet sub-agent per bucket** (Sonnet is exempt from the Opus concurrency cap, so they run in parallel), each returning a **fixed format** that *extracts insights* — recurring root-causes, decisions, durable lessons — not a restatement of PR titles. It weaves those into a themed digest, **grades last week's horizon** (shipped / slipped / emerged-unplanned) and sets the next, and pastes the stats tables verbatim. No model reads source code: the digest is purely GitHub. The durable archive + live horizon live in one canonical `kind=learning` ledger issue (deduped via `skills/_lib/audit_issue.py`, labelled `audit-meta`); each week's digest is a comment on it, and a `📓 Learning log` Telegram ping links straight to it. The window anchors to the ledger's `last-run-at`, so a missed run widens the next rather than dropping a week. Deliberately separate from `/audit-fleet` (code), `/system-map` (architecture — cross-linked, not modified) and `/insights-weekly` (usage metrics). Built to run unattended on a weekly app-launcher job.

The digest also carries a by-model table of the window's merged lanes (minutes, gate reds, steers), built by Python from the machine-local [lane log](../chief/lane-log.md) over the public repos `gather.py` listed.

The stats table ends with one `PARITY_LAG=` line: how many Lite/normal PRs fixed the same thing separately in the window, their median merge lag and the one-sided changes with no counterpart named ([`parity.md`](parity.md)). A read that failed shows as `unknown`, never as zero.

## Shipped and used

Output is not outcome, so `usage_outcome.py` asks whether each shipped UI feature was opened. It takes the window's feature PRs (`features.json` from `gather.py`), reads each PR's patches inside the UI paths the app's `.fleet.toml` declares, keeps the `data-track` / `data-track-view` ids the PR adds, and counts them in the app's usage log (opened read-only) since the merge.

- Only new ids count: an edited control that already existed may be busy for older reasons, so a PR adding none is unknown.
- Unknown is its own status with a reason, never "not used yet".
- A log with an `event_origins` table (`app-launcher`) counts the owner's events only; other logs cannot tell a lane or a test from the owner, and the report says so.
- Every log ignores rows from a phone or tablet running Windows: no real one does, so they are browser emulation. Emulated or scripted desktop visits cannot be told apart this way.
- `app-launcher-lite`'s log holds test-written rows from before its writers were fixed, and no filter tells them apart. `LOG_TRUSTED_FROM` makes the report read that log only from the fix's merge time on; the rows stay in the log. The entry goes once its cutoff is older than any window anyone reports on.
- `content-management` logs under `recorder`. Private repos are never gathered, so they are not in the section.
- A constant built elsewhere (`dataset.track = TRACK_ID`) or an id composed from parts is not seen, and reads as no new tracked control.

Usage data is private. The section lives in a machine-local report and a Telegram message; it is built and sent by Python, so no model reads it and nothing from it reaches the public ledger or the weekly proposals.
