# Chief plan file: format v1

The contract between the fleet chief, which writes the plan, and app-launcher's "Chief's plan" Board card, which reads it. This page is the one definition. The writer (`skills/_lib/chief_plan.py`) and every reader follow it.

## Location and ownership

- `~/.claude/hooks/state/chief-plan.json`, next to `chief-handover.md`. It's machine-local: the state dir is gitignored and the file is never committed. `CLAUDE_HOOKS_STATE_DIR` overrides the directory, which is how tests stay hermetic.
- The chief writes it only through `chief_ops.py plan …`, never by hand or with the Write tool. The helper validates the whole document and replaces the file atomically (a temp file, then `os.replace`, under the hooks-state lock). A mutation that would leave the file invalid writes nothing and exits 2.
- Plan transitions also write a line to the chief journal (`docs/chief-journal.md`); a journal failure never fails the plan command.
- The helper refuses a file it can't parse, and a file with an unsupported `version`. It never overwrites one silently. `plan clear` is the explicit reset.

## Shape

```json
{
  "version": 1,
  "updated_at": "2026-09-26T14:40:00Z",
  "lanes": [
    {"repo": "app-launcher", "session": "<session id>", "item": "#1273", "status": "gate"}
  ],
  "queue": [
    {"repo": "app-launcher", "ref": "#1273", "title": "Code tab: Chat by default on desktop", "status": "gate", "note": ""},
    {"repo": "automation", "ref": "#135", "title": "parking burst trial", "status": "queued", "note": "before Thu 1 Oct 16:00"}
  ],
  "waiting_on_roberto": [
    {"id": "q1", "text": "Remember the last tab?", "ref": "app-launcher#1131"},
    {"id": "q2", "text": "Merge the two capture copies?", "repo": "life-os", "ref": "life-os#171",
     "question": "Merge the two capture copies?", "detail": "One session was captured twice and the copies diverged.",
     "recommendation": "Merge: one index, no lost turns.",
     "options": [{"label": "Merge", "description": "keep one copy", "recommended": true}, {"label": "Leave"}]}
  ],
  "history": [
    {"repo": "app-launcher", "ref": "#1201", "title": "Board: fold the lanes", "status": "merged", "note": "4190488", "closed_at": "2026-09-26T12:10:00Z"}
  ]
}
```

