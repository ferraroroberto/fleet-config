# Lane log

Every lane that ends leaves one row, so the fleet can judge whether a coding agent or model is faster or better. The log is machine-local, under the hooks-state folder (`CLAUDE_HOOKS_STATE_DIR` redirects it), and holds refs, counts, model ids and timestamps only: no titles, briefs, transcripts or paths.

## What is recorded

`lane-log.jsonl`, one row per ended lane:

| Field | Meaning |
|---|---|
| `ts` | when the lane's end was recorded |
| `repo`, `issue` | the lane's issue |
| `agent`, `model` | what the chief dispatched it on (`claude` / `opus`, `antigravity` / `agy:gemini-…`, `claude` / `default` when no model was named); `unknown` for a lane the chief did not start |
| `minutes` | from the lane's active-issue marker (`/issue-start`) to the recorded end |
| `gate_reds` | gate runs in the lane's working tree that exited non-zero after the marker was written |
| `steers` | messages the chief delivered to the lane's session with `chief_ops say` after the marker was written |
| `gate_reds`, `steers` unknown | `null` when the marker cannot establish the count (no working-tree key, no session id); the medians leave it out |
| `outcome` | `merged`: a pull request from the lane's branch merged after it started. `closed-no-pr`: none did and the issue is closed. `stopped`: none did and the issue is open. `unknown`: GitHub could not be read |
| `reason` | only on a lane that did not merge, when known: `quota`, `error`, `superseded`, `owner` (from `chief_ops stop --reason`) or `replaced` |

## Where each fact comes from

- A row is written when the lane's active-issue marker is consumed: by `active_issue.py remove` (`/issue-finish` and `/issue-yolo`), by `chief_ops stop` for a marker the stopped session still owns (`LANE_LOG=` line), or by `active_issue.py add` when another session takes the issue over. A logging problem is reported and never fails the caller.
- A session ended from outside `chief_ops` (the Board, a closed window) leaves no row unless another session later takes the issue over within the marker's 24 hours.
- `lane-events.jsonl` holds the raw events a lane produces while it runs: one `gate` event per `gate_evidence.py run` (with the host it ran on, read by [`history`](../skills/gate-evidence.md)) and one `steer` event per delivered `chief_ops say`. It is trimmed to 30 days and 5,000 rows.
- Agent and model come from the chief's dispatch mark (`chief_managed.py`, `chief_ops.py dispatch`), found by the lane's session id. A lane started by hand has its reds counted from the gate runs; without a session id its steers are unknown.

## The weekly summary

`/learning-log` pastes `python skills/_lib/lane_log/cli.py summary --since <date> --public-repos-file <gather's list>` into its digest: lanes, merged, closed-without-PR, stopped and unconfirmed counts per agent and model, with median minutes, gate reds and steers over the merged ones. The digest is public, so only rows on public repos count; if the public repo list cannot be read or is empty the output is `LANE_SUMMARY=unknown` and nothing is counted.
