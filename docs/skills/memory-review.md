# `/memory-review`

- **`/memory-review`** — the monthly review of every agent memory. Claude Code writes one memory file per fact under each project's `~/.claude/projects/<store>/memory/`, with a `MEMORY.md` index loaded every session, and nothing else ever removes one. Every memory is always-on context, so this skill is the memory counterpart of `/context-audit` and `/context-purge`.

## How a run works

`.claude/skills/memory-review/memory_review.py` does every deterministic step; the skill body does the judgment.

1. **Inventory** — every store with a memory or an index: files, ages, index problems (index lines pointing at missing files, files missing from the index), credential-shaped lines (a count per file, never the text), and whether the store's project folder still exists. Empty memory folders, which Claude Code creates for every folder it ever opened, are counted and skipped. Other agents' memory (Codex's memory database, Pi, Copilot, Antigravity) is counted, never read; one that cannot be opened is `unknown`, not empty.
2. **Classify** — read-only Sonnet sub-agents, one per balanced batch of stores, give each memory a class (`keep`, `stale`, `superseded`, `duplicate`, `contradiction`, `promote`, `junk`), a confidence, evidence and a proposed action. High confidence needs evidence on the main branch today.
3. **Route** — `keep`, `clear` or `envelope`, by a fixed rule (below). A memory a classifier skipped stays `unclassified`: its own count, never folded into keep.
4. **Apply the clear-cut rows** — archive moves, logged.
5. **Envelope** — the unclear rows go on a private review page (`envelope.html`, one database document per row) with the proposed decision as the default, a decision control and a note field, contradictions and promotions first, grouped by store, usable on a phone. A "done" control records the end of the owner's pass.
6. **Digest** — counts only, to Telegram.
7. **Read-back** (`/memory-review readback`) — after the page is marked done, the owner's decisions and notes are stored on each row of the review file and applied the same way as the clear-cut ones.

## Routing rule

A row is **clear** only when all hold: class `stale`, `superseded`, `duplicate` or `junk`; confidence `high`; evidence given; no credential shape; the store's project still exists; and no earlier owner decision on that memory differs from this run's proposal. Everything else is **envelope**: low confidence, contradictions (both sides need a human), promotions (they need a PR in the owning repo), dead stores, credential shapes, and any memory the owner decided differently before — that earlier decision becomes the page's default, and the earlier note is shown with it, so an overruled call is not proposed the same way again.

## The memory lifecycle

- **Kept** — stays where it is, indexed.
- **Stale, superseded, duplicate, junk** — archived: moved into `~/.claude/memory-archive/<date>/<store>/` (outside every auto-loaded memory folder), its index line removed, and the move logged in that date's `archive-log.json` with the class, the reason and the removed index lines. A name clash in the archive gets a numeric suffix; nothing is overwritten. Nothing is ever deleted, so any retirement is undone by moving the file back and restoring the logged index line.
- **Promoted** — the rule moves into a `CLAUDE.md`, a skill or a doc through a normal issue and PR in the owning repo. The memory copy is archived only after that PR merges; until then the next run proposes it again.
- **Contradiction** — the owner picks the side; the losing memory is rewritten or archived.
- **Merged** — its content is folded into the twin, then the source is archived.
- **Moved** — copied into the named live store and indexed there, then the source is archived.
- **Dead store** (its project folder is gone) — proposed as `retire-store` on the page, never retired on its own.

## Files (all machine-local, never committed)

Under `~/.claude/hooks/state/memory-review/`: `memory-review-<date>.inventory.json`, the `batch-<k>` and `classified-<k>` files, the review itself `memory-review-<date>.json` (one row per memory: class, route, default, what was applied, and the owner's decision and note), `envelope-ops-<k>.json` (the page's database writes), `envelope.json` (the page's slug and link) and `decisions.json` (the page read back). Under `~/.claude/memory-archive/<date>/`: the archived files and `archive-log.json`.

## Privacy

Memory text never leaves the machine except onto the owner's private review page. GitHub text and the Telegram digest carry counts only. A memory with a credential shape is named by file; its summary on the page is replaced with a placeholder, it is never auto-applied, and no command prints it.

## Schedule

Monthly, unattended, from `.claude/skills/memory-review/run-weekly.bat` (the fleet's launcher name; the cadence is set by the app-launcher Job). `--dry-run` classifies and reports what it would archive, moves nothing, publishes no page and sends nothing. If a run cannot publish the page (artifact tools unavailable in that session), the digest says the envelope is not published and `/memory-review publish <date>` publishes it later.