| Field | Rule |
| --- | --- |
| `version` | `1`. |
| `updated_at` | UTC, `YYYY-MM-DDTHH:MM:SSZ`, stamped by the writer on every write. |
| `lanes[]` | One live worker lane per repo: `repo` and `status` required; `item` (`#N`, or `skill:<name>` for a lane that runs a skill such as `upstream-sync`), `session` and `model` optional. |
| `lanes[].status` | `building` \| `gate` \| `idle` \| `waiting`. |
| `queue[]` | The chief's intended order, first to last: `repo`, `ref`, `title` and `status` required; `note`, `brief` and `after` optional. `repo` + `ref` is unique. |
| `queue[].ref` | `#N`, local to `repo`. |
| `queue[].status` | `queued` \| `building` \| `gate` \| `parked` \| `waiting-roberto`; `merged` and `closed` (its issue was closed as not planned) belong to `history`. |
| `history[]` | The finished rows, oldest first: the same fields as `queue[]`, with `status` `merged` or `closed`. A ref is in `queue` or in `history`, never both. Optional, so older files load. |
| `history[].closed_at` | UTC, `YYYY-MM-DDTHH:MM:SSZ`: when the row finished, the `ts` of the journal line written for it. The writer stamps it on the write that moves the row to `history` and drops it when the row returns to the queue. Optional: a row with no known time has none. |
| `queue[].note` | Free text, one short line. |
| `queue[].brief` | Path to the lane brief file for this issue (the chief writes it before queueing). `chief_ops.py drain` hands it to the lane it starts; a `queued` row without one is never drained. One line, at most 200 characters. |
| `queue[].weight` | `heavy` or `light`, read by the admission queue (`skills/_lib/chief/admission.py`): heavy rows share the heavy slots. `plan add` stores a default (heavy for a repo with a `tests/e2e` tier or a `/propagate-vendored`/`/cleanup-fleet` brief, else light; drain's `documentation` audit rows are light); `plan set --weight` overrides it. A row with none gets the same default at dispatch, where a `documentation` label also makes it light. |
| `queue[].after` | Conditions `drain` waits for before starting the row, single-space separated, all must hold: `<repo>#<N>` (that issue is `merged` in the plan, or closed on GitHub) and `no-lane:<repo>` (no live worker session in that repo). The writer normalizes commas to spaces and refuses anything else. |
| `queue[].kind` | Why a `parked` row is parked: `owner` (the owner's step; the issue carries `needs-owner`, which is what lists it in the Board's "Waiting for start"), `umbrella` (kept open on purpose) or `blocked-by`. Optional so older files load; the writer sets it and drops it when the row leaves `parked`. |
| `queue[].blocked_by` | What the row waits on: `repo#N`, `machine:<name>` or `date:<YYYY-MM-DD>`; present exactly when `kind` is `blocked-by`. |
| `queue[].reason` | One line: why the row is held. Every newly parked row has one; optional so older files load. |
| `queue[].clears` | What releases the row: `repo#N` closed or merged, `machine:<name>` online on Tailscale, `date:<YYYY-MM-DD>` reached (UTC), `owner-check` (the `needs-owner` label is gone) or `children` (never by itself). On a parked row the writer keeps it in step with `kind`; on a row waiting for an answer it is an optional extra gate. |
| `queue[].live` | Why the row is held right now, read from what holds it and rewritten on every plan write (`<ref> is open`, `<name> is offline`, `3 of 8 child issues open`). It starts with `unknown` when that state could not be read. |
| `queue[].children` | An umbrella's child issues as single-space separated `repo#N` refs, stored from `--children`. |
| `lanes[].model` / `queue[].model` | The model the lane or build item runs on: any name `dispatch --model` accepts (`skills/_lib/chief/models.py`), picked per task by `docs/agents/model-tiers.md`. Optional, so older files stay valid. |
| `waiting_on_roberto[]` | `text` required: the short card line. `ref` optional and qualified (`repo#N`). Everything below is optional too. |
| `waiting_on_roberto[].id` | Stable, unique within the list: a lowercase letter, then up to 31 letters, digits or hyphens. The writer assigns the next `q<N>` when none is given. Older files may have items without one. |
| `waiting_on_roberto[].asked_at` | `YYYY-MM-DD` (UTC) the question was asked, stamped by the writer; the Board shows it beside the question. Older items have none. |
| `waiting_on_roberto[].repo` | The fleet repo the question is about. It matches `ref`'s repo when both are set; the writer derives it from `ref`. |
| `waiting_on_roberto[].question` / `detail` / `recommendation` | The full question, descriptive context, and the chief's recommendation. One line each, at most 1000 characters. |
| `waiting_on_roberto[].options[]` | 0–4 choices: `label` required (at most 80 characters, unique), `description` optional, `recommended` optional bool. At most one is recommended unless `multi`. |
| `waiting_on_roberto[].multi` | `true` when more than one option may be chosen; needs `options`. |
| `reminders[]` | Optional, absent when there is none: the chief's follow-ups to itself ([Reminders](#reminders)). `id`, `ref`, `when`, `note` and `set_at` required, `fired_at` optional. |
| `reminders[].id` | 32 lowercase hex characters, assigned by the writer. It is also the id of the mailbox event the reminder becomes. |
| `reminders[].ref` | The issue to follow up, qualified (`repo#N`). |
| `reminders[].when` | `YYYY-MM-DDTHH:MM:SSZ`, or `after-job:<job id>` with the launcher's Job id. |
| `reminders[].note` | What to do when it fires: one line, at most 200 characters. |
| `reminders[].set_at` / `fired_at` | UTC, `YYYY-MM-DDTHH:MM:SSZ`: when it was set, and when its event was published. No `fired_at` means it is still pending. |

The writer is stricter than the readers. It writes only these fields, single-line strings (at most 200 characters unless a row above says otherwise), and the listed statuses.

## Questions for the owner

A waiting item with `question` is one entry on the Board's one-shot answer sheet (app-launcher). The owner answers the whole sheet at once; the answers reach the chief's terminal as one "Answers from the Board" message. The chief acts on each answer and removes the item with `plan unwait <id>`. An id that is not waiting (an instruction typed into the terminal is not a Board answer) prints `UNWAIT=none id=<id>` and exits 0, writing nothing. The Board never writes the plan file.

A question that turned moot is removed unanswered with `plan dismiss <id> [--updated-at <stamp>]`, the operation behind the Board's Remove question action; no chief turn runs. It matches the id only and journals `dismissed: <text>`, so the chief knows the owner removed it on purpose and does not re-ask it unless the facts change. `--updated-at` is the plan's `updated_at` the caller showed: a plan written since then refuses with `DISMISS=stale id=<id> updated_at=<current>` and exit 1, so a stale sheet never removes a question asked after it was opened. An id not waiting prints `DISMISS=none id=<id>` and exits 0; success prints `DISMISSED=<id> updated_at=<new>`. Neither refusal writes anything. Dismissing `slots-idle` also leaves `chief-slots-dismissed.json` beside the plan: `slots-idle` then prints `SLOTS_COVERED=slots-idle source=dismissed`, so the idle-slot Stop hook stays quiet, while the idle count equals the first count read after the dismissal; a different count drops the record, and an `unknown` count is not covered.

Every decision waiting on the owner is an answerable question, and the writer enforces it:

- `plan set <repo#N> --status waiting-roberto`, and `plan add … --status waiting-roberto`, are refused (exit 2, naming `plan ask`) unless an open `waiting_on_roberto` item with a `question` has that `ref`. Ask first, then set the status.
- `plan wait "<text>"` files its text as the question, the short form of `plan ask`. It never writes an item with nothing to answer.
- `validate()` does not enforce either rule, so a file written before them still loads.

## Drain intake

`chief_ops.py drain` adds queue rows itself for two kinds of open issue, recording each ref in its ledger so a row the chief removes stays removed:

- **Audit issues**: the body starts with an `<!-- audit-managed: kind=<kind> -->` marker and still lists an unchecked `- [ ]` finding.
- **Red-main issues** (kind `ci-red`): the issue carries the `ci-red-main` label, which the nightly Mac results job puts on a repo's "main's nightly gate is red" issue. No marker or findings list is needed. The row is queued ahead of the audit rows drain queued earlier, and its generic brief tells the lane to read the failing run, fix the cause in the repo, stop and comment when the cause is in project-scaffolding's workflow, and never re-run a workflow (the next nightly run is the proof).

Both kinds skip an issue labelled `needs-owner`, `needs-validation` or `audit-meta`, one already in the plan or held by a lane, one drain added before, and a repo with `auto_ship = false`. Each drain-added row runs on Sonnet unless its kind says otherwise.

### Admission queue

`dispatch` applies it under the worker cap (`skills/_lib/chief/admission.py`), so the cap can be raised past 3 without stacking load-sensitive gates:

- `heavy` work waits while the live heavy lanes are at `admission_heavy_max` (default 3). Light lanes don't take a heavy slot. A value that is not a whole number of 1 or more refuses heavy work.
- While fewer than 3 lanes are live (the cap's count, plus chief lanes still spawning), the machine's load is not asked.
- Past 3, a lane of either weight starts only while the machine is not busy: one second of CPU over `admission_cpu_max_pct` (default 75) or free memory under `admission_free_mem_min_gb` (default 4). A reading that can't be taken, or a threshold that is not a number, is busy.

All three settings are read from the launcher's chief settings. A live lane's weight is the one given to its dispatch (kept in `chief-managed.json`), else its plan row's, else the repo default; a lane whose repo is unknown, or one with no recorded weight while the plan can't be read, counts as heavy. A caller of `admission.refusal` that passes no heavy count has every live lane counted as heavy.

The weight is `dispatch --weight`, else the row's `weight`, else the default above; dispatch prints `WEIGHT=<w> source=given|plan|default`. A wait is `REFUSED=queued: heavy slots full (...)`, `REFUSED=queued: heavy limit unreadable (...)` or `REFUSED=queued: machine busy ...`. `drain` prints `DRAIN_SKIPPED=<ref> reason=admission (...)`, still starts the lighter rows behind it, and reports the slots it held as `SLOTS_IDLE=0 reason=admission-wait held=<n>`, so the chief's idle-slot Stop hook does not ask for more work. `slots-idle` asks the same question when it counts live, so a row `dispatch` would refuse is not reported as `dispatchable-rows`. A hold that rests on a failed reading (limit, thresholds or load) reads `SLOTS_IDLE=unknown reason=admission-unreadable` in both, never `0`. Gates themselves are unchanged.

### Queue triggers

Three triggers can also add a row (`skills/_lib/chief/triggers.py`). Each needs `auto_drain` and its own switch in Settings › Chief, both a literal `true`, and all are off by default. A trigger only adds a row and never dispatches: the worker cap, one lane per repo, owner-check labels and the issue's live state still apply at dispatch. The row carries `trigger` (`label` | `ci` | `schedule`), which the Board's plan card shows, and no model, so dispatch uses its default.

- **Label** (`trigger_label`): an open issue carrying `trigger_label_name` (default `chief-queue`).
- **Red CI** (`trigger_ci`): the latest finished run of a workflow on a repo's default branch is red, the workflow is still active, and the repo has no open `ci-red-main` issue and no red row in the plan. A disabled or deleted workflow keeps its old red runs, so it is skipped with its state; a state that cannot be read is reported as `workflow-state-unknown` and opens nothing. Drain opens one `ci-red-main` issue for the red streak, with public-safe text only (workflow name, branch, GitHub's run link), and queues it ahead of audit rows with the `drain_run_ci_run.md` brief. CI is read at most every 15 minutes, and the read time is kept in the ledger. An unreadable repo list or run list queues nothing and prints its reason; it is never treated as green.
- **Schedule** (`trigger_schedule`): each `trigger_schedules` entry (`{every, at, ref, brief}`, local time) that fell due since the previous schedule pass queues its `ref`, with its `brief` when set. Each due time is one event. The first pass after the switch turns on only records the time, and a long gap queues an entry once, not once per missed day.

A label or schedule issue must be authored by the owner, because these repos are public and a stranger's text must never become a lane's instructions. It must also carry no owner-check label. Label and schedule rows with no brief of their own get `drain_run_issue.md`, which carries the standard no-plan-gate rule. The ledger's `events` mapping records each event (`label:<ref>`, `ci:<repo>:<workflow>:<first red run>`, `schedule:<ref>:<local time>`), so a removed row is never re-added by the same event. An unreadable or missing setting prints `DRAIN_TRIGGER_<NAME>=off reason=…`.

## Rules the writer enforces

The Board groups the queue by these rows, so the rules live in code (`skills/_lib/chief/plan_groups/`). `chief_plan.update` applies 1, 2 and 4 on every write, whoever makes it, and `plan show` and `drain` apply them even when they change nothing else. Issue and machine state is read before the plan lock is taken, and each row is judged on the document loaded under it. A state that cannot be read changes no row: it is reported as `unknown`, never as closed or cleared.

1. **A closed issue leaves the open groups.** Its row becomes `merged` (closed as completed, or a merged pull request) or `closed` (not planned), and moves to `history`, so `queue` holds only live work.
2. **A held row releases itself when its gate clears.** That covers `blocked-by`, `owner`, a row waiting for an answer that carries `clears`, and an issue in `after`, which is removed once it closes. A row blocked by one that is itself queued or in a lane moves to `queued` with that issue added to its `after`: it leaves Blocked and still starts only once the blocker ships.
3. **Only an issue with child issues is an umbrella.** A child is a GitHub sub-issue, the first issue a task-list item (`- [ ]`) of the body names, or a ref given with `--children`. An umbrella whose children are all closed is reported for a person to close (`PLAN_CLOSE_OUT=`, `DRAIN_CLOSE_OUT=`), never moved.
4. **Records never sit on the plan.** `plan add` refuses an issue labelled `adr` or `meta`, and a write drops one already there. When the labels cannot be read, `plan add` writes the row and prints `PLAN_UNKNOWN=<ref>`; the next write checks it.
5. **Every parked row stores its reason and what clears it.** `--status parked` is refused without `--reason`, and without a condition the writer can check: `--clears`, or a `--kind` that implies it. A condition in free text is refused; use a `date:` to look again.

6. **A queued row needs a readable brief.** `plan add` and `plan set` refuse a `queued` row (a `--children` row included, and `--brief ""` on a queued one) whose `--brief` is missing, unreadable or empty: exit 2, nothing written. `parked` rows may have none, and so may rows drain added itself, which get a generic brief at dispatch. A brief-less row that reaches `queued` another way (a hold that released itself, a file written before this rule) is counted, never re-briefed: every `drain` run ends with `NO_BRIEF=<n> refs=<ref,…>` (`NO_BRIEF=0` when none, `NO_BRIEF=unknown` when the plan or drain's ledger cannot be read), `slots-idle` adds the same line while slots are idle so the Stop hook names it, and `plan audit` (with or without `--migrate`) lists each as `rule=6`.

Each row moved writes one journal line and prints `PLAN_CLOSED=`, `PLAN_UNBLOCKED=` or `PLAN_DROPPED=` (`DRAIN_…` in `drain`, `DRAIN_WOULD_…` in a dry run). `plan show` prints those lines on stderr, so its stdout stays the plan alone.

`plan audit` lists every row that breaks a rule as `PLAN_VIOLATION rule=<n> …` with the command that fixes it, and changes nothing. It ends with `PLAN_AUDIT=clean` (exit 0), `violations` (exit 1) or `unknown` (exit 3: nothing wrong was found, but some state was not read). `plan audit --migrate` first settles the plan and copies a held row's note into its missing reason. It also gives a `history` row with no `closed_at` the time of its newest closing journal line, where the journal still holds one. What it still lists needs a person's word.

## Finished rows

A row that becomes `merged` or `closed` leaves `queue` for `history` in the same write. A file with finished rows still in `queue` is split when it is loaded and stored that way by its next write, under the plan lock, with every row kept. `after` and `blocked-by` conditions, drain's "already in the plan" check, `plan set` and `plan remove` read both lists, and `plan add` refuses a ref that is in `history`. `plan set <ref> --status queued` puts a reopened issue back at the end of the queue. Rows stay in `history` until `plan prune` or `plan clear` drops them.

## Parked rows

The Board's "Waiting for start" is the open questions plus every issue carrying `needs-owner`, newest first with a date. A parked row that does not say why would hide an owner step among umbrellas and blocked work, so the writer refuses `--status parked` without a kind:

- `--kind owner` also reads the issue and refuses unless it carries `needs-owner` (put it there with `owner_check mark`); an unreadable issue is refused as not confirmed, never passed.
- `--kind umbrella` is an issue kept open on purpose. `--kind "blocked-by <repo>#<N>"` is work waiting on another issue. Neither is on the owner's list.
- A released row goes back to `queued` with its kind, reason and blocker dropped. It then follows the normal queued-row rules (its own brief, its `after` conditions, no owner or validation label, a free slot), and `slots-idle` counts it the same way.
- A row already parked keeps its kind through `--note` and `--title` edits; a row written before kinds existed loads and can be edited until `skills/_lib/chief/migrate_parked.py` places it (a dry run by default; `--apply` writes the kinds it can place and prints the `owner_check mark` command for an owner row that lacks the label).

## Reminders

A reminder is stored here and delivered as one `reminder` mailbox event ([chief-mailbox.md](chief-mailbox.md#reminder-events-kind-reminder)), so it rings like any other event and never starts a lane by itself. It lives in the plan rather than a file of its own because the launcher already reads the plan each tick, and the list is left out when empty, so a plan with no reminder keeps the shape of one written without the field.

`plan remind` takes an ISO time with `Z` or an explicit offset and stores it as UTC. A time with no offset is refused, as are an unknown `ref` shape, an empty or over-long note and a malformed Job id: exit 2, nothing written. `plan remind --list` prints every row (fired ones included), `plan remind --drop <id>` removes one by id or a unique prefix, and `plan clear` removes them all with the rest of the plan. A fired row is kept as proof of delivery until the first `plan remind` more than 14 days later.

`plan fire-reminders` owns the rule for what is due. It is the launcher's call, made when a pending reminder may be due:

- A time reminder is due once `--now` (default: the clock) reaches its `when`.
- An `after-job` reminder is due once a run of that Job has finished strictly after `set_at`, compared in whole seconds, whatever its outcome. The earliest such run is the one its event names. The runs come from `--runs <path>` (`-` reads stdin): `{"<job id>": [{"run_id": "…", "finished_at": "<ISO time with Z or an offset>", "outcome": "…"}]}`. An empty list means no finished run.
- A Job the facts do not name, a `null` list, unreadable facts, or a record missing any of the three fields with no readable later run beside it, is `unknown`: the reminder stays pending and is named on a `REMINDER_UNKNOWN=<id> … reason=…` line, never counted as due or as not due.
- Each due reminder's event is published and `fired_at` is set inside one hold of the plan's lock, so a second evaluation publishes nothing. A crash between the two leaves the row pending: the next evaluation finds the event still unacked and only marks the row, or, if it was already acked, publishes it again under the same id, which the chief dedupes. An event that cannot be written leaves the row pending as `unknown`.
- Nothing due writes nothing, so `updated_at` still says when the plan last changed. The events go into the `chief-inbox/` beside the plan file.

It prints `REMINDER_FIRED=<id> <ref> when=…` per published event and ends with `REMINDERS=evaluated fired=<n> pending=<n> unknown=<n>`. Exit 0, or 1 when any is unknown. A plan that cannot be read or locked prints `REMINDERS=unknown reason=…` and exits 1; a malformed `--now` exits 2.

## Reader rules

Readers must be tolerant, so the card never errors:

- A missing file or an empty `queue` renders an empty card. A missing `history` is an empty one.
- A file no writer has touched since `history` was added still has `merged` and `closed` rows in `queue`: read a row's status, not only the list it is in.
- Unknown fields are ignored.
- An unknown status value renders as a neutral chip.
- An unparseable file, or any `version` other than `1`, renders the empty card with a quiet "plan unreadable" note.
- Show `updated_at` as "updated N min ago". The file outlives the chief session, so a stale stamp is how the card tells a live plan from an abandoned one.

Adding a field to v1 is backwards-compatible, because readers ignore what they don't know. Changing a field's meaning or removing one needs `version: 2`.

## Writer CLI

Each update is one line. Queue items are addressed as `<repo>#<N>`.

```text
chief_ops.py plan show                          # settles the plan, then prints it
chief_ops.py plan audit [--migrate]             # every row that breaks a rule
chief_ops.py plan add app-launcher#1273 "Code tab: Chat by default" [--status gate] [--note "…"] [--at 1] [--model sonnet] [--kind K] [--reason "…"] [--clears C] [--brief PATH] [--after "fleet-config#1911 no-lane:fleet-config"] [--children repo#N,repo#N] [--weight heavy|light]   # --children: also queue each child straight after this row, after no-lane:<its repo>, with this row's --brief and --model (all-or-nothing; a child already queued is refused)
chief_ops.py plan set app-launcher#1273 --status merged [--note "4190488"] [--title "…"] [--model opus] [--kind K] [--reason "…"] [--clears C] [--children repo#N,repo#N] [--brief PATH] [--after "…"] [--weight heavy|light]   # --note "" / --model "" / --brief "" / --after "" / --weight "" clear; --status parked needs --reason and either --kind (owner | umbrella | "blocked-by <gate>") or --clears; --children records an umbrella's children and queues none
chief_ops.py plan move app-launcher#1273 --to 1
chief_ops.py plan tail [<repo>#<N>... | --clear]   # show or set the tail anchor (below)
chief_ops.py plan remove app-launcher#1273
chief_ops.py plan prune [--status merged …]     # drop every row with a status, from history too (default merged); lanes and waiting items stay
chief_ops.py plan lane app-launcher gate --item "#1273" [--session <sid>] [--model opus]    # upsert, one lane per repo; an omitted --model keeps the lane's
chief_ops.py plan drop-lane app-launcher
chief_ops.py plan wait "Remember the last tab?" --ref app-launcher#1131      # = plan ask with only the question
chief_ops.py plan ask "<question>" [--repo R] [--ref R#N] [--detail "…"] [--recommend "…"] \
    [--option "Label::description" …(≤4)] [--recommended "Label"] [--multi] [--id ID] [--text "card line"]
chief_ops.py plan lane fleet-config building --item "skill:upstream-sync"   # a skill-run lane: no issue, so the item names the skill (the Board card shows it as plain text, no link)
chief_ops.py plan unwait q2                     # or the 1-based index, the repo#N ref, or the exact text; no match prints UNWAIT=none, exit 0
chief_ops.py plan dismiss q2 [--updated-at <stamp>]   # the owner removes it unanswered: DISMISSED=<id> | DISMISS=none (exit 0) | DISMISS=stale (exit 1)
chief_ops.py plan remind app-launcher#1273 --when 2026-12-03T03:00:00Z --note "check the smoke result, then close it"   # or --when after-job:<job id>
chief_ops.py plan remind --list
chief_ops.py plan remind --drop <id>
chief_ops.py plan fire-reminders [--now <ISO time>] [--runs <path|->]   # the launcher's call
chief_ops.py plan clear
```

Success prints one line, `PLAN=written lanes=… rows=… queued=… history=… waiting=… updated_at=…`: `rows` is every live row in `queue`, `queued` the ones with that status. `add` and `move` then print `POSITION=<n> of <queued> queued`, the row's place among the `queued` rows as the Board lists them, or `POSITION=none reason=<status>` for a row that is not queued. `--at` and `--to` are places in the whole `queue` list, which also holds building and parked rows, so state a position only from that line. `wait`, `ask` and `remind` append the item's ` id=…`; `prune` prefixes ` PRUNED=<n>` (0 when nothing matched, the file is still re-stamped). `chief_plan.prune_plan_file(path, statuses=("merged",))` is the same operation through the locked writer for in-process callers (the Board's clear-merged button), so the app never writes the plan file itself. `plan set <repo#N> --status merged|parked` also drops the repo's lane when its `item` is that `#N` and prints `PLAN_LANE=dropped repo=<r>` (or `PLAN_LANE=none`) after the summary line. `chief_ops.py stop <sid>` does the same for a confirmed stop: it drops the lane whose `session` is that session (a full id or its 8-char prefix), else the repo's lane when the board shows no other live session there, and prints `PLAN_LANE=dropped repo=<r>`, `PLAN_LANE=none` or `PLAN_LANE=unknown reason=…` (unreadable plan, board, stale or unread session list; the row stays); a stop that is `UNCONFIRMED` or `STILL_LIVE` leaves it. `drain` prints `PLAN_LANE_STALE=<repo> session=<sid|none>` for each lane no live session backs (one dispatched in the last ten minutes is exempt while its card is not on the board yet), or `PLAN_LANE_STALE=unknown reason=board-unreadable` when the board cannot be read. `show` prints the plan as JSON with one row per line. A refusal prints `ERROR: <reason>` to stderr and exits 2.

## Filing and queueing in one command

`chief_ops.py queue <repo>#<N>... [--where back|front]` and `file-queue <repo> --title --body-file --label --model [--where back|front|only]` (`skills/_lib/chief/file_queue.py`) write each row with the standard brief (`chief-briefs/<repo>-<N>.md` in the hooks state dir, an existing one kept), a model, a weight and `after no-lane:<repo>`. The Board's `Queue from the Board (back|front): repo#N, ...` message is `queue`; "file it" is `file-queue`. `front` puts the refs at position 1 in the order given. `back` puts them before the first queue row on the tail anchor, else at the end. The anchor is the list of refs `plan tail` stores in `chief-plan-tail.json` beside the plan, machine-local, so a standing tail chain stays last as its first rows finish. A closed, unreadable, record-labelled or already planned ref prints `QUEUE_REFUSED=<ref> reason=...` and is not queued. An unreadable anchor refuses before anything is written or filed.
