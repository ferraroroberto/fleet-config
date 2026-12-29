# Chief mailbox

The durable channel from chief-managed workers to the fleet chief. Every worker turn-end, session exit and permission gate becomes one small JSON file in a directory. The chief reads those files; nothing else carries the data. A doorbell (implemented in app-launcher) may later tell the chief to read. It carries no data.

This document is the cross-repo contract. A second implementation (app-launcher counts pending events every ~3 s) follows this file alone. The reference implementation is `hooks/chief_inbox.py` (writer) and `skills/_lib/chief/mailbox.py` (readers: `count_pending`, `claim_mailbox`, `ack_events`, behind the `chief_ops.py` CLI). The tests named under [Conformance](#conformance) pin every rule below.

## Directory layout

```
<state_dir>/chief-inbox/
    <published_ms>-<id>.json          published, unclaimed events   (pending)
    .claimed/<claimed_at_ms>-<id>.json  v2 claims awaiting ack        (pending once stale)
    .event.<random>.tmp               a writer's temp file            (ignore)
    .session-end-<sid>.stamp          a session-end was published     (ignore when counting)
    .stopped-<sid>.stamp              the chief stopped this session  (ignore when counting)
    .turn-end-<sid>                   the hook's turn-end debounce    (ignore)
    .claim-<pid>-<ns>/                a retired v1 reader's claim folder (ignore)
```

- `<state_dir>` is `CLAUDE_HOOKS_STATE_DIR` when set, else `~/.claude/hooks/state` (`hooks/_lib.state_dir()`).
- `<published_ms>` and `<claimed_at_ms>` are Unix epoch **milliseconds**, decimal digits, no padding.
- `<id>` is the event id. A v2 writer uses `uuid4().hex`: 32 lowercase hex characters. A v1 file (written before the v2 id format) has an 8-hex suffix instead; readers take whatever follows the first `-` as its id.

## Publishing (writers)

- **One file per event.** Never append to a shared file: on Windows a file another process holds open cannot be renamed, so a shared log would make atomic claims impossible.
- **Atomic publish.** Write the JSON to a temp file in the same directory whose name starts with `.` and ends with `.tmp`, then `os.replace` it to `<published_ms>-<id>.json`. A reader therefore never sees a partially written `.json`.
- **A writer in another repo publishes into the directory. It never imports from `hooks/`.** The file format below is the whole interface.
- Writers never touch `.claimed/`.

## Session-end and stop marks

Two dot-prefixed marker files keep one session's end from waking the chief twice, or at all once the chief stopped it. `<sid>` is the full launcher session id. **Presence as a regular file is the whole signal**: the content is empty and is never parsed. Both are cross-repo: a writer in another repo reads and writes them by name and imports nothing.

| Mark | Meaning | Written by | Read by |
|---|---|---|---|
| `.session-end-<sid>.stamp` | A `session-end` for this sid was published. It outlives the event file, so an acked event still counts. | Whoever publishes the `session-end`, right after the publish succeeds: the hook (`hooks/chief_inbox.py`), or the launcher's reaper. | The same writers, before publishing a `session-end`: present means skip. |
| `.stopped-<sid>.stamp` | The chief confirmed a stop of this sid. | `chief_ops.py stop` (`skills/_lib/chief/stop_mark.py`), only after `STOPPED`; `UNCONFIRMED` and `STILL_LIVE` write nothing. | The hook before a `turn-end` or `session-end`, and the launcher's reaper before a `session-end`: present means skip. |

- **Stop order:** `stop` writes the mark, then removes that sid's unclaimed `turn-end` and `session-end` files from the root. A claimed file is left for `ack`; `needs-input` and every other kind stay. It prints `STOP_MARK=written swept=<n> unread=<n>`, or `STOP_MARK=unknown reason=...` when the mark could not be written (the stop itself stands, and its exit code does not change). The hook re-reads the mark after publishing and takes its own event back, so an event published during the stop is caught by one side or the other.
- **Unreadable is not present.** A mark that cannot be checked, or is not a regular file, suppresses nothing: the writer publishes and logs that the dedupe was not established.
- **A session that goes on is not stamped.** A `SessionEnd` with reason `clear` or `resume` publishes as usual and neither reads nor writes the session-end stamp, so the later real end still wakes the chief.
- **Neither mark:** the first writer to see the end publishes exactly one `session-end`.
- **Retirement:** `stop` deletes marks older than 7 days. Session ids are never reused.

## Event schema (v2)

```json
{
  "v": 2,
  "id": "16cb7df4e6f54b578c56885b936cee25",
  "kind": "turn-end",
  "event": "Stop",
  "launcher_sid": "<APP_LAUNCHER_SESSION_ID of the worker>",
  "repo": "fleet-config",
  "number": 1455,
  "agent": "claude",
  "ts": "2026-10-16T07:47:58Z",
  "dispatch_id": "<uuid hex from chief_ops.py dispatch, or null>",
  "excerpt": "<last ≤1500 chars of the worker's final reply, or null>",
  "excerpt_source": "payload",
  "excerpt_unavailable": "<reason; present only when excerpt is null>"
}
```

| Field | Meaning |
|---|---|
| `v` | Schema version, `2`. Absent on v1 events. |
| `id` | Equals the file name's id. The dedupe key: a re-offered event keeps its `id`. |
| `kind` | `turn-end`, `session-end`, `needs-input`, `job-failed`, `job-silent`, `ci-failed`, `machine-critical`, `part-down`, `cap-raised`, `proposals`, `reminder`, `fix-filed`, `lane-handed`, `lane-released` or `grokbot-audit`. A `needs-input` is a worker blocked on a permission gate (Claude `permission_prompt`, Codex `PermissionRequest`), written only while a chief is live. A `job-failed` is an app-launcher Job run that failed, see [Job events](#job-events-kind-job-failed). A `job-silent` is an early warning that a still-running Job run has been quiet for half the watchdog's no-output bound, see [Job silence events](#job-silence-events-kind-job-silent). A `ci-failed` is a red GitHub Actions run on a fleet repo's default branch, see [CI events](#ci-events-kind-ci-failed). A `machine-critical` is the local-llm-hub health watch reaching `act` on a critical machine metric, see [Machine events](#machine-events-kind-machine-critical). A `part-down` is a moving part of the launcher (the session host, a channel bot's plugin server) that stayed down after its grace, see [Part events](#part-events-kind-part-down). A `cap-raised` is a Settings lane limit saved looser (the worker cap or an admission limit), see [Cap events](#cap-events-kind-cap-raised). A `proposals` is the weekly learning-log run offering candidate issues, see [Proposal events](#proposal-events-kind-proposals). A `reminder` is a follow-up the chief set for itself falling due, see [Reminder events](#reminder-events-kind-reminder). A `fix-filed` is a fix the owner filed from a Done card on the Board or from a failed package sync, see [Fix events](#fix-events-kind-fix-filed). A `lane-handed` or `lane-released` is a running session the owner gave to the chief or took back, see [Lane handover events](#lane-handover-events-kind-lane-handed-lane-released). A `grokbot-audit` is an owner request in Grok Bot that never reached the chief, or an audit that could not run, see [Grok Bot audit events](#grok-bot-audit-events-kind-grokbot-audit). |
| `event` | v1 compatibility: `Stop` or `SessionEnd`. Kept so a v1 reader would still name the event. A `needs-input` event carries its harness's own event name (`Notification` or `PermissionRequest`); readers name it by `kind`. |
| `launcher_sid`, `repo`, `number`, `agent`, `ts` | Unchanged from v1. `ts` is UTC, second precision, `Z` suffix. |
| `dispatch_id` | The per-dispatch handle `chief_ops.py dispatch` prints as `DISPATCH_ID=` and stores in the `chief-managed.json` row. `null` for a worker dispatched without one (for example straight from the launcher). |
| `excerpt` | The last 1,500 characters of the worker's final reply. For `needs-input`, the hook's one-line prompt instead (at most 300 characters). Claude names the pending tool call, found in the tail of the parent transcript and of recently active sub-agent transcripts: `permission: Bash <command head> (parent)` or `(sub-agent <id8>)`; no pending call found reads `pending call: unknown (payload message: ...)` or `(default text: ...)`, never a bare idle line. Codex: `Codex in fleet-config awaits approval to edit files`. It is never an empty string: no readable reply means `null`. |
| `excerpt_source` | `payload` (the harness's own last-assistant field), `transcript` (the tail of `transcript_path`), `prompt` (a `needs-input` event's classified prompt), or `null`. |
| `busy` | `true` only on a `turn-end` written while the agent process still had a shell, python, node, npm, pytest, git or curl child running; absent otherwise. `inbox` prints it as `(busy)`. Another hook the agent runs at the same moment (the other `Stop` hook) and the status line are not counted; a child whose command line cannot be read is. It does not say whether the lane finished, so the autopilot ignores it and reads the report instead. An unreadable process table leaves it absent. A second `turn-end` from one session within 45 s of the last is not written at all; `session-end` and `needs-input` are never debounced (a `session-end` follows [the marks](#session-end-and-stop-marks)). |
| `excerpt_unavailable` | Why `excerpt` is `null`. Present only then. |

Excerpt sources per harness, verified live:

| Harness | Source |
|---|---|
| Claude Code (2.1.301) | `Stop` payload `last_assistant_message`; fallback: the last assistant record in the bounded tail (256 KiB) of `transcript_path` |
| Codex (0.154.0) | `Stop` payload `last_assistant_message`; same transcript fallback (rollout `response_item` records) |
| Pi (0.84.4) | The `hooks/agents/pi/extensions/session_state.ts` extension reads the session branch's newest assistant text and sends it as `last_assistant_message`; Pi sends no `transcript_path` |

Readers must ignore fields they do not know, and must accept v1 events (no `v`, `id`, `kind`, `dispatch_id` or excerpt fields). A reader that does not know a `kind` still counts and claims the event; the counting rule below never looks at `kind`.

### Job events (`kind: "job-failed"`)

An app-launcher Job run that failed is published as one `job-failed` event, so a failing Job wakes the chief the way a worker does. A Job has no worker session: `launcher_sid`, `number` and `dispatch_id` are always `null`. The launcher writes the file and never imports from `hooks/`.

```json
{
  "v": 2,
  "id": "6b1f0c2e9d3a4f58a7c4e1d2b3a49586",
  "kind": "job-failed",
  "event": "JobFailed",
  "job_id": "<the Job's id>",
  "job_name": "<the Job's display name>",
  "run_id": "<the failed run's id>",
  "exit_code": 1,
  "outcome": "failed",
  "trigger": "schedule",
  "script_path": "<the Job's script_path>",
  "repo": "life-os",
  "launcher_sid": null,
  "number": null,
  "agent": null,
  "dispatch_id": null,
  "ts": "2026-10-22T05:00:00Z",
  "excerpt": "<last ≤1500 chars of the run's output.log, or null>",
  "excerpt_source": "job-output"
}
```

| Field | Meaning |
|---|---|
| `job_id`, `job_name`, `run_id` | Which Job and which run. One event per failed run, except a [pre-start failure](#pre-start-failures), which publishes once per streak. |
| `exit_code` | The run's exit code; `null` for a reaped run that never reported one, and for a run that never started. |
| `outcome` | `failed` or `not-confirmed`, as `src.jobs.run.outcome.run_outcome` in app-launcher classifies the run, or the reason class of a [pre-start failure](#pre-start-failures). `not-confirmed` is a run whose result could not be established, never folded into `failed`. |
| `trigger` | `schedule`, `manual`, `chain`, `webhook`, or `check` (the [missing-script sweep](#pre-start-failures)). The launcher passes any other trigger its run record holds through unchanged, so a reader renders an unknown value as-is and never rejects the event. |
| `script_path`, `repo` | The Job's script and the fleet repo that owns it, or `null` when no fleet repo does. |
| `excerpt`, `excerpt_source` | The last 1,500 characters of the run's `output.log`, with `excerpt_source: "job-output"`. `excerpt` and `excerpt_source` are `null`, with `excerpt_unavailable`, when the log is missing or empty. Job output can hold private data: it is for the chief's eyes only and never copied into an issue. |

The event `id` is the dedupe key, as for every event. Readers render the event as `job <job_name> failed exit=<n> run=<run_id> repo=<repo>` (`-` for a null `exit_code` or `repo`; ` outcome=<x>` appended when `outcome` is not `failed`), then a `job_id=… trigger=… script=…` line, then the excerpt lines.

#### Pre-start failures

A run that fails before its child process exists has a null `exit_code`, and its `outcome` is the reason class:

| `outcome` | What it means |
|---|---|
| `script-missing` | The Job's script path does not exist. |
| `env-missing` | A `$secret:` reference in the Job's `env` cannot be resolved. |
| `bad-command` | An argv, env value or `--params` payload cannot be used. |
| `spawn-error` | The process could not be created, or nothing ever picked the run up. |

The launcher publishes it **once per failure streak** (the runs since one last got as far as a child process), so silence after the first event does not mean the Job recovered. A chief that was not running at the first failure gets the event at the next one.

The launcher's coverage sweep also publishes `script-missing` ahead of any run, once per Job per calendar day while the script stays absent: `trigger` is `check` and `run_id` is the synthetic `script-missing-<day>`, with no run record behind it.

### Job silence events (`kind: "job-silent"`)

The launcher's watchdog ends a run that has produced no output for its bound. While a run is still going and has been quiet for half that bound, the launcher publishes one `job-silent` event for it, so the owner hears about a stuck Job before the kill. It is a warning, not a result: the run has no exit code and no `outcome`, and a run that resumes output or finishes first raises none. The kill, if it comes, is still its own `job-failed` event. A Job is not a Lane: `launcher_sid`, `number` and `dispatch_id` are always `null`, and `excerpt` is omitted. The launcher writes the file and never imports from `hooks/`.

```json
{
  "v": 2,
  "id": "7c2a1d3f0e4b4a69b8d5f2e3c4b5a697",
  "kind": "job-silent",
  "event": "JobSilent",
  "job_id": "<the Job's id>",
  "job_name": "<the Job's display name>",
  "run_id": "<the quiet run's id>",
  "quiet_seconds": 1800,
  "bound_seconds": 3600,
  "trigger": "schedule",
  "script_path": "<the Job's script_path>",
  "repo": "example-repo",
  "launcher_sid": null,
  "number": null,
  "agent": null,
  "dispatch_id": null,
  "ts": "2026-12-18T05:30:00Z"
}
```

| Field | Meaning |
|---|---|
| `job_id`, `job_name`, `run_id` | Which Job and which run. One event per quiet run. |
| `quiet_seconds`, `bound_seconds` | How long the run had been quiet when the warning fired, and the watchdog's no-output bound for it. |
| `trigger`, `script_path`, `repo` | As for `job-failed`. |

The event `id` is the dedupe key, as for every event. Readers render the event as `job <job_name> silent quiet=<n>s bound=<n>s run=<run_id> repo=<repo>` (`-` for any missing field or a non-numeric duration), then a `job_id=… trigger=… script=…` line. How the chief handles one: "A Job went silent" in `.claude/skills/chief/job-failed.md`.

### CI events (`kind: "ci-failed"`)

A failed GitHub Actions run on a fleet repo's default branch is published as one `ci-failed` event, so a red CI wakes the chief instead of waiting for the owner to notice GitHub's email. Like a Job, a CI run has no worker session: `launcher_sid`, `number`, `agent` and `dispatch_id` are always `null`. The launcher polls GitHub and writes the file; it never imports from `hooks/`. Pull-request runs are out of scope for the event.

```json
{
  "v": 2,
  "id": "3e4f5a6b7c8d49e0a1b2c3d4e5f60718",
  "kind": "ci-failed",
  "repo": "example-app",
  "workflow": "CI",
  "run_id": 7001234567,
  "run_url": "https://github.com/example-owner/example-app/actions/runs/7001234567",
  "head_sha": "9f8e7d6c5b4a39281706f5e4d3c2b1a099887766",
  "event": "push",
  "conclusion": "failure",
  "created_at": "2026-11-09T14:03:21Z",
  "failed_jobs": ["unit-tests", "lint"],
  "launcher_sid": null,
  "number": null,
  "agent": null,
  "dispatch_id": null,
  "ts": "2026-11-09T14:05:00Z",
  "excerpt": "<last ≤1500 chars of the failed step's log, redacted, or null>",
  "excerpt_source": "ci-log"
}
```

| Field | Meaning |
|---|---|
| `repo` | The fleet repo's short name, as every other event spells it. |
| `workflow`, `run_id`, `run_url`, `head_sha` | Which workflow and run, its page on GitHub, and the commit it ran on. `run_id` is the GitHub run id. |
| `event` | The GitHub trigger that started the run: `push`, `schedule` or `pull_request` (any other value passes through, and a reader renders it as-is). A `ci-failed` event carries no worker-style envelope name here: for this kind `event` is the trigger, and readers name the event by `kind`. |
| `conclusion` | `failure`, `timed_out` or `startup_failure`. |
| `created_at` | When the run was created, UTC, second precision, `Z` suffix. `ts` is when the producer wrote the event. |
| `failed_jobs` | The failed jobs' names, nothing else. An empty list reads `-`. |
| `excerpt`, `excerpt_source` | At most ~1,500 characters from the failed step's log, with `excerpt_source: "ci-log"`. The producer redacts it by the `job-failed` rule: no private data (secrets, tokens, private paths and the like). `excerpt` and `excerpt_source` are `null`, with `excerpt_unavailable`, when no failed step log can be read. |

The dedupe key is `repo` + `run_id`: the producer writes one event per failed run and never a second for the same pair, and the event `id` is the claim and ack key as for every event. Readers render the event as `ci <workflow> failed repo=<repo> sha=<sha7> run=<run_id>` (`-` for any missing field), then a `conclusion=… event=… at=… jobs=… url=…` line, then the excerpt lines. How the chief handles one: `.claude/skills/chief/ci-failed.md`.

#### An adopter's red in the Mac nightly

project-scaffolding's `nightly-mac` workflow runs one job per adopter repo, named after it, and ends green when only an adopter's own tests fail. When the latest finished nightly is green, the producer publishes one `ci-failed` event per failed adopter job, against the adopter. The shape and `kind` are the same; these fields differ in meaning:

| Field | Adopter event |
|---|---|
| `repo` | The adopter, not the repo that holds the run. |
| `workflow` | `nightly-mac`. |
| `run_id` | The run in project-scaffolding: it does not resolve in the adopter's repo. Events for several adopters can share one. |
| `run_url` | The adopter's failed job in that run (the run's page when GitHub gives the job no URL). |
| `head_sha` | `null`: the run's commit is project-scaffolding's, not the tested adopter commit. |
| `event`, `created_at` | The run's: `schedule` or `workflow_dispatch`, and when it was created. |
| `conclusion` | `failure`, the job's. |
| `failed_jobs` | The failed legs, not job names: `Unit`, `WebKit e2e`, `iOS Simulator Mobile Safari smoke`. When no failed step is a leg, every failed step's name. |
| `excerpt`, `excerpt_source` | Both `null`. |
| `excerpt_unavailable` | Says which repo holds the run. |

The dedupe pair still holds: one event per adopter and run, so an adopter that stays red gets a new event each night. As for any repo, the first sweep that sees project-scaffolding only records, and a disabled nightly publishes nothing. A red nightly (a scaffold cause or an unknown) is one ordinary event with `repo: "project-scaffolding"`: its jobs are not split into adopter events, even when some adopters failed in it too.

### Machine events (`kind: "machine-critical"`)

When the local-llm-hub health watch reaches its `act` verdict on a critical metric of a host (ephemeral ports above all), the launcher's health publisher writes one `machine-critical` event, so the chief learns of a machine in trouble when it starts, not when the owner asks. A host is not a worker: `launcher_sid`, `repo`, `number`, `agent` and `dispatch_id` are always `null`, and `excerpt` is omitted. The publisher writes the file and never imports from `hooks/`.

```json
{
  "v": 2,
  "id": "5e6f708192a3b4c5d6e7f80910213243",
  "kind": "machine-critical",
  "event": "MachineCritical",
  "host": "example-host",
  "metric": "tcp_ephemeral_ports",
  "value": 61200,
  "threshold": 60000,
  "offenders": [
    {"name": "example-app-webapp", "pid": 4242, "owner": "fleet", "repo": "example-app", "value": 18400},
    {"name": "other.exe", "pid": 977, "owner": "non-fleet", "repo": null, "value": 9100}
  ],
  "verdict_url": "http://127.0.0.1:8000/admin/api/machines/health",
  "first_seen": "2026-11-15T16:20:05Z",
  "launcher_sid": null,
  "repo": null,
  "number": null,
  "agent": null,
  "dispatch_id": null,
  "ts": "2026-11-15T16:21:00Z"
}
```

| Field | Meaning |
|---|---|
| `host` | The machine's name, as the hub spells it. |
| `metric`, `value`, `threshold` | Which metric is critical, its current reading and the threshold it crossed. Any scalar. |
| `offenders` | The top consumers, highest first. Each row: `name`, `pid`, `owner` (`fleet`, `non-fleet` or `unknown`: the publisher's classification, never the chief's guess), `repo` (the owning fleet repo, or `null`) and `value`. A row that is not an object reads as an empty row. |
| `verdict_url` | The hub page that holds the full verdict, the chief's first read. |
| `first_seen` | When the incident began, UTC, second precision, `Z` suffix: the identity of the incident. |

**Dedupe: one event per host + metric per incident.** An incident is a host + metric from the moment the verdict reaches `act` until it clears; `first_seen` is its start, and the publisher writes **one** event for it and a new one only after the verdict has cleared and reached `act` again (a new `first_seen`). A reader still collapses what slips through: within one `inbox` batch, events with the same `host`, `metric` and `first_seen` render as one (the oldest file), `repeats=<n>` on its head line, and its `ACK=` line names every folded id so one ack retires them all. An event missing any of the three key fields is never folded: an incident that cannot be identified must not hide another. Nothing is deleted at fold time, so a chief that dies mid-batch is re-offered every file. Across batches the chief dedupes by the incident key it journaled with `note`.

Readers render the event as `machine <host> critical metric=<m> value=<v> threshold=<t>` (`-` for a missing field; ` repeats=<n>` when events were folded), then a `first_seen=… verdict=…` line, then up to five `offender <name> pid=… owner=… repo=… value=…` lines (`offenders: <n> more at the verdict` past five, `offenders: none listed` when empty). How the chief handles one: `.claude/skills/chief/machine-critical.md`.

### Part events (`kind: "part-down"`)

When the launcher's session supervisor flags a moving part (the session host, a channel bot's plugin server) that stayed down after its grace and, where it has a recipe, its one automatic restart, it publishes one `part-down` event per incident, so the chief learns of it when it starts, not when the owner asks. A part is not a worker: `launcher_sid`, `repo`, `number`, `agent` and `dispatch_id` are always `null`, and `excerpt` is omitted. The launcher writes the file and never imports from `hooks/`.

```json
{
  "v": 2,
  "id": "1a2b3c4d5e6f47586978a9b0c1d2e3f4",
  "kind": "part-down",
  "event": "PartDown",
  "part": "session-host",
  "label": "Session host",
  "reason": "no heartbeat for 120s, automatic restart did not bring it back",
  "recover": "<the command the owner runs>",
  "first_seen": "2026-12-17T08:00:00Z",
  "launcher_sid": null,
  "repo": null,
  "number": null,
  "agent": null,
  "dispatch_id": null,
  "ts": "2026-12-17T08:02:00Z"
}
```

| Field | Meaning |
|---|---|
| `part` | A stable id of the part: `session-host`, or `channel-plugin:<profile>` for a channel bot's plugin server. |
| `label` | The part's name for a person. |
| `reason` | Why the supervisor flagged it, one line. |
| `recover` | The command the owner runs to bring the part back, or `null` when the part has no recipe. |
| `first_seen` | When the incident began, UTC. One incident is one event. |

Readers render the event as `part-down <part> since=<first_seen>` (`-` for a missing field), then a `reason: …` line, then an `owner runs: <recover>` line only when `recover` is set. The event `id` is the dedupe key, as for every event. How the chief handles one: `.claude/skills/chief/part-down.md`.

### Cap events (`kind: "cap-raised"`)

When the launcher saves Settings > Chief > Worker cap higher than before, or a `worker_cap_scope` change frees slots (`all` to `chief`), it publishes one `cap-raised` event, so the chief fills the new slots at once instead of at the next lane event. Lowering the cap writes nothing: running lanes finish, and `chief_ops.py dispatch` refuses until the live count is under the new cap. A save that loosens an admission limit (Heavy lanes max or CPU busy above up, Free memory needed down) publishes one event per loosened limit, naming it in `limit`; a tightened or unchanged limit writes nothing, and nothing is written while the worker cap is `0`. The launcher writes the file and never imports from `hooks/`.

```json
{
  "v": 2,
  "id": "2b3c4d5e6f708192a3b4c5d6e7f80910",
  "kind": "cap-raised",
  "event": "CapRaised",
  "old": 2,
  "new": 3,
  "launcher_sid": null,
  "repo": null,
  "number": null,
  "agent": null,
  "dispatch_id": null,
  "ts": "2026-11-04T15:30:00Z"
}
```

| Field | Meaning |
|---|---|
| `limit` | `admission_heavy_max`, `admission_cpu_max_pct` or `admission_free_mem_min_gb`. Absent for the worker cap. |
| `old`, `new` | The saved value before and after, integers. For the worker cap `new >= old`: a `worker_cap_scope` change that frees slots carries the unchanged cap in both. For `admission_free_mem_min_gb` `new < old`. A reader renders a value that is not an integer as `-` and still delivers the event. |
| `launcher_sid`, `repo`, `number`, `agent`, `dispatch_id` | Always `null`: no worker is involved. |
| `excerpt` | Omitted. |

The event `id` is the dedupe key, as for every event. Readers render the event as `worker cap raised old=<n> new=<n>`, or by its `limit` as `heavy lanes max raised`, `CPU busy limit raised` or `free memory minimum lowered`, with the same `old=` and `new=`; an unrecognised `limit` reads `<limit> changed`. The numbers are informational: the chief re-reads the live limits at every `dispatch`.

### Proposal events (`kind: "proposals"`)

The weekly `/learning-log` run offers up to four candidate workflow issues as one `proposals` event, written by `chief_ops.py proposals publish` into the same directory, and only while the launcher's `chief_weekly_proposals` switch (Settings > Chief) reads `true`. Off, missing or unreadable writes nothing. No worker is involved: `launcher_sid`, `repo`, `number`, `agent` and `dispatch_id` are always `null`, and `excerpt` is omitted. The event is public-safe: every candidate names a public fleet repo and cites only public `repo#N` evidence.

```json
{
  "v": 2,
  "id": "4d5e6f708192a3b4c5d6e7f809102132",
  "kind": "proposals",
  "event": "WeeklyProposals",
  "week": "2026-W45",
  "launcher_sid": null,
  "repo": null,
  "number": null,
  "agent": null,
  "dispatch_id": null,
  "ts": "2026-11-06T01:40:00Z",
  "candidates": [
    {
      "pid": "9a8b7c6d5e4f30211203f4e5d6c7b8a9",
      "repo": "fleet-config",
      "title": "Retry transient gh reads in the gather step",
      "type": "enhancement",
      "reason": "Three PRs this week patched the same transient gh failure.",
      "evidence": ["fleet-config#1801", "fleet-config#1822"]
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `week` | The ISO week the run belongs to. The ledger takes one event per week, so a re-run in the same week publishes nothing. |
| `candidates` | One to four objects. `pid` is the proposal's id in the machine-local answers ledger (`chief-proposals-ledger.json` in the state dir, never in the repo). `type` is one of `bug`, `enhancement`, `refactor`, `docs`, `chore`, `test`, `perf`. `reason` is at most 300 characters of this week's evidence; `evidence` lists the `repo#N` it rests on. |

The event `id` is the dedupe key, as for every event. Readers render the event as `weekly proposals n=<k> week=<w>`, then one `[<pid8>] <repo>: <title> (<type>) -- <reason>` line per candidate; `n=-` when `candidates` is not a list. The event is subject to the 24 h TTL like every kind, so a chief that never reads it within a day leaves its ledger rows `pending`, which read `unanswered` after 14 days, never `declined`.

### Reminder events (`kind: "reminder"`)

A reminder the chief stored with `chief_ops.py plan remind` ([chief-plan.md](chief-plan.md#reminders)) becomes one `reminder` event when it falls due. `chief_ops.py plan fire-reminders` writes it, called by the launcher. No worker is involved: `launcher_sid`, `repo`, `number`, `agent` and `dispatch_id` are always `null`, and `excerpt` is omitted.

```json
{
  "v": 2,
  "id": "7a8b9c0d1e2f30415263748596a7b8c9",
  "kind": "reminder",
  "event": "Reminder",
  "reminder_id": "7a8b9c0d1e2f30415263748596a7b8c9",
  "ref": "example-app#12",
  "note": "check the smoke result, then close it",
  "when": "after-job:example-nightly",
  "job_id": "example-nightly",
  "run_id": "<the run that made it due>",
  "outcome": "failed",
  "launcher_sid": null,
  "repo": null,
  "number": null,
  "agent": null,
  "dispatch_id": null,
  "ts": "2026-12-03T03:00:05Z"
}
```

| Field | Meaning |
|---|---|
| `reminder_id` | The reminder's id in the plan. The event `id` is the same value, so it is the dedupe key: one event per reminder, and a re-publish after a crash carries the same `id`. |
| `ref`, `note`, `when` | As stored: the issue, what to do, and the original time or `after-job:<job id>`. |
| `job_id`, `run_id`, `outcome` | Only for an `after-job` reminder: the run that made it due and its outcome, passed through as the launcher reports it. |

Readers render the event as `reminder <ref> when=<when>` (`-` for any missing field), then a `note: …` line, then `job=… run=… outcome=…` when the event names a run. The 24 h TTL applies as to every kind; a reminder whose event was dropped unread still shows in `plan remind --list` as fired.

### Fix events (`kind: "fix-filed"`)

The launcher publishes a `fix-filed` event from two places: a fix the owner files from a Done card on the Board, and **Send to chief** on the Packages card, when a package bump fails a repo's gate. Either way the chief queues the new issue with a brief instead of it sitting unseen. No worker is involved: `launcher_sid`, `agent` and `dispatch_id` are always `null`. The launcher writes the file and never imports from `hooks/`. `repo` and `number` are the **filed issue's**, so a reader that does not know the kind still shows `<repo>#<number>: fix-filed`.

```json
{
  "v": 2,
  "id": "6a7b8c9d0e1f42536475869708192a3b",
  "kind": "fix-filed",
  "event": "FixFiled",
  "repo": "example-app",
  "number": 77,
  "url": "https://github.com/example-owner/example-app/issues/77",
  "source_repo": "example-app",
  "source_issue": 70,
  "source_pr": 71,
  "launcher_sid": null,
  "agent": null,
  "dispatch_id": null,
  "ts": "2026-12-05T10:00:00Z",
  "excerpt": "Filed from the proof judge's doubt on example-app#70 (PR #71): <the filed issue's title>",
  "excerpt_source": "board"
}
```

| Field | Meaning |
|---|---|
| `repo`, `number`, `url` | The filed issue and its page. |
| `source_repo`, `source_issue`, `source_pr` | The Done card the fix came from: the issue it closed and the PR that merged it. All three are `null` for package sync, which has no Done card. |
| `title` | Optional. The filed issue's title when the producer sends it as its own field. The Done card producer carries it only at the end of `excerpt`, after `(PR #<n>): `. Package sync's excerpt has no such marker, so its title line reads `-`. |
| `excerpt`, `excerpt_source` | One line saying where the fix came from and its title, with `excerpt_source: "board"`. Package sync's reads `Filed from a failed package sync gate: <title>`. |

The event `id` is the dedupe key, as for every event. Readers render the event as `fix filed <repo>#<n> from <source_repo>#<source_issue> (PR <source_pr>)` (`-` for any missing field), then a `title: …` line (the `title` field, else the excerpt's tail after `): `, else `-`), then a `url=…` line, then the excerpt line. How the chief handles one: `.claude/skills/chief/fix-filed.md`.

### Lane handover events (`kind: "lane-handed"`, `"lane-released"`)

The owner can give a session he started himself to the chief, and take any lane back, from the session's menu in the launcher. The launcher first writes or removes the session's `chief-managed.json` row (`chief_managed.py mark` / `unmark`), then publishes one event, so the chief adds the lane to its plan or drops it. From then on the hooks route that session's turn ends by the row, as for any lane. The launcher writes the file and never imports from `hooks/`.

```json
{
  "v": 2,
  "id": "5f6071829304a5b6c7d8e9fa0b1c2d3e",
  "kind": "lane-handed",
  "event": "LaneHanded",
  "launcher_sid": "<the session's launcher id>",
  "repo": "example-app",
  "number": 58,
  "agent": "claude",
  "dispatch_id": null,
  "ts": "2026-12-22T09:00:00Z"
}
```

| Field | Meaning |
|---|---|
| `kind`, `event` | `lane-handed` / `LaneHanded`, or `lane-released` / `LaneReleased`. |
| `launcher_sid` | The session, live when the event was written. |
| `repo`, `number` | The issue the session works on: as marked for `lane-handed`; from the removed row for `lane-released`, `null` when that row named none. |
| `dispatch_id` | `null` for `lane-handed`. For `lane-released`, the removed row's handle when the chief had dispatched the lane, else `null`. |
| `excerpt` | Omitted. |

The event `id` is the dedupe key, as for every event. Readers render the event as `lane handed to chief <repo>#<n> (<agent>) session=<launcher_sid>` or `lane released from chief …` (`-` for any missing field), with the full session id. How the chief handles one: `.claude/skills/chief/lane-handover.md`.

### Grok Bot audit events (`kind: "grokbot-audit"`)

`skills/_lib/grokbot/audit.py --publish` (run by the `status.py ensure` Job) compares the owner's turns in Grok Bot's transcript with the relay's call log, and publishes one event per incident: a set of owner turns that no relay `ask` followed, or a run of readings where the check could not establish that. No worker is involved: `launcher_sid`, `repo`, `number`, `agent` and `dispatch_id` are always `null`, and `excerpt` is omitted. The event carries times and counts only, never the owner's text.

```json
{
  "v": 2,
  "id": "3c4d5e6f708192a3b4c5d6e7f8091021",
  "kind": "grokbot-audit",
  "event": "GrokbotAudit",
  "verdict": "misses",
  "misses": ["2026-12-19T11:09:44Z"],
  "turns": 4,
  "launcher_sid": null,
  "repo": null,
  "number": null,
  "agent": null,
  "dispatch_id": null,
  "ts": "2026-12-19T11:20:00Z"
}
```

| Field | Meaning |
|---|---|
| `verdict` | `misses` or `unknown`. |
| `misses`, `turns` | For `misses`: the UTC time of each owner turn not yet published, and how many turns the window held. A miss is published once: its time is remembered in `grokbot-audit.json` in the state dir. |
| `reason` | For `unknown`: why the check could not run (an unreadable transcript or log, several transcript replicas, a replica that no longer covers the window). One event per run of unknown readings; the next readable reading closes it. |

Readers render the event as `grokbot audit misses n=<k> turns=<t>` then a `missed at: <times>` line, or `grokbot audit unknown reason=<why>` (`-` for a missing field). How the chief handles one: `.claude/skills/chief/SKILL.md`, the batch line list.

## Pending: the counting rule

A reader that only needs to know *whether there is work* (the doorbell) counts by **file name alone**. It never opens, parses or locks a file.

`pending = R + S`, where:

- **R**: entries directly in `chief-inbox/` that are regular files, whose name ends in `.json` and does **not** start with `.`.
- **S**: entries directly in `chief-inbox/.claimed/` that are regular files, whose name ends in `.json` and does not start with `.`, **and** whose claim is stale. A claim is stale when its name matches `^(\d+)-(.+)\.json$` and `now_ms - int(group 1) >= CLAIM_STALE_MS`, **or** when the name does not match that pattern at all (a claim with no readable time counts as stale, erring toward waking the chief).
- `CLAIM_STALE_MS` = **900,000** by default (15 minutes, `chief.mailbox.CLAIM_STALE_SECONDS`). The launcher's Settings > Chief re-offer window (`chief_reoffer_minutes`, 10-120) replaces it: the launcher's ring rule reads it every tick, and `inbox` reads it from `GET /api/board/chief/settings` (`chief.timings`) unless `--stale-after` is given. An unreadable or out-of-range value keeps 15 minutes and `wake`'s `TIMINGS` line says so.

Never counted:

- anything whose name starts with `.` in either directory (temp files `.event.<random>.tmp`, and `.claimed` itself);
- names not ending in `.json` (`*.tmp`, notes);
- directories, including a retired v1 reader's `.claim-<pid>-<ns>/` folders and anything inside them;
- subdirectories of `.claimed/`;
- a `.claimed/` claim younger than `CLAIM_STALE_MS`: a live reader holds it.

Edge cases, decided:

- **A `.json` that does not parse still counts.** The name rule cannot see content, and publishing is atomic, so this is junk rather than a half-written file. The next `inbox` run drops it, and the count falls by one.
- **An event older than the 24 h TTL still counts by name.** `inbox` drops it on the next claim, so the count self-heals after one ring.
- **`chief-inbox/` missing** means `pending = 0`; it is created by the first event.
- **`chief-inbox/` or `.claimed/` present but not listable** (permissions, or a file where the directory should be) means pending is **unknown**, never `0`. `chief_ops.py inbox --count` prints `PENDING=unknown reason=…` and exits 1.
- A file can move between the two listings mid-count (claimed, re-offered or acked). The count is advisory: it decides whether to ring, and the reader re-establishes the facts. A one-off miscount at that instant is harmless.

`chief_ops.py inbox --count` implements exactly this rule and prints `PENDING=<n>`.

`--older-than SECS` is a chief-side narrowing, not part of the launcher's ring rule: it counts a root event only once its name prefix is at least `SECS` old, and a claim only once it is at least the larger of `CLAIM_STALE_MS` and `SECS` old. A name with no readable time still counts. The doorbell's fallback waiter uses `--older-than 600`, so it fires only for an event the doorbell has failed to deliver for 10 minutes.

## Reading (the chief)

The chief reads with `chief_ops.py inbox`, then `chief_ops.py ack <id…>` (at-least-once), when the doorbell rings. While `chief_ops.py wake` reports the launcher's `chief_doorbell` switch off or unknown, it arms a one-shot waiter that polls `inbox --count` and then reads with `inbox` the same way. With the switch on, `wake` still names one long fallback waiter (`fallback=waiter seconds=1800`) that polls `inbox --count --older-than 600`, so a doorbell that fails silently delays events by about 10 minutes plus its poll, not hours. When Settings > Chief > Fallback check (`chief_fallback_minutes`) is above 0, the launcher itself rings the chief for an event that has waited that many minutes, doorbell on or off, and `wake` names `fallback=launcher minutes=<N>` instead of any waiter (prefix `WAKE=doorbell`, or `WAKE=launcher` with the switch off or unknown).

The steps:

1. **Re-offer.** Every stale claim in `.claimed/` (same staleness test as the counting rule) is moved back to the root under its same basename. `<claimed_at_ms>-<id>.json` is already a valid root name.
2. **Claim.** Each root event file, oldest name first, is renamed to `.claimed/<now_ms>-<id>.json`. The rename *is* the claim: a concurrent reader that loses the race skips the file.
3. **Read.** Unparseable files and events past the 24 h TTL are deleted (`dropped=`). A claimed file that cannot be *read* is never deleted (see [A failed read is not junk](#a-failed-read-is-not-junk)). The rest are printed with their `id` and excerpt, followed by an `ACK=chief_ops.py ack <ids>` line. Ids that came back through step 1 are marked `re-offered`.
4. **Ack.** After handling, `ack` deletes each id's file, from `.claimed/` or (if it was re-offered meanwhile) from the root. An id with no file prints `ACK_MISSING=<id>` and exits 1.

A chief that dies between claim and ack leaves stale claims behind. They count as pending again after the re-offer window (15 minutes by default), so a doorbell rings and the next `inbox` re-offers the same ids. The chief dedupes by `id`.

## Reading (the autopilot)

`chief_ops.py autopilot` (`skills/_lib/chief/autopilot.py`) is a second reader that takes only the events it can finish. It reads root files in place without renaming them, so every event it does not take stays exactly where `inbox` finds it. It never reads `.claimed/` (those belong to the chief) and never deletes an unreadable file. It only takes a `turn-end` or `session-end` from a chief-managed lane whose issue a merged PR closed, whose report carries a finish line and shows nothing missing, and whose checkout verifies clean. An issue still open is taken only when it is held for the owner to try: `needs-validation` without `needs-owner`, a PR from the issue's own `<type>/<N>-...` branch merged since this dispatch and none open, the same clean checkout, and a report that hands over nothing beyond that test. The lane is closed out and the issue stays open. When the switch reads `dry-run` or `on`, `chief_ops.py inbox` runs the same judgment over the root's worker events before it claims the batch, printing one `AUTOPILOT_EVENT` line each, so an event is judged whether the launcher's tick or the chief wakes first; an unread switch prints `AUTOPILOT=unknown reason=...` and judges nothing. Each event id is reserved in `chief-autopilot.json` (state dir) before it is judged, so the two readers never judge one event twice and it gets one journal entry; a dry-run verdict has its own key, and an `unknown` drops its reservation to be judged again. It claims that one file by the same rename (`.claimed/<now_ms>-<id>.json`), so a chief reading at the same moment loses the race cleanly. It then runs `stop`, `plan set --status merged`, `sweep --apply` and `ack`. If a step fails, it renames the claim back to the root under its original name, so the event keeps its age and the chief sees it as if it had never been taken. A claim it cannot move back stays in `.claimed/` and is re-offered once stale. `chief_ops.py wake` prints the launcher's `chief_autopilot` switch as its third line, `AUTOPILOT=on|dry-run|off`, or `AUTOPILOT=unknown reason=...` when the key is missing, outside those three or unread; with `on` the chief leaves close-out and `drain` to this reader, and with any other value it keeps doing them. The line does not change the exit code, which still reports the doorbell.


### A failed read is not junk

On Windows, two racing renames of the same file can **both** succeed. The rename opens the source by name, then moves it through that handle, so a reader that opened it just before another's rename landed moves it again, out of the first reader's claim. Until that second move finishes, the first reader's read fails with a sharing violation; after it, the file is gone from the first reader's path. So a reader must never treat a failed read of a just-claimed file as junk and delete it:

- **Sharing violation / access denied:** retry briefly (five attempts, 10 ms doubling).
- **File not found:** the other reader holds it now and delivers it. Skip it and delete nothing.
- **Still unreadable after the retries:** `inbox` leaves it in `.claimed/`, so it is re-offered once stale.

Each of these paths logs a line to stderr. Stdout is unchanged.

## Doorbell line

While the launcher's `chief_doorbell` switch (Settings > Chief > Doorbell) is on, the chief is idle with an empty input line, and pending is above zero, the doorbell types this fixed line, which carries no count and no data, and repeats it on later ticks until pending reaches zero:

```
⟳ chief-inbox: pending — run chief_ops.py inbox
```

Everything the chief acts on comes from `inbox`, never from the ring.

## Conformance

- `tests/unit/chief_ops/test_stop_mark.py`: the session-end stamp and the stop mark through the real hook and the real `stop`: one `session-end` across the hook and a contract-following reaper stand-in (also after an ack), silence after a confirmed stop, the sweep and the claimed event it leaves, an unexpected death, unreadable marks, and an event published while a stop lands.
- `tests/unit/chief_ops/test_chief_mailbox.py`: the counting rule case by case (temps, dot-files, non-`.json`, directories, a leftover claim folder, fresh vs stale vs unstamped claims, the exact stale boundary, an unlistable directory being unknown), claim, ack, re-offer with an injected clock, two `inbox` readers racing (an event may be read twice, never lost), and a claimed file that cannot be read yet (an injected read failure) never being dropped.
- `tests/harness/probe_claim_race.py` (opt-in, not in the gate): the real two-reader race, 60 events × 400 iterations. It fails if any event is lost, which is what a reader deleting a file after a failed read would cause on Windows.
- `tests/unit/chief_ops/test_chief_inbox.py`: the v2 writer through the real Claude, Codex and Pi adapter hooks, including every excerpt source and the `null`-with-reason case.
- `tests/unit/chief_ops/test_chief_needs_input.py`: the `needs-input` writer through Claude's and Codex's attention hooks (one event, the pending-call excerpt over synthetic transcripts, no typed message, Telegram on no chief or a failed write), and the real `inbox` batch line for it.
- `tests/unit/chief_ops/test_chief_job_failed.py`: synthetic `job-failed` and `job-silent` events through the real `inbox` (the head line, the detail line, the excerpt of a failure, a null `exit_code` and `repo`, `not-confirmed`; for a silence the quiet time against the bound, missing fields and a non-numeric duration reading `-`, no excerpt lines), the events counted as pending by file name, claimed and acked like any kind, and v1, v2 and `needs-input` events rendering unchanged beside them.
- `tests/unit/chief_ops/test_chief_ci_failed.py`: a synthetic `ci-failed` event through the real `inbox` (the head line with the 7-character sha, the detail line, the excerpt, missing fields reading `-`), the event counted as pending by file name, claimed and acked like any kind, and v1, v2, `job-failed` and `needs-input` events rendering unchanged beside it.
- `tests/unit/chief_ops/test_chief_machine_critical.py`: a synthetic `machine-critical` event through the real `inbox` (head line, detail line, offender rows, missing fields reading `-`, the offender cap), the event counted as pending by file name, claimed and acked like any kind, two events of one incident collapsing to one with a single `ACK=` line that retires both, events of different incidents or without a full key staying separate, and v2 worker lines rendering unchanged beside it.
- `tests/unit/chief_ops/test_chief_part_down.py`: a synthetic `part-down` event through the real `inbox` (the head line, the reason line, the `owner runs:` line present only with a `recover` command, missing fields reading `-`), the event counted as pending by file name, claimed and acked like any kind, and v2 worker lines rendering unchanged beside it.
- `tests/unit/chief_ops/test_chief_cap_raised.py`: a synthetic `cap-raised` event through the real `inbox` (the one-line render for the worker cap, each admission limit and an unrecognised one, a non-integer bound reading `-`), the event counted as pending by file name, claimed and acked like any kind, and worker lines rendering unchanged beside it.
- `tests/unit/chief_ops/test_chief_reminders.py`: `plan remind` and `plan fire-reminders` over a temp plan (malformed input writing nothing, one event per due reminder however often or concurrently it is evaluated, unreadable facts reported `unknown`), and the resulting `reminder` events through the real `inbox` (ref, note, `when`, the run line, missing fields reading `-`), counted as pending by file name, claimed and acked like any kind, with v1, v2 and `cap-raised` events rendering unchanged beside them.
- `tests/unit/chief_ops/test_chief_fix_filed.py`: a synthetic `fix-filed` event through the real `inbox` (head line with the filed issue and its source card, the title from the excerpt or an own `title` field, the url line, missing fields reading `-`), the event counted as pending by file name, claimed and acked like any kind, and v1 and v2 worker lines rendering unchanged beside it.
- `tests/unit/chief_ops/lane_handover/test_chief_lane_handover.py`: synthetic `lane-handed` and `lane-released` events through the real `inbox` (the head line with the full session id, missing fields reading `-`, no excerpt lines), counted as pending by file name, claimed and acked like any kind.
- `tests/unit/grokbot/test_audit.py`: the `grokbot-audit` writer: ok, a miss by time and never text, every unknown case, one event per incident (a repeat or acked miss is not published again, a persistent unknown is one event, a readable run closes it), an unwritable mailbox marking nothing, and the inbox render.
- `tests/unit/chief_ops/test_proposals.py`: the `chief_weekly_proposals` switch (off, missing and unreadable write nothing), screening (at most four candidates, public repos only, open-issue and in-batch duplicates), one `proposals` event per week through the real `inbox` (head and candidate lines), claimed and acked like any kind, and the answers ledger: a declined idea is not published again without new evidence.
