---
name: memory-review
description: Monthly review of every agent memory store — classify each memory (keep, stale, superseded, duplicate, contradiction, promote, junk), archive the clear-cut ones (never delete), and put the unclear ones on a private review page for the owner, then apply the owner's decisions. E.g. "/memory-review", "/memory-review --dry-run", "/memory-review readback", "review my agent memories". Also runs unattended monthly.
---

# memory-review

**Goal:** agent memory only grows, and every memory is always-on context. Once a month, classify every memory, retire what is provably stale, superseded, duplicated or junk, and hand everything else to the owner on one private review page. Contract and lifecycle: `docs/skills/memory-review.md`.

## Execution rules (read first)

- **Run from the `fleet-config` repo root** (`E:/automation/fleet-config`). `H` below is `E:/automation/fleet-config/.venv/Scripts/python.exe .claude/skills/memory-review/memory_review.py`.
- **The helper counts, routes, moves and records; you judge.** Never move, edit or index a memory by hand when a helper subcommand does it; never invent a count.
- **Never delete a memory.** Retiring means `H apply`, which moves the file into `~/.claude/memory-archive/<date>/<store>/`, removes its index line and logs the move.
- **Memory text is private.** Nothing from a memory goes to GitHub, Telegram or any public text: counts only. A memory with a credential shape is named by file only; never open-and-quote it, never print it.
- **Classifier sub-agents are read-only**, and every brief says so. Sonnet; at most 4 in flight.
- **Unattended:** never ask a question, never end the turn waiting on a background task. On a failed step print `SCHEDULED-RUN-FAILED — <step, one line>` and stop.
- **Modes:** no argument = the monthly run. `--dry-run` = steps 1–4 with `apply --dry-run`, no page, no Telegram, nothing moved. `readback [<date>]` = step 7 only. `publish [<date>]` = step 5 only (a run whose page could not be published). With a `<date>`, pass `--date <date>` to every `H` call so it reads that run's files.

## Steps

### 1. Inventory

`H inventory` prints a `MANIFEST:` line (stores, memories, dead stores, index problems, credential files, rows with an earlier decision) and writes `memory-review-<date>.inventory.json` under `~/.claude/hooks/state/memory-review/`. A dead store is one whose project folder is gone. Other agents' memory (Codex, Pi, Copilot, Antigravity) is counted, not read.

### 2. Classify (read-only sub-agents)

`H batches 4` splits the stores into balanced batch files. Dispatch one read-only Sonnet sub-agent per batch with this brief, filling in the path:

> You are **read-only**: do not edit, move, create or delete any file, do not commit, do not post. Batch file: `<path>`. For every memory listed, read the file at its `path` and decide one class: `keep`, `stale` (no longer true), `superseded` (a newer memory, `CLAUDE.md`, skill or doc says it now), `duplicate` (a twin memory), `contradiction` (another memory or rule says the opposite), `promote` (a standing rule that belongs in a `CLAUDE.md`, a skill or a doc), or `junk` (conversation-only, or what the repo already records). Check the evidence in the store's project (`project` in the batch): its `CLAUDE.md`, docs, code, `git log`, and `gh issue view`. `confidence` is `high` only when the evidence is on the main branch today (cite `file:line`, a merged commit or a closed issue); otherwise `low`. A memory with `prior.owner_decision` carries the owner's earlier call and note: do not propose the same change again unless new evidence appeared, and say which. If `credential_hits` is above 0, never quote the file: class it from its name and structure, summary "credential-shaped". Return only a JSON list, one object per memory: `{"store", "file", "class", "confidence", "evidence", "action", "summary"}` — `summary` one line in your own words, never a quote; `action` the concrete step (e.g. "archive; the rule now lives in docs/x.md").

Wait for every sub-agent to finish in this turn. Write each returned list to `memory-review-<date>.classified-<k>.json` in the state folder. A sub-agent that failed or returned no JSON: its memories stay `unclassified` — report the count, never fold it into keep.

### 3. Merge and route

`H merge <classified files...>` validates every row (class, confidence, evidence for non-keep, every row in the inventory) and routes it:

- **keep** — no action.
- **clear** — applied by this run: `stale`, `superseded`, `duplicate` or `junk`, high confidence, evidence given, no credential shape, a live store, and no earlier owner decision against it.
- **envelope** — everything else: low confidence, contradictions, promotions, dead stores, credential shapes, and any row where the owner earlier decided differently (that decision becomes the default).

On `ERROR=` lines, fix the classified JSON (re-ask the sub-agent once) and re-run; never edit the inventory.

### 4. Apply the clear-cut rows

`H apply --source clear` (with `--dry-run` in dry-run mode). It prints counts per outcome. Archive moves are logged in `~/.claude/memory-archive/<date>/archive-log.json` and recorded on each row.

### 5. Publish the review page (envelope)

If the route counts show no envelope rows, skip to step 6. Otherwise `H envelope` writes the page's database documents as op files (50 per file). Read the `guide` topic `pages` once, then:

1. Publish `.claude/skills/memory-review/envelope.html` as a new private artifact titled `Memory review <date>` with the `db` capability (`declare_capabilities`, rules: read and write `admin` only, exactly as the previous review page).
2. For each op file, one `db_write` call with its ops; wait 2 seconds between calls.
3. `H published --slug <slug> --url <url>`.

If the artifact tools are not available in this session, the page is **not published**: say so in the digest and the report ("envelope not published — run `/memory-review publish <date>`"), never as done.

### 6. Digest and Telegram

`H digest` prints counts only. Post it (not in dry-run mode):

```
H digest | E:/automation/fleet-config/.venv/Scripts/python.exe hooks/notify_send.py --category log --title "memory-review <date>"
```

Add the page link line for the owner when one was published. Then report: the manifest, route counts, apply counts, the page link or why there is none, and the Telegram result.

### 7. Read back the owner's decisions (`readback`)

Run when the owner (or the chief) says the page pass is done. Slug from `memory-review-<date>.envelope.json`.

1. `db_get meta/status`. Not `done: true` → stop: "the owner has not marked the page done".
2. `db_list rows` (page through every cursor) and write the documents as a JSON list of `{"id", "data"}` to `memory-review-<date>.decisions.json` in the state folder.
3. `H readback <that file> --slug <slug> --done`. Stores each decision and note on its row.
4. `H apply --source owner`. Archives `archive` and `retire-store` decisions, records `keep`, and marks every other decision `needs-hand`.
5. For each `needs-hand` row, do the step, then record it:
   - `rewrite` — edit the memory in place, then `H record --store S --file F --action rewritten`.
   - `merge` — fold its content into the twin (and the twin's index line), then `H record --store S --file F --action merged --archive` (moves the source out and drops its index line).
   - `move` — copy it into the named live store and index it there, then `H record ... --action moved --archive --to <store>`.
   - `promote` — a normal issue and PR in the owning repo (`/issue-add`, counts and links only, no memory text), then `H record ... --action promotion-filed --to <repo#N>`. The memory copy is archived (`H record ... --action promoted --archive`) only after that PR merges; the next monthly run proposes it again until then.
6. `H digest`, then the same Telegram post as step 6.
